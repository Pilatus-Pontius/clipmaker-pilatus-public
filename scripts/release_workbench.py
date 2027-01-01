"""Local-only capability review and version-bound YouTube packaging. No upload, no paid API."""
import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import approved_final as final
import capabilities
import clip_lib as lib

EVIDENCE = (
    ("Сетка трека", "clip-memory/song/grid.json"),
    ("Пословные тайминги", "clip-memory/song/words.json"),
    ("Шот-лист", "clip-memory/script/shotlist.json"),
    ("Канон камеры", "clip-memory/canon/camera.json"),
    ("Приёмка кадров", "clip-memory/reports/frames-review.json"),
    ("Разбор склеек", "clip-memory/reports/cuts-review.json"),
    ("Журнал решений", "clip-memory/reports/decisions.jsonl"),
    ("Итоговая сборка", "clip-memory/reports/final-assembly.json"),
    ("Фактическая смета", "clip-memory/reports/final-budget.json"),
)

def child(root, rel):
    root=Path(root).resolve()
    result=(root/rel).resolve()
    if root not in result.parents:
        raise ValueError("path outside project")
    return result

def metadata(path):
    try:
        data=lib.read_json(path)
        return data if isinstance(data,dict) else {}
    except (OSError,ValueError,TypeError):
        return {}

def package_dir(root,a,mode):
    return child(root,"output/release-packages/"+a["sha256"][:16]+"/"+mode)

def package_status(root,a,mode):
    if not a or not a.get("verified"):
        return {"mode":mode,"status":"no_verified_final"}
    directory=package_dir(root,a,mode)
    d=metadata(directory/"release.json")
    r={"mode":mode,"status":"stale_or_incomplete" if directory.exists() else "not_prepared"}
    if d.get("status")!="prepared_not_published" or d.get("source_sha256")!=a["sha256"]:
        return r
    try:
        fs=d["files"]
        for k in ("video","cover","sheet","upstream_record"):
            path=child(directory,fs[k])
            if not path.is_file() or final.file_sha256(path)!=d["file_sha256"][k]:
                return r
    except (KeyError,TypeError,OSError,ValueError):
        return r
    return {"mode":mode,"status":"prepared_not_published","dir":directory.relative_to(Path(root).resolve()).as_posix(),"files":fs,"cover_status":d["cover_status"]}

def snapshot(root,approval=None):
    root=Path(root).resolve()
    data=capabilities.load_map()
    kind=capabilities.project_kind(root)
    decisions=capabilities.decisions(root)
    name,profile,err=lib.project_platform(root)
    items=[]
    for item in data["items"]:
        if kind not in item.get("kinds",capabilities.KINDS): continue
        x=dict(item)
        x["run"]=[capabilities.fill(t,root) for t in item["run"]]
        record=decisions.get(item["id"],{})
        x["decision"]=record.get("choice") or "unreviewed"
        x["reason"]=record.get("reason") or ""
        items.append(x)
    a=final.approved_final(root) if approval is None else approval
    sh=metadata(root/"clip-memory/script/shotlist.json")
    shots=sh.get("shots") or []
    return {"items":items,"stages":data["stages"],"map_errors":capabilities.problems(data),
      "decided":sum(x["decision"] in ("take","skip") for x in items),
      "platform":{"name":name,"profile":profile or {},"error":err},
      "evidence":[{"name":label,"path":rel,"present":(root/rel).is_file()} for label,rel in EVIDENCE],
      "continuity":{"shots":len(shots),"joints":len(sh.get("joints") or []),
        **{k:sum(bool(x.get(k)) for x in shots if isinstance(x,dict)) for k in ("dir","states","hit")}},
      "release":{"approved":bool(a and a.get("verified")),"source":a.get("output") if a and a.get("verified") else None,
        "packages":[package_status(root,a,mode) for mode in ("shorts","long")]}}

def record_decision(root, item_id, choice, reason):
    root=Path(root).resolve()
    lib.find_project_json(root)
    if not isinstance(item_id,str) or choice not in ("take","skip"):
        raise ValueError("unknown capability or choice")
    reason=reason.strip() if isinstance(reason,str) else ""
    if not 5<=len(reason)<=1000:
        raise ValueError("specific reason required (5–1000 characters)")
    kind=capabilities.project_kind(root)
    data=capabilities.load_map()
    if not any(i["id"]==item_id and kind in i.get("kinds",capabilities.KINDS) for i in data["items"]):
        raise ValueError("capability is not applicable to project")
    lib.log_decision(root,"capability",item_id,choice,reason,source="studio")
    return {"ok":True,"decision":choice,"reason":reason}


