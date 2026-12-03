"""Windows-only first boot and offline acceptance utilities."""
import ipaddress
import json
import os
from pathlib import Path
import subprocess as sp
import threading
import time

def docker_ready(root):
    folder=Path(os.environ["ProgramFiles"])/"Docker/Docker"
    os.environ["PATH"]=str(folder/"resources/bin")+os.pathsep+os.environ["PATH"]
    desktop=folder/"Docker Desktop.exe"
    if not desktop.exists():
        sp.run(["powershell.exe","-NoProfile","-ExecutionPolicy","Bypass","-File",str(root/"tools/OfflinePrerequisites.ps1")],check=True)
    def linux():
        try:
            r=sp.run(["docker","info","--format","{{.OSType}}"],capture_output=True,text=True,timeout=8)
            return r.returncode==0 and r.stdout.strip()=="linux"
        except (FileNotFoundError,sp.TimeoutExpired):
            return False
    if linux():return
    sp.Popen([str(desktop)],cwd=folder)
    print("正在启动本机 Docker Linux 引擎。首次运行请完成 Docker Desktop 本机安装界面。",flush=True)
    for _ in range(120):
        if linux():return
        time.sleep(3)
    raise RuntimeError("Docker Linux 引擎未就绪。检查虚拟化、WSL 2 和首次启动界面。")

def observation(root,pids):
    args=["powershell","-NoProfile","-ExecutionPolicy","Bypass","-File",str(root/"tools/offline_network.ps1")]
    if pids:args.extend(["-Processes",",".join(map(str,pids))])
    return json.loads(sp.check_output(args,encoding="utf-8",timeout=45))

def network_ok(sample):
    for conn in sample["connections"]:
        addr=ipaddress.ip_address(conn["RemoteAddress"].split("%")[0])
        if not (getattr(addr,"ipv4_mapped",None) or addr).is_loopback:return False
    return not sample["active_physical"] and not sample["default_routes"]

class NetworkLog:
    def __init__(self,root,out):
        self.root,self.path=root,out/"network.jsonl"
        self.pids=[]
        self.done=threading.Event()
        self.thread=threading.Thread(target=self.monitor,daemon=True)
        self.errors=[]

    def sample(self):
        sample=observation(self.root,self.pids.copy())
        with self.path.open("a",encoding="utf-8") as f:
            f.write(json.dumps(sample,ensure_ascii=False)+"\n")
        if not network_ok(sample):
            raise ValueError("断网条件或产品进程连接不符合，详见 network.jsonl")
    def start(self):
        self.sample()
        self.thread.start()
    def monitor(self):
        while not self.done.wait(3):
            try:self.sample()
            except Exception as exc:self.errors.append(str(exc))
    def finish(self):
        self.done.set()
        self.thread.join()
        self.sample()
        if self.errors:raise RuntimeError(self.errors[0])

def exercise_editor(root,out,extension):
    exe=root/"run/editor/VSCodium.exe"
    env={**os.environ,"FIELD_EXTENSION":str(extension),"FIELD_PROOF":str(out),"ELECTRON_RUN_AS_NODE":"1"}
    cmd=[str(exe),str(exe.parent/"resources/app/out/cli.js"),"--wait","--user-data-dir",str(root/"run/editor-user"),"--extensions-dir",str(root/"run/extensions"),
         "--extensionDevelopmentPath="+str(root/"tools/editor_probe"),"--extensionTestsPath="+str(root/"tools/editor_probe/test.cjs"),
         "--disable-updates","--disable-telemetry","--skip-welcome","--skip-release-notes","--disable-workspace-trust","--new-window"]
    with (out/"extension-host.log").open("wb") as log:
        sp.run(cmd,env=env,stdout=log,stderr=sp.STDOUT,timeout=1200,check=True)
    assert json.loads((out/"extension-host.json").read_text(encoding="utf-8"))["activated"]
