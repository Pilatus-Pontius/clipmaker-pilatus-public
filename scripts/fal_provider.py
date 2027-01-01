"""PILATUS local fal provider. No use of Kie for fal jobs.
Quote/approve/shoot are separate; only shoot may invoke a paid endpoint.
"""
import argparse, datetime as dt, hashlib, json, os, re, subprocess, sys, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from urllib.parse import urlparse

import clip_lib as lib
MODEL = "alibaba/happy-wan/reference-to-video"
PRIME = "alibaba/happy-wan/prime/reference-to-video"
MODEL_MAP = {"happywan/video": MODEL, "happywan/video-prime": PRIME, MODEL: MODEL, PRIME: PRIME}
BASE = "https://api.fal.ai/v1"
QUEUE = "https://queue.fal.run"
TTL = 20 * 60
PROMO_END = dt.datetime(2027, 1, 14, tzinfo=dt.timezone.utc)
RATE = {MODEL: {"480p": "0.05", "720p": "0.10", "1080p": "0.20"},
        PRIME: {"480p": "0.068", "720p": "0.14", "1080p": "0.28"}}

def now(): return dt.datetime.now(dt.timezone.utc).isoformat()
def cost(x):
    v = Decimal(str(x))
    if not v.is_finite() or v < 0: raise ValueError("Invalid USD amount")
    return v
def read(p): return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def write(p, obj):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
def append(p, obj):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n"); f.flush(); os.fsync(f.fileno())
def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()
def read_key(name):
    # No secrets emitted or saved inside projects/repository. Keep .env outside plugin.
    v=os.environ.get(name)
    if v: return v.strip()
    secure=lib.user_dir() / (name+".dpapi")
    if os.name=="nt" and secure.is_file():
        import dpapi_key
        return dpapi_key.load(secure)
    p=lib.user_dir() / "fal.env"
    if p.is_file():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith(name+"="): return line.split("=",1)[1].strip().strip("'\"")
    return None
def json_http(url, key, data=None, extra=None):
    if urlparse(url).scheme != "https" or urlparse(url).hostname not in ("api.fal.ai","queue.fal.run"):
        raise ValueError("Unexpected fal API host")
    h={"Authorization":"Key "+key, "Accept":"application/json"}
    if extra: h.update(extra)
    b=None if data is None else json.dumps(data).encode()
    if b is not None: h["Content-Type"]="application/json"
    try:
        with urlopen(Request(url, data=b, headers=h), timeout=40) as r:
            return json.loads(r.read())
    except HTTPError as e: raise RuntimeError("fal HTTP "+str(e.code)) from None
def fetch_balance(key=None, reader=json_http):
    key=key or read_key("FAL_BILLING_KEY") or read_key("FAL_KEY")
    if not key: raise RuntimeError("No FAL_BILLING_KEY or FAL_KEY; balance unavailable")
    r=reader(BASE+"/account/billing?expand=credits",key)
    c=r.get("credits") or {}
    if c.get("currency")!="USD" or c.get("current_balance") is None: raise RuntimeError("fal balance missing or non-USD")
    return {"balance_usd": str(cost(c["current_balance"])), "observed_at": now(), "account":r.get("username"), "source":"fal account billing"}
def balance_cache():
    try: return read(lib.user_dir()/"fal-balance.json")
    except (OSError, ValueError): return {"balance_usd":None,"status":"not_configured"}
def refresh_balance():
    try:
        r=fetch_balance()
    except Exception as e:
        r={"balance_usd":None,"observed_at":now(),"error":str(e),"status":"unavailable"}
    write(lib.user_dir()/"fal-balance.json",r)
    return r
def get_project(p):
    p=Path(p).resolve()
    if p.is_file(): return p.parent, p, read(p)
    f=lib.find_project_json(p); return p, f, read(f)
