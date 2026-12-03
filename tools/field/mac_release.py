"""Run the field acceptance scenarios against one already-started production build on macOS."""
import argparse
import hashlib
import json
import os
import platform
import subprocess as sp
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
AI = ROOT / "services/ai/.venv/bin/python"
BASE = "http://127.0.0.1:3111"
LAB = "http://127.0.0.1:3112"
ART = ROOT / "artifacts/现场赛冲刺"

def release():
    def sha(file):
        return hashlib.sha256(file.read_bytes()).hexdigest()
    sources = {p.relative_to(ROOT / "services/ai").as_posix(): sha(p)
               for p in sorted((ROOT / "services/ai/askdata").rglob("*.py"))}
    return {"jar_sha256": sha(ROOT / "apps/core/target/askdata-standalone.jar"),
            "ai_files": sources, "ai_sha256": hashlib.sha256(json.dumps(sources,sort_keys=True).encode()).hexdigest(),
            "platform": platform.platform()}

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("group", choices=["performance","access","documents","modeling","quality","cross","api"])
    ap.add_argument("output", type=Path)
    args = ap.parse_args()
    out = args.output.resolve()
    out.mkdir(exist_ok=True, parents=True)
    stamp = out / "release.json"
    version = release()
    if stamp.exists() and json.loads(stamp.read_text()) != version:
        raise ValueError("工作树或生产 JAR 与冻结版不同")
    if not stamp.exists():
        stamp.write_text(json.dumps(version,ensure_ascii=False,indent=2))
    work = out / args.group
    work.mkdir(exist_ok=True)
    pages = work / "pages"
    pages.mkdir(exist_ok=True)
    report = []
    def run(label, prog, *params):
        start = time.time()
        with (work / (label+".log")).open("w") as log:
            proc = sp.run([str(x) for x in [prog, *params]],cwd=ROOT,stdout=log,stderr=sp.STDOUT)
        report.append(dict(check=label, started=start, seconds=round(time.time()-start,2), exit_code=proc.returncode))
        (work / "checks.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(args.group,label,proc.returncode,flush=True)
        return proc.returncode == 0
    def py(label,file,*argv):
        return run(label, AI, HERE / (file+".py"), *argv)
    def node(label,file,*argv):
        return run(label, "node", HERE / (file+".cjs"), *argv)
    group = args.group
    if group=="performance":
        saved = ROOT / "tools/local/.run/sprint-mac/p3.local"
        if saved.exists() and "FIELD_LOAD_PASSWORD" not in os.environ:
            os.environ["FIELD_LOAD_PASSWORD"] = saved.read_text().strip()
        for label,test in [("P1","profile"),("P2-1","import"),("P2-2","import"),("P2-3","import")]:
            py(label,"bench",test,"--base",BASE,"--data",ART/"容量来源","--out",work/(label+".json"))
        table = json.loads((work/"P2-1.json").read_text()).get("table")
        py("P3","concurrency","--base",BASE,"--meta-container","askdata-local-pg-1","--meta-db","askdata_sprint_mac",
           *(["--table",table] if table else []),"--out",work/"P3.json")
        node("P4","browser",BASE,work)
    if group=="access" and py("fixture","access_sources",work/"fixture.json"):
        for code in ["eam","wms","lims_ddl","srm","kg"]:
            node(code,"record_access",LAB,work/"fixture.json",pages,code)
    if group=="documents":
        tag=str(int(time.time()))
        for ext in ["txt","csv","json","xml","pdf","docx"]:
            node(ext,"record_document_models",BASE,pages,tag,ext)
        if all(x["exit_code"]==0 for x in report):
            py("boundaries","check_document_boundaries",BASE,pages,work/"boundaries.json")
    if group=="modeling":
        node("ddl","record_modeling",BASE,work)
        node("inputs","check_model_inputs",BASE,work/"inputs.json")
    if group=="quality" and py("prepare","quality_acceptance","prepare",pages,work):
        py("capture","quality_acceptance","capture",pages,work)
    if group=="cross":
        os.environ["FIELD_META_DB"]=sp.check_output([sys.executable,str(HERE/"start_cross_lab.py"),"--database-name"],text=True).strip()
        if py("fixture","cross_sources","prepare",LAB,"--out",work/"fixture.json"):
            for chapter in ["federation","graph","candidates","evolution"]:
                node(chapter,"record_cross_governance",LAB,work/"fixture.json",pages,chapter)
    if group=="api" and (out/"quality/数据库核对.json").exists():
        os.environ["FIELD_QC_PROOF"]=str(out/"quality/数据库核对.json")
    if group=="api" and py("prepare","check_quality_api","prepare",pages,work):
        node("publish","record_quality_api",BASE,pages,work)
    if release()!=version:
        raise RuntimeError("回归期间版本发生变化")
    return int(any(x["exit_code"] for x in report))

if __name__=="__main__":
    raise SystemExit(main())
