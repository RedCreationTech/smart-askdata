"""Package and install the self-contained VSIX using an isolated editor profile."""
import json
import os
from pathlib import Path
import subprocess
import zipfile

ID = "zhizhi.offline-parser"
VERSION = "1.0.0"

def make_vsix(source, target):
    manifest = f'''<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
 <Metadata><Identity Language="zh-CN" Id="offline-parser" Version="{VERSION}" Publisher="zhizhi"/>
 <DisplayName>智治离线解析助手</DisplayName><Description xml:space="preserve">本地生成解析代码并在产品沙箱试跑</Description>
 <Categories>Other</Categories><Properties><Property Id="Microsoft.VisualStudio.Code.Engine" Value="^1.85.0"/></Properties></Metadata>
 <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation><Dependencies/>
 <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets>
</PackageManifest>'''
    types = '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="vsixmanifest" ContentType="text/xml"/><Default Extension="json" ContentType="application/json"/><Default Extension="cjs" ContentType="application/javascript"/></Types>'''
    with zipfile.ZipFile(target,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("extension.vsixmanifest",manifest)
        z.writestr("[Content_Types].xml",types)
        for name in ["package.json","extension.cjs","client.cjs"]:
            z.write(source/name,"extension/"+name)

def install(root, out):
    import shutil
    run = root/"run"
    editor = run/"editor"
    if not (editor/"VSCodium.exe").exists():
        import tempfile
        with tempfile.TemporaryDirectory(dir=run) as temp:
            with zipfile.ZipFile(root/"offline/editor.zip") as z:
                z.extractall(temp)
            exe=next(Path(temp).rglob("VSCodium.exe"))
            shutil.copytree(exe.parent,editor,dirs_exist_ok=True)
    profile=run/"editor-user"
    settings=profile/"User/settings.json"
    settings.parent.mkdir(parents=True,exist_ok=True)
    if not settings.exists():
        settings.write_text(json.dumps({"update.mode":"none","extensions.autoUpdate":False,
            "extensions.autoCheckUpdates":False,"telemetry.telemetryLevel":"off","workbench.enableExperiments":False}),encoding="utf-8")
    args=[str(editor/"VSCodium.exe"), str(editor/"resources/app/out/cli.js"),"--user-data-dir",str(profile),
          "--extensions-dir",str(run/"extensions")]
    env={**os.environ,"ELECTRON_RUN_AS_NODE":"1","VSCODE_DISABLE_TELEMETRY":"1"}
    with (out/"extension-install.log").open("ab") as log:
        subprocess.run(args+["--install-extension",str(root/"offline/assistant.vsix"),"--force"],
                       env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        listed=subprocess.check_output(args+["--list-extensions","--show-versions"],env=env,timeout=60)
        log.write(listed)
        if f"{ID}@{VERSION}" not in listed.decode(errors="replace").lower().splitlines():
            raise RuntimeError("离线助手安装后未登记")
    extension=next(p.parent for p in (run/"extensions").glob("*/package.json")
                   if json.loads(p.read_text(encoding="utf-8")).get("name")=="offline-parser")
    with zipfile.ZipFile(root/"offline/assistant.vsix") as z:
        for name in ["package.json","client.cjs","extension.cjs"]:
            if (extension/name).read_bytes()!=z.read("extension/"+name):
                raise ValueError("插件安装内容不匹配 "+name)
    return extension

if __name__=="__main__":
    import sys
    make_vsix(Path(__file__).with_name("assistant"),Path(sys.argv[1]))