def local_ref(root, rel, kinds, limit):
    p=(root / rel).resolve()
    if not p.is_relative_to(root) or not p.is_file() or p.suffix.lower() not in kinds or p.stat().st_size > limit:
        raise ValueError("Missing, outside project, unsupported or oversized reference: "+str(rel))
    return {"file":str(p.relative_to(root)).replace("\\","/"),"sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
def duration_audio(p):
    ff=lib.load_config().get("ffmpeg") or "ffmpeg"
    r=subprocess.run([ff,"-hide_banner","-i",str(p)],capture_output=True,text=True,encoding="utf-8",errors="replace")
    m=re.search(r"Duration: (\d+):(\d+):([\d.]+)",r.stderr)
    if not m: raise ValueError("Cannot measure audio "+p.name)
    return int(m[1])*3600+int(m[2])*60+float(m[3])
def request_plan(p, ids):
    root, f, cfg=get_project(p)
    if not (root/"clip-memory").is_dir(): raise ValueError("Not a ClipMaker project")
    v=cfg.get("video") or {}
    if v.get("provider")!="fal": raise ValueError("Set video.provider to fal explicitly; no silent fallback")
    model=MODEL_MAP.get(v.get("model"))
    res=str(v.get("resolution","")).lower()
    if not model or res not in RATE[model]: raise ValueError("Unsupported model/resolution; HappyWan only in this release")
    if v.get("aspect_ratio")!="9:16": raise ValueError("Expected 9:16")
    if not ids or len(ids)>5 or len(ids)!=len(set(ids)): raise ValueError("Specify 1–5 unique scene IDs with --only")
    by={s.get("id"):s for s in cfg.get("scenes",[]) if s.get("enabled",True)}
    jobs=[]
    for sid in ids:
        if not re.fullmatch(r"[A-Za-z0-9_-]+",sid) or sid not in by: raise ValueError("Unknown or invalid scene: "+sid)
        s=by[sid]; n=s.get("duration",v.get("duration"))
        if not isinstance(n,int) or isinstance(n,bool) or not 2<=n<=45: raise ValueError("Invalid whole-second duration: "+sid)
        prompt=str(s.get("motion") or "").strip()
        canon=(cfg.get("canon") or {}).get("must") or []
        if isinstance(canon,str): canon=[canon]
        prompt+="\n\n"+"\n".join(canon)
        if not s.get("motion") or len(prompt)>25000: raise ValueError("No/oversized motion prompt")
        if s.get("video_inputs") or s.get("reference_video_urls") or s.get("drive"): raise ValueError("Input video not yet supported; do not underestimate")
        refs=[local_ref(root,x,{".png",".jpg",".jpeg",".webp"},30*1024*1024) for x in s.get("video_refs",[])]
        audio=[local_ref(root,x,{".wav",".mp3"},15*1024*1024) for x in s.get("audio_refs",[])]
        if not 1<=len(refs)<=50 or len(audio)>10: raise ValueError("1–50 image refs, up to 10 audio refs")
        ds=[duration_audio(root/x["file"]) for x in audio]
        if any(not 1.98<=d<=45.02 for d in ds) or sum(ds)>45.02: raise ValueError("Audio reference exceeds duration limits")
        if audio and abs(sum(ds)-n)>0.15: raise ValueError("Audio reference duration differs from planned video; trim/pad to intended duration")
        if (root/"clips"/(sid+".mp4")).exists(): raise ValueError("Clip already exists; use a new scene ID for a retake")
        job={"scene":sid,"model":model,"duration":n,"resolution":res,"aspect_ratio":"9:16","audio":True,"motion":prompt,"images":refs,"audio_refs":audio}
        jobs.append(job)
    return root, jobs
def public_total(jobs):
    factor=Decimal("0.5") if dt.datetime.now(dt.timezone.utc)<PROMO_END else Decimal("1")
    return sum((cost(RATE[j["model"]][j["resolution"]])*j["duration"]*factor for j in jobs),Decimal(0))
def live_total(jobs,key,reader=json_http):
    # Only pricing dimensions sent; no media upload or private story content.
    items=[{"endpoint_id":j["model"],"input":{"prompt":"A subject in a scene.","duration":j["duration"],"resolution":j["resolution"],"aspect_ratio":j["aspect_ratio"],"audio":True,"reference_image_urls":["https://example.com/reference.png"]}} for j in jobs]
    q=reader(BASE+"/models/pricing/estimate?expand=account_pricing",key,{"items":items})
    if q.get("currency")!="USD" or q.get("status")!="complete" or q.get("pricing")!="account" or q.get("confidence")!="exact" or q.get("cost_total") is None:
        raise RuntimeError("fal account quote incomplete; no paid generation")
    if len(q.get("items") or [])!=len(jobs) or any(x.get("cost_total") is None or x.get("error") for x in q["items"]):
        raise RuntimeError("fal pricing incomplete")
    return cost(q["cost_total"]), [str(cost(x["cost_total"])) for x in q["items"]]
def quote_path(root): return root/"clip-memory"/"reports"/"fal-budget.json"
def approval_path(root): return root/".gates"/"fal-approved.json"
def ledger_path(root): return root/"clips"/"fal-ledger.jsonl"
def led(root):
    p=ledger_path(root); return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []
def unresolved(root, ids):
    for sid in ids:
        ev=[x for x in led(root) if x.get("scene")==sid]
        if ev and ev[-1].get("event") not in ("downloaded","confirmed_failed"):
            raise RuntimeError("Unresolved previous request for "+sid+"; recover it, no duplicate charge")
def plan(root,jobs,live):
    q={"provider":"fal","created_at":now(),"jobs":jobs,"fingerprint":digest(jobs),"live":False,"verdict":"ESTIMATE","usd":str(public_total(jobs)),"pricing":"public estimate"}
    if live:
        key=read_key("FAL_KEY")
        if not key: raise RuntimeError("FAL_KEY not configured")
        b=refresh_balance()
        if b.get("balance_usd") is None: raise RuntimeError("Live balance unavailable: "+str(b.get("error")))
        total, each=live_total(jobs,key)
        q.update(live=True,usd=str(total),pricing="account",balance=b,items_usd=each,verdict="READY_FOR_APPROVAL" if cost(b["balance_usd"])>=total else "BLOCKER")
    write(quote_path(root),q); return q
def fresh(q):
    age=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(q["created_at"])).total_seconds()
    if not 0<=age<=TTL: raise RuntimeError("Quote expired; recalculate")
