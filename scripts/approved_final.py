"""PILATUS: exact owner-approved output plus version-bound actual expense report.
Read-only; does not alter or satisfy production gates.
"""
import hashlib,json,math,re
from decimal import Decimal,InvalidOperation
from pathlib import Path

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def safe_file(root,rel,suffix):
    if not isinstance(rel,str) or not rel:
        return None
    path=Path(rel)
    if path.anchor or ".." in path.parts or path.suffix.lower()!=suffix:
        return None
    try:
        root=Path(root).resolve()
        target=(root/path).resolve()
        if root in target.parents and target.is_file():
            return target
    except (OSError,RuntimeError,ValueError):
        pass
    return None

def file_sha256(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):
            h.update(chunk)
    return h.hexdigest()

def amount(value):
    try:
        out=Decimal(str(value))
        return out if out.is_finite() and out>=0 else None
    except (InvalidOperation,ValueError,TypeError):
        return None

def approved_final(root):
    root=Path(root)
    marker=root/"APPROVED-FINAL.json"
    if not marker.is_file():
        return None
    def bad(reason):return {"verified":False,"error":reason}
    try:
        d=read_json(marker)
        if d.get("status")!="approved_for_release":
            return bad("approval status is not approved_for_release")
        rel=d.get("output")
        target=safe_file(root,rel,".mp4")
        digest=d.get("sha256")
        if not target or not Path(rel).parts or Path(rel).parts[0].lower()!="output":
            return bad("approved output is absent or not inside output/")
        if not isinstance(digest,str) or not re.fullmatch(r"[0-9a-fA-F]{64}",digest) or file_sha256(target)!=digest.lower():
            return bad("approved output does not match recorded SHA-256")
        if not all(isinstance(d.get(k),str) and d[k] for k in ("version","accepted_at")):
            return bad("approval version/date missing")
        duration=d.get("duration_seconds")
        if not isinstance(duration,(int,float)) or not math.isfinite(duration) or duration<=0:
            duration=None
        return {"verified":True,"status":"approved_for_release",
            "version":d["version"],"accepted_at":d["accepted_at"],"output":target.relative_to(root.resolve()).as_posix(),
            "sha256":digest.lower(),"duration_seconds":duration,"master_version":d.get("master_version"),
            "publication_status":d.get("publication_status") or "unknown",
            "paid_usd":float(amount(d.get("paid_usd"))) if amount(d.get("paid_usd")) is not None else None}
    except (OSError,ValueError,TypeError,AttributeError,RuntimeError):
        return bad("approval record unreadable or invalid")

def final_budget(root,approval=None):
    a=approved_final(root) if approval is None else approval
    if not a or not a.get("verified"):return None
    path=Path(root)/"clip-memory/reports/final-budget.json"
    try:
        d=read_json(path)
        if (d.get("status") not in ("closed_actual","incomplete_actual") or d.get("version")!=a["version"]
            or d.get("output_sha256")!=a["sha256"] or Path(d.get("output",""))!=Path(a["output"])):
            return None
        total=amount(d.get("paid_usd"));items=d.get("items")
        if d.get("status")=="incomplete_actual":
            if d.get("paid_usd") is not None or not isinstance(items,list):return None
            if any(not isinstance(i,dict) or (i.get("paid_usd") is not None and amount(i.get("paid_usd")) is None) for i in items):return None
            return d
        if total is None or not isinstance(items,list) or not items or (a.get("paid_usd") is not None and total!=amount(a["paid_usd"])):
            return None
        if any(not isinstance(i,dict) or amount(i.get("paid_usd")) is None for i in items):return None
        if sum(amount(i["paid_usd"]) for i in items)!=total:return None
        return d
    except (OSError,ValueError,TypeError,AttributeError):
        return None


def final_assembly(root,approval=None):
    """Exact final-segment index. All files must still match the reconciled manifest."""
    a=approved_final(root) if approval is None else approval
    if not a or not a.get("verified"):return None
    root=Path(root)
    try:
        d=read_json(root/"clip-memory/reports/final-assembly.json")
        if (d.get("status")!="verified_final_assembly" or d.get("version")!=a["version"]
            or d.get("output_sha256")!=a["sha256"] or Path(d.get("output",""))!=Path(a["output"])):
            return None
        parts=d.get("parts")
        if not isinstance(parts,list) or not parts or len(parts)!=d.get("fragment_count"):return None
        ids=set();plans=set();end=0.
        for part in parts:
            name=part["id"];target=safe_file(root,part.get("file"),".mp4")
            if not isinstance(name,str) or name in ids or not target or file_sha256(target)!=part["sha256"]:return None
            start=float(part["start"]);stop=float(part["end"])
            if not(math.isfinite(start) and math.isfinite(stop) and abs(start-end)<.02 and stop>start):return None
            group=part.get("plans")
            if not isinstance(group,list) or not group or any(not isinstance(x,str) or not x or x in plans for x in group) or len(group)!=len(set(group)):
                return None
            ids.add(name);plans.update(group);end=stop
        if len(plans)!=d.get("covered_plan_count"):return None
        if a.get("duration_seconds") is not None and abs(end-a["duration_seconds"])>.05:return None
        return d
    except (OSError,ValueError,TypeError,AttributeError,KeyError,RuntimeError):
        return None

