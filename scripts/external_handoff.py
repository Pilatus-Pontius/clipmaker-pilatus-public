"""Local-only scene handoff. No generator, network, API key or gate approval.
External files are returned to the native pipeline for independent review."""
import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import zipfile
from datetime import datetime,timezone
from pathlib import Path
import clip_lib as lib

MAX_BYTES=100*1024*1024
LOCK=threading.RLock()
ID=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
EXTS={".png",".jpg",".jpeg",".webp",".wav",".mp3",".mp4"}

def now():
    return datetime.now(timezone.utc).isoformat()

def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()

def safe(root,rel):
    p=(root / rel).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise ValueError("Reference missing or outside project: "+str(rel))
    if p.suffix.lower() not in EXTS or p.stat().st_size>MAX_BYTES:
        raise ValueError("Unsupported or oversized reference")
    return p

def locate(root, sid):
    if not isinstance(sid,str) or not ID.fullmatch(sid):
        raise ValueError("Invalid scene ID")
    path=lib.find_project_json(root)
    cfg=lib.read_json(path)
    shotfile=root/"clip-memory/script/shotlist.json"
    if shotfile.is_file():
        shot=next((x for x in lib.read_json(shotfile).get("shots",[]) if x.get("id")==sid),{})
        if shot.get("src"):
            sid=shot["src"]
            if not isinstance(sid,str) or not ID.fullmatch(sid): raise ValueError("Invalid source ID")
    sc=next((s for s in cfg.get("scenes",[]) if s.get("id")==sid and s.get("enabled") is not False),None)
    if not sc: raise ValueError("No enabled source scene; finish storyboard first")
    return path,cfg,sc,sid

def path_for(root,sid,kind):
    if kind not in ("frame","video") or not ID.fullmatch(sid):
        raise ValueError("Invalid stage/source")
    return root/("frames" if kind=="frame" else "clips")/(sid+(".png" if kind=="frame" else ".mp4"))

def record_path(root,sid,kind):
    return root/"clip-memory/external-jobs"/(sid+"-"+kind+".json")