def approve(root,jobs,fp,maximum,note):
    q=read(quote_path(root)); fresh(q)
    if q.get("verdict")!="READY_FOR_APPROVAL" or not q.get("live") or q.get("fingerprint")!=fp or digest(jobs)!=fp: raise RuntimeError("Approval requires matching fresh live quote")
    maximum=cost(maximum)
    if not cost(q["usd"])<=maximum<=cost(q["balance"]["balance_usd"]): raise RuntimeError("Approval cap below estimate or above balance")
    if not note.strip(): raise ValueError("Explicit owner approval note required")
    a={"provider":"fal","fingerprint":fp,"approved_at":now(),"max_usd":str(maximum),"note":note,"quote_created_at":q["created_at"]}
    write(approval_path(root),a); return a
def validate_approval(root,jobs):
    for name, ttl in (("script-ok.json",0),("prompts-ok.json",120)):
        if not lib.read_marker(root,name,ttl): raise RuntimeError("Native ClipMaker gate missing: "+name)
    q=read(quote_path(root)); fresh(q)
    a=read(approval_path(root))
    if not q.get("live") or q.get("verdict")!="READY_FOR_APPROVAL" or a.get("provider")!="fal" or a.get("fingerprint")!=digest(jobs) or q.get("fingerprint")!=digest(jobs) or a.get("quote_created_at")!=q["created_at"]: raise RuntimeError("No matching approval")
    unresolved(root,[j["scene"] for j in jobs]); return q,a