def summary(root,a,b):
    rows=[]
    if a and a.get("verified"):
        rows.append("  \u0424\u0438\u043d\u0430\u043b \u043f\u0440\u0438\u043d\u044f\u0442 \u0430\u0432\u0442\u043e\u0440\u043e\u043c: {} | {}".format(a["version"],a["output"]))
        montage=final_assembly(root,a)
        if montage:
            rows.append("  \u0424\u0440\u0430\u0433\u043c\u0435\u043d\u0442\u043e\u0432 \u0432 \u0444\u0438\u043d\u0430\u043b\u0435: {} | \u043f\u043b\u0430\u043d\u043e\u0432 \u043e\u0445\u0432\u0430\u0447\u0435\u043d\u043e: {}".format(montage["fragment_count"],montage["covered_plan_count"]))
        if a.get("duration_seconds") is not None:
            rows.append("  \u0425\u0440\u043e\u043d\u043e\u043c\u0435\u0442\u0440\u0430\u0436: {:.2f} \u0441".format(a["duration_seconds"]))
        pub=a.get("publication_status")
        pub_label={"not_scheduled":"\u043d\u0435 \u0437\u0430\u043f\u043b\u0430\u043d\u0438\u0440\u043e\u0432\u0430\u043d\u0430","unknown":"\u043d\u0435\u0442 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0438\u044f","published_tiktok":"TikTok \u043e\u043f\u0443\u0431\u043b\u0438\u043a\u043e\u0432\u0430\u043d","published_on_confirmed_platforms":"\u0432\u044b\u0448\u0435\u043b \u043d\u0430 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0451\u043d\u043d\u044b\u0445 \u043f\u043b\u043e\u0449\u0430\u0434\u043a\u0430\u0445"}
        rows.append("  \u041f\u0443\u0431\u043b\u0438\u043a\u0430\u0446\u0438\u044f: "+pub_label.get(pub,str(pub)))
        if b and b.get("status")=="closed_actual":
            rows.append("  \u0421\u043c\u0435\u0442\u0430 \u0437\u0430\u043a\u0440\u044b\u0442\u0430 (\u0444\u0430\u043a\u0442 \u0432\u0438\u0434\u0435\u043e\u0433\u0435\u043d\u0435\u0440\u0430\u0446\u0438\u0439): $%.2f"%b["paid_usd"])
            for i in b["items"]:
                row="    %s: $%.2f"%(i.get("label",i.get("id","")),i["paid_usd"])
                if "generated_seconds" in i:row+=", %s \u0441"%i["generated_seconds"]
                if "bonus_credits" in i:row+=", %s \u0431\u043e\u043d\u0443\u0441\u043d\u044b\u0445 \u043a\u0440\u0435\u0434\u0438\u0442\u043e\u0432"%i["bonus_credits"]
                if "quota_seconds" in i:row+=", %s \u0441 \u043a\u0432\u043e\u0442\u044b"%i["quota_seconds"]
                rows.append(row)
        elif b and b.get("status")=="incomplete_actual":
            rows.append("  \u0421\u043c\u0435\u0442\u0430 \u043d\u0435\u043f\u043e\u043b\u043d\u0430\u044f: \u043e\u0431\u0449\u0438\u0435 \u0440\u0430\u0441\u0445\u043e\u0434\u044b \u043d\u0435\u0438\u0437\u0432\u0435\u0441\u0442\u043d\u044b.")
            for i in b.get("items",[]):
                rows.append("    %s: %s \u0441 \u043a\u0432\u043e\u0442\u044b"%(i.get("label",""),i.get("quota_seconds","?")))
        else:rows.append("  \u0424\u0430\u043a\u0442\u0438\u0447\u0435\u0441\u043a\u0430\u044f \u0441\u043c\u0435\u0442\u0430 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0435\u043d\u0430.")
    elif a:rows.append("  [!] APPROVED-FINAL.json: "+a.get("error","invalid"))
    return rows
