"""Create a new offline release from a prepared runtime kit, pinned media and the frozen product."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import zipfile
from offline_assistant import make_vsix
from pack_kit import TOOLS, REPO, digest, pack

WEIGHT="4a188102020e9c9530b687fd6400f775c45e90a0d7baafe65bd0a36963fbb7ba"
def command(kit,name,lines):
    (kit/(name+".cmd")).write_bytes(('@echo off\r\ncd /d "%~dp0"\r\n'+lines+
           '\r\nset "FIELD_RC=%ERRORLEVEL%"\r\npause\r\nexit /b %FIELD_RC%\r\n').encode("ascii"))

def stage(args):
    kit,media=args.kit,args.media
    if kit.resolve()==args.base.resolve() or (kit/"run").exists() or (args.base/"run").exists():
        raise ValueError("请使用独立、未经启动的交付目录")
    shutil.copytree(args.base,kit,dirs_exist_ok=True)
    offline=kit/"offline"
    offline.mkdir(exist_ok=True)
    frozen=json.loads(args.release.read_text(encoding="utf-8"))
    if digest(REPO/"apps/core/target/askdata-standalone.jar")!=frozen["jar_sha256"]:
        raise ValueError("生产 JAR 偏离冻结版")
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        shutil.copytree(REPO/"services/ai/askdata",folder/"askdata",ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
        shutil.copy2(REPO/"services/ai/pyproject.toml",folder)
        sp.run(["uv","build","--offline","--wheel","--out-dir",str(folder/"dist"),str(folder)],check=True,
               stdout=sp.DEVNULL,stderr=sp.PIPE)
        wheel=next((folder/"dist").glob("*.whl"))
        dest=kit/"python/Lib/site-packages"
        for p in [dest/"askdata",*dest.glob("askdata_ai-*.dist-info")]:
            if p.exists():shutil.rmtree(p)
        with zipfile.ZipFile(wheel) as z:z.extractall(dest)
        for p in (kit/"wheels").glob("askdata_ai-*.whl"):p.unlink()
        shutil.copy2(wheel,kit/"wheels")
        for name,expected in frozen["ai_files"].items():
            if digest(dest/name)!=expected:raise ValueError("AI 构建不同 "+name)
    sources=json.loads((TOOLS/"offline_media.json").read_text())
    names={"VSCodium":"editor.zip","wsl.":"wsl-x64.msi","Docker ":"Docker Desktop Installer.exe"}
    for name,meta in sources.items():
        src=media/name
        if src.stat().st_size!=meta["bytes"] or digest(src)!=meta["sha256"]:raise ValueError("上游介质不符 "+name)
        if name.startswith("llama-"):
            with zipfile.ZipFile(src) as z:z.extractall(offline/"llama")
        else:shutil.copy2(src,offline/next(v for k,v in names.items() if name.startswith(k)))
    for dll in ("msvcp140.dll","vcruntime140.dll","vcruntime140_1.dll"):
        shutil.copy2(kit/"jre/bin"/dll,offline/"llama"/dll)
    model=args.ollama/"manifests/registry.ollama.ai/library/qwen2.5-coder/3b"
    layers=json.loads(model.read_text())["layers"]
    for suffix,name in [("model","model.gguf"),("license","MODEL-LICENSE.txt")]:
        layer=next(x for x in layers if x["mediaType"].endswith("."+suffix))
        h=layer["digest"].split(":")[1]
        src=args.ollama/"blobs"/("sha256-"+h)
        if digest(src)!=h or (suffix=="model" and h!=WEIGHT):raise ValueError("模型校验失败")
        shutil.copy2(src,offline/name)
        sources[name]={"sha256":h,"bytes":src.stat().st_size,"url":"https://ollama.com/library/qwen2.5-coder:3b"}
    shutil.copy2(model,offline/"model-manifest.json")
    shutil.copy2(args.llama_license,offline/"llama/LICENSE")
    (offline/"sources.json").write_text(json.dumps(sources,indent=2),encoding="utf-8")
    shutil.copy2(args.release,offline/"release.json")
    make_vsix(TOOLS/"assistant",offline/"assistant.vsix")
    for file in ["offline_assistant.py","offline_check.py","windows_offline.py","OfflinePrerequisites.ps1",
                 "offline_network.ps1","assistant_probe.cjs"]:
        shutil.copy2(TOOLS/file,kit/"tools"/file)
    shutil.copytree(TOOLS/"editor_probe",kit/"tools/editor_probe",dirs_exist_ok=True)
    command(kit,"OfflineTest",'"%~dp0python\\python.exe" -X utf8 tools\\windows_qa.py offline')
    command(kit,"Prepare",'"%~dp0python\\python.exe" -X utf8 tools\\windows_qa.py verify || exit /b 1\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\\OfflinePrerequisites.ps1"')
    command(kit,"Assistant",'if not exist "run\\editor\\VSCodium.exe" (echo Run Start.cmd first. & exit /b 1)\r\nstart "" "run\\editor\\VSCodium.exe" --user-data-dir "%~dp0run\\editor-user" --extensions-dir "%~dp0run\\extensions" "%~dp0tools\\fixtures"')
    command(kit,"Stop",'"%~dp0python\\python.exe" -X utf8 tools\\windows_qa.py stop')
    from pack_sources import stage as stage_sources
    stage_sources(kit,args.data_images,args.sources_archive,args.mysql_driver)
    command(kit,"Sources",'"%~dp0python\\python.exe" -X utf8 tools\\extra_sources.py')
    pack(kit,args.playwright_dir,args.archive)
    checksum=digest(args.archive)
    Path(str(args.archive)+".sha256").write_text(checksum+"  "+args.archive.name+"\n",encoding="utf-8")
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ["base","kit","media","release","ollama","llama-license","playwright-dir","archive","data-images","sources-archive","mysql-driver"]:
        parser.add_argument("--"+name,type=Path,required=True)
    stage(parser.parse_args())