def download(url,dest):
    u=urlparse(url)
    if u.scheme!="https" or not(u.hostname and (u.hostname=="fal.media" or u.hostname.endswith(".fal.media"))): raise RuntimeError("Unexpected result URL host")
    tmp=dest.with_suffix(".mp4.part")
    with urlopen(url,timeout=90) as r, tmp.open("wb") as f:
        while True:
            b=r.read(1024*1024)
            if not b: break
            f.write(b)
    if not tmp.stat().st_size: raise RuntimeError("Empty video")
    os.replace(tmp,dest)
def queue_path(model,request_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]+",request_id): raise ValueError("Invalid request id")
    owner,app,*_=model.split("/")
    return QUEUE+"/"+owner+"/"+app+"/requests/"+request_id
def wait_result(model,rid,key):
    url=queue_path(model,rid)
    for _ in range(360):
        st=json_http(url+"/status",key)
        if st.get("status")=="COMPLETED": return json_http(url,key)
        if st.get("status") not in ("IN_QUEUE","IN_PROGRESS"): raise RuntimeError("Unexpected queue status; request retained for recovery")
        time.sleep(10)
    raise RuntimeError("Queue timeout: recover by request ID; do not resubmit")
def verify_video(p,n,res):
    ff=lib.load_config().get("ffmpeg") or "ffmpeg"
    e=subprocess.run([ff,"-hide_banner","-i",str(p)],capture_output=True,text=True,encoding="utf-8",errors="replace").stderr
    m=re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})(?=[\s,\[])",e)
    d=re.search(r"Duration: (\d+):(\d+):([\d.]+)",e)
    if not m or not d: return "Unreadable video"
    width,height=int(m[1]),int(m[2]); seconds=int(d[1])*3600+int(d[2])*60+float(d[3])
    if abs(width/height-9/16)>0.02 or abs(seconds-n)>0.2 or width<int(res[:-1])*0.95: return f"Unexpected output {width}x{height}, {seconds}s"
    return None
def shoot(root,jobs):
    q,a=validate_approval(root,jobs); key=read_key("FAL_KEY")
    if not key: raise RuntimeError("No FAL_KEY")
    # Global single-writer lock; crash leaves it for manual reconciliation (do not auto-unlock).
    lock=lib.user_dir()/"fal-shoot.lock"; lock.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    os.close(fd)
    consumed=False
    try:
        live,each=live_total(jobs,key); before=refresh_balance()
        if before.get("balance_usd") is None or live>cost(a["max_usd"]) or live>cost(before["balance_usd"]): raise RuntimeError("Live budget/balance check failed")
        if live>cost(q["usd"]): raise RuntimeError("Price increased: obtain new approval")
        used=approval_path(root).with_name("fal-approval-used-"+str(time.time_ns())+".json")
        os.replace(approval_path(root),used); consumed=True
        # SDK uploads only the exact approved files, after the gate. Request submission is REST, no client retry.
        os.environ["FAL_KEY"]=key
        import fal_client
        out=root/"clips"; out.mkdir(exist_ok=True)
        for j,est in zip(jobs,each):
            sid=j["scene"]
            # Check price and balance again before each paid request.
            price,_=live_total([j],key); bal=refresh_balance()
            if bal.get("balance_usd") is None or price>cost(est) or price>cost(bal["balance_usd"]): raise RuntimeError("Stop before "+sid+": price/balance changed")
            images=[fal_client.upload_file(root/x["file"]) for x in j["images"]]
            audios=[fal_client.upload_file(root/x["file"]) for x in j["audio_refs"]]
            payload={"prompt":j["motion"],"reference_image_urls":images,"duration":j["duration"],"resolution":j["resolution"],"aspect_ratio":"9:16","audio":True}
            if audios: payload["reference_audio_urls"]=audios
            append(ledger_path(root),{"event":"intent","scene":sid,"model":j["model"],"at":now(),"estimated_usd":str(price)})
            task=json_http(QUEUE+"/"+j["model"],key,payload,{"X-Fal-No-Retry":"1"})
            rid=task["request_id"]
            append(ledger_path(root),{"event":"submitted","scene":sid,"request_id":rid,"model":j["model"],"at":now(),"estimated_usd":str(price)})
            append(out/"tasks.jsonl",{"at":now(),"scene":sid,"taskId":rid,"provider":"fal","model":j["model"],"duration":j["duration"],"resolution":j["resolution"]})
            r=wait_result(j["model"],rid,key); dest=out/(sid+".mp4")
            download(r["video"]["url"],dest)
            problem=verify_video(dest,j["duration"],j["resolution"])
            append(ledger_path(root),{"event":"downloaded","scene":sid,"request_id":rid,"model":j["model"],"at":now(),"format_problem":problem,"estimated_usd":str(price)})
            if problem: raise RuntimeError(problem+"; paid clip requires review")
        print("Downloaded. Render is not accepted until ClipMaker review.")
    finally:
        if consumed:
            after=refresh_balance()
            delta=None
            if after.get("balance_usd") is not None:
                delta=str(cost(before["balance_usd"])-cost(after["balance_usd"]))
            append(ledger_path(root),{"event":"batch_balance","at":now(),"balance_before":before,"balance_after":after,"account_delta_usd":delta,"attribution":"account-wide difference, not exact per-request charge"})
        lock.unlink(missing_ok=True)
def recover(root,sid):
    ev=[x for x in led(root) if x.get("scene")==sid and x.get("event")=="submitted"]
    if not ev: raise RuntimeError("No known request ID; reconcile on fal dashboard")
    x=ev[-1]; key=read_key("FAL_KEY")
    if not key: raise RuntimeError("No FAL_KEY")
    r=wait_result(x["model"],x["request_id"],key)
    dest=root/"clips"/(sid+".mp4")
    if dest.exists(): raise RuntimeError("Local clip already exists")
    download(r["video"]["url"],dest)
    append(ledger_path(root),{"event":"downloaded","scene":sid,"request_id":x["request_id"],"at":now(),"recovered":True})
    refresh_balance()
def main():
    p=argparse.ArgumentParser(description="Local PILATUS fal/HappyWan provider")
    p.add_argument("command",choices=["balance","plan","approve","shoot","recover"])
    p.add_argument("--project");p.add_argument("--only");p.add_argument("--live",action="store_true")
    p.add_argument("--quote");p.add_argument("--max-usd");p.add_argument("--approval-note",default="")
    a=p.parse_args()
    if a.command=="balance":
        r=refresh_balance();print(json.dumps(r,ensure_ascii=False));return 0 if r.get("balance_usd") is not None else 2
    if not a.project or not a.only: raise ValueError("--project and --only required")
    ids=a.only.split(",")
    if a.command=="recover":
        if len(ids)!=1 or not re.fullmatch(r"[A-Za-z0-9_-]+",ids[0]): raise ValueError("One scene ID")
        root,_,_=get_project(a.project);recover(root,ids[0]);return 0
    root,jobs=request_plan(a.project,ids)
    if a.command=="plan":
        q=plan(root,jobs,a.live);print(json.dumps({k:v for k,v in q.items() if k!="jobs"},ensure_ascii=False))
    elif a.command=="approve": print(json.dumps(approve(root,jobs,a.quote,a.max_usd,a.approval_note),ensure_ascii=False))
    else: shoot(root,jobs)
    return 0
if __name__=="__main__":
    try: sys.exit(main())
    except Exception as e: print("STOP:", e,file=sys.stderr);sys.exit(3)