def pack_youtube(args):
    import youtube_pack as yp
    root=Path(args.project).resolve()
    lib.find_project_json(root)
    a=final.approved_final(root)
    if not a or not a.get("verified"):
        raise ValueError("No verified owner-approved final video")
    master=child(root,a["output"])
    ffmpeg=lib.load_config().get("ffmpeg")
    if not ffmpeg or not Path(ffmpeg).is_file(): raise ValueError("ffmpeg unavailable")
    meta=yp.info(ffmpeg,master)
    if not math.isfinite(args.thumb_at) or not 0<=args.thumb_at<meta["duration"]:
        raise ValueError("thumbnail timestamp outside video")
    desc=Path(args.description_file).resolve()
    description=desc.read_text(encoding="utf-8-sig").strip()
    if not description: raise ValueError("description is empty")
    stop,_=yp.check(args.mode,meta,args.fit)
    stop+=yp.text_problems(args.title,description,args.tags)
    if stop: raise ValueError("; ".join(stop))
    if args.fit and args.mode!="long": raise ValueError("fit is only for long")
    custom=None
    if args.cover:
        if args.mode!="long": raise ValueError("Shorts uses selected frame")
        custom=Path(args.cover).resolve()
        if custom.suffix.lower() not in (".jpg",".jpeg"): raise ValueError("selected cover must be JPEG")
        fp=shutil.which("ffprobe")
        if not fp: raise ValueError("ffprobe required for selected cover")
        result=subprocess.run([fp,"-v","error","-select_streams","v:0","-show_entries","stream=width,height,codec_name","-of","json",str(custom)],capture_output=True,check=True,text=True)
        im=json.loads(result.stdout)["streams"][0]
        if (im["width"],im["height"],im["codec_name"])!=(1280,720,"mjpeg") or custom.stat().st_size>2*1024*1024:
            raise ValueError("selected cover must be JPEG 1280x720, at most 2 MiB")
    target=package_dir(root,a,args.mode)
    if target.exists(): raise ValueError("Package already exists; previous files are preserved")
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="staging-",dir=target.parent) as t:
        stage=Path(t)/"package";stage.mkdir()
        cmd=[sys.executable,str(lib.plugin_root()/"scripts/youtube_pack.py"),"--project",str(root),"--master",str(master),"--as",args.mode,"--out-dir",str(stage),"--title",args.title,"--description-file",str(desc),"--thumb-at",str(args.thumb_at)]
        if args.fit: cmd+=["--fit",args.fit]
        if args.tags: cmd+=["--tags",*args.tags]
        subprocess.run(cmd,check=True)
        def only(glob):
            files=list(stage.glob(glob))
            if len(files)!=1: raise ValueError("expected exactly one "+glob)
            return files[0]
        fs={"video":only("*.mp4"),"cover":only("*.jpg"),"sheet":only("*.md"),"upstream_record":only("*.json")}
        if custom: shutil.copyfile(custom,fs["cover"])
        current=final.approved_final(root)
        if not current or not current.get("verified") or current["sha256"]!=a["sha256"]:
            raise ValueError("approved master changed during packaging")
        record={"status":"prepared_not_published","mode":args.mode,"source":a["output"],"source_sha256":a["sha256"],"version":a["version"],"title":args.title,"cover_status":"selected_jpeg_format_verified" if custom else "candidate_frame_requires_review","files":{k:v.name for k,v in fs.items()},"file_sha256":{k:final.file_sha256(v) for k,v in fs.items()}}
        lib.write_json(stage/"release.json",record)
        if target.exists(): raise ValueError("another package appeared; original retained")
        stage.rename(target)
    return package_status(root,a,args.mode)

def main():
    lib.setup_io()
    p=argparse.ArgumentParser()
    p.add_argument("--project",required=True)
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("check")
    y=sub.add_parser("pack-youtube")
    y.add_argument("--as",dest="mode",required=True,choices=("shorts","long"))
    y.add_argument("--title",required=True);y.add_argument("--description-file",required=True)
    y.add_argument("--tags",nargs="*",default=[]);y.add_argument("--thumb-at",type=float,default=0)
    y.add_argument("--fit",choices=("blur","panels"));y.add_argument("--cover")
    args=p.parse_args()
    try:
        result=snapshot(args.project) if args.command=="check" else pack_youtube(args)
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (OSError,ValueError,TypeError,subprocess.CalledProcessError) as e:
        p.exit(2,"STOP: "+str(e)+"\n")

if __name__=="__main__":
    main()