def atomic_json(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix=".external-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f: json.dump(data,f,ensure_ascii=False,indent=2)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)

def packet(project,sid,kind):
    root=Path(project).resolve()
    path,cfg,sc,sid=locate(root,sid)
    dest=path_for(root,sid,kind)
    if not sc.get("scene") or (kind=="video" and not sc.get("motion")):
        raise ValueError("Scene prompt not ready")
    r=subprocess.run(["node",str(lib.plugin_root()/"pipeline/external-prompt.js"),str(path),sid],
                     capture_output=True,encoding="utf-8",timeout=20,check=True)
    prompts=json.loads(r.stdout)
    canon=cfg.get("canon") or {}
    images=cfg.get("image") or {}
    video=cfg.get("video") or {}
    ratio=(images.get("aspect_ratio") if kind=="frame" else video.get("aspect_ratio")) or "9:16"
    if not re.fullmatch(r"[1-9][0-9]?:[1-9][0-9]?",str(ratio)): raise ValueError("Invalid aspect ratio")
    refs=[]
    files={}
    def add(rel,label):
        p=safe(root,rel)
        name="assets/"+str(len(files)+1).zfill(2)+"-"+p.name
        files[name]=p
        refs.append({"role":label,"file":name,"sha256":file_hash(p)})
    for ref in sc.get("refs") or []:
        local=(canon.get("local_refs") or {}).get(ref)
        url=(canon.get("refs") or {}).get(ref)
        if local: add(local,"anchor:"+ref)
        elif isinstance(url,str) and url.startswith("https://"): refs.append({"role":"anchor:"+ref,"url":url})
        else: raise ValueError("Missing canonical reference: "+ref+" (set canon.local_refs)")
    if kind=="video":
        frame=root/"frames"/(sid+".png")
        if frame.is_file(): add(str(frame.relative_to(root)),"starting_frame")
        elif not sc.get("video_refs"): raise ValueError("Starting frame missing")
        for rel in sc.get("video_refs") or []: add(rel,"video_reference")
        for rel in sc.get("audio_refs") or []: add(rel,"audio_reference")
    sec=lib.scene_seconds(sc,video) if kind=="video" else None
    if sec is not None and (not math.isfinite(sec) or sec<=0 or sec>120): raise ValueError("Invalid duration")
    manifest={"schema":1,"project":cfg.get("project") or root.name,"project_id":digest(str(root)),
      "scene":sid,"stage":kind,"filename":dest.relative_to(root).as_posix(),
      "aspect_ratio":ratio,"duration_seconds":sec,"timeline":sc.get("t"),"cut":sc.get("cut"),
      "prompt":prompts["frame" if kind=="frame" else "motion"],"references":refs,
      "review":"Required: native frame/clip guardian. Do not assume acceptance.",
      "planned_resolution":images.get("resolution") if kind=="frame" else video.get("resolution")}
    if sum(x.stat().st_size for x in files.values())>MAX_BYTES: raise ValueError("Reference package too large")
    manifest["fingerprint"]=digest(manifest)
    return manifest,files

def export_packet(project,sid,kind,provider):
    root=Path(project).resolve()
    if provider not in ("ChatGPT","Flow","Vids","Other"): raise ValueError("Choose external provider")
    with LOCK:
        m,files=packet(root,sid,kind)
        # Preview is always free, but handing work to production requires native gates.
        if not lib.read_marker(root,"script-ok.json",0) or not lib.read_marker(root,"prompts-ok.json",120):
            raise ValueError("Approve storyboard and run native prompt checks first (script-ok, prompts-ok)")
        if kind=="video" and any(r["role"]=="starting_frame" for r in m["references"]):
            problems=lib.frames_review_problems(root,[m["scene"]],m["project"])
            if problems: raise ValueError("Starting frame not accepted: "+"; ".join(problems))
        if path_for(root,m["scene"],kind).exists(): raise ValueError("Result already exists; review it before retake")
        m["provider"]=provider
        m["exported_at"]=now()
        o=io.BytesIO()
        with zipfile.ZipFile(o,"w",zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json",json.dumps(m,ensure_ascii=False,indent=2))
            z.writestr("prompt.txt",m["prompt"])
            z.writestr("README.txt", "Use prompt.txt and references. Return the resulting "+m["filename"]+" via the same scene."+chr(10)+"Keep canonical identity, aspect ratio and duration. Independent review required.")
            for name,p in files.items(): z.write(p,name)
        atomic_json(record_path(root,m["scene"],kind),dict(m,status="awaiting_return"))
        return o.getvalue(),m

def job_status(project,sid,kind):
    root=Path(project).resolve()
    _,_,_,src=locate(root,sid)
    rec=record_path(root,src,kind)
    return lib.read_json(rec) if rec.is_file() else {}

def probe(p):
    ff=Path(lib.load_config()["ffmpeg"])
    ffprobe=ff.with_name("ffprobe.exe" if ff.suffix.lower()==".exe" else "ffprobe")
    exe=str(ffprobe) if ffprobe.is_file() else shutil.which("ffprobe")
    if not exe: raise ValueError("ffprobe not available")
    r=subprocess.run([exe,"-v","error","-show_streams","-show_format","-of","json",str(p)],
                     capture_output=True,encoding="utf-8",timeout=30)
    if r.returncode: raise ValueError("Unreadable media")
    d=json.loads(r.stdout)
    v=next((s for s in d.get("streams",[]) if s.get("codec_type")=="video"),None)
    if not v or not v.get("width") or not v.get("height"): raise ValueError("No image/video stream")
    rotation=next((float(s.get("rotation",0)) for s in v.get("side_data_list",[]) if "rotation" in s),0)
    if rotation%360: raise ValueError("Rotated media; export in native orientation")
    return v,d.get("format") or {}

def import_result(project,sid,kind,data):
    root=Path(project).resolve()
    if not data or len(data)>MAX_BYTES: raise ValueError("Empty or oversized result")
    with LOCK:
        m,_=packet(root,sid,kind)
        src=m["scene"]; dest=path_for(root,src,kind)
        rec=record_path(root,src,kind)
        if not rec.is_file(): raise ValueError("Export a scene package first")
        job=lib.read_json(rec)
        if job.get("status")!="awaiting_return" or job.get("fingerprint")!=m["fingerprint"]:
            raise ValueError("Scene changed or result already returned; export an updated package")
        if dest.exists(): raise ValueError("Result already exists; no overwrite")
        dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.parent.resolve().is_relative_to(root): raise ValueError("Output outside project")
        with tempfile.TemporaryDirectory(prefix="external-",dir=dest.parent) as tmp:
            raw=Path(tmp)/"input.media";raw.write_bytes(data)
            v,fmt=probe(raw)
            w,h=int(v["width"]),int(v["height"]); arw,arh=map(int,m["aspect_ratio"].split(":"))
            if abs(w/h-arw/arh)/(arw/arh)>.015: raise ValueError(f"Wrong aspect ratio: {w}x{h}; expected {m['aspect_ratio']}")
            ff=lib.load_config()["ffmpeg"]
            if kind=="frame":
                if v.get("codec_name") not in ("png","mjpeg","webp") or "duration" in fmt and float(fmt.get("duration") or 0)>.1:
                    raise ValueError("Expected PNG, JPEG or WebP still image")
                candidate=Path(tmp)/"frame.png"
                r=subprocess.run([ff,"-v","error","-i",str(raw),"-frames:v","1","-threads","1",str(candidate)],capture_output=True,timeout=30)
                if r.returncode or not candidate.is_file(): raise ValueError("Could not decode image")
                duration=None
            else:
                if "mp4" not in str(fmt.get("format_name","")): raise ValueError("Expected an MP4 video")
                duration=float(v.get("duration") or fmt.get("duration") or 0)
                if not math.isfinite(duration) or duration+0.15<m["duration_seconds"]: raise ValueError(f"Video too short: {duration:.2f} s, need {m['duration_seconds']} s")
                # Preserve external video and original audio; no automatic trim or transcode.
                r=subprocess.run([ff,"-v","error","-xerror","-i",str(raw),"-map","0:v:0","-f","null","-"],capture_output=True,timeout=120)
                if r.returncode: raise ValueError("Video contains decoding errors")
                candidate=raw
            result_hash=file_hash(candidate)
            # Exclusive create: never overwrite previously accepted material.
            try:
                with dest.open("xb") as out, candidate.open("rb") as inp: shutil.copyfileobj(inp,out)
            except FileExistsError: raise ValueError("Result already exists; no overwrite") from None
            except Exception:
                dest.unlink(missing_ok=True);raise
            job.update(status="returned_for_review",returned_at=now(),sha256=result_hash,
                 source_sha256=hashlib.sha256(data).hexdigest(),width=w,height=h,actual_duration=duration)
            atomic_json(rec,job)
            return {"ok":True,"scene":src,"path":m["filename"],"status":job["status"],"width":w,"height":h,"duration":duration}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True)
    p.add_argument("--scene",required=True)
    p.add_argument("--kind",choices=["frame","video"],required=True)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument("--export",type=Path);g.add_argument("--return-file",type=Path);g.add_argument("--status",action="store_true")
    p.add_argument("--provider",default="Other",choices=["ChatGPT","Flow","Vids","Other"])
    a=p.parse_args()
    if a.export:
        data,m=export_packet(a.project,a.scene,a.kind,a.provider)
        with a.export.open("xb") as f:f.write(data)
        print(json.dumps(m,ensure_ascii=False))
    elif a.return_file:
        if a.return_file.stat().st_size>MAX_BYTES: raise ValueError("File too large")
        print(json.dumps(import_result(a.project,a.scene,a.kind,a.return_file.read_bytes()),ensure_ascii=False))
    else:print(json.dumps(job_status(a.project,a.scene,a.kind),ensure_ascii=False))

if __name__=="__main__":
    lib.setup_io();main()
