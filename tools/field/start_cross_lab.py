"""Start a persistent Mac release lab on dedicated ports, isolating semantic drafts from the main site."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import subprocess as sp
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "tools/local/.run/sprint-mac/cross-lab.json"
CONTAINER = "askdata-local-pg-1"


def run(*args, **opts):
    return sp.run(list(args), check=True, **opts)


def prepare():
    name = "askdata_cross_" + secrets.token_hex(4)
    run("docker","exec",CONTAINER,"createdb","-U","postgres","-O","askdata",name)
    try:
        data = run("docker","exec",CONTAINER,"pg_dump","-U","postgres","-Fc",
                   "--exclude-table-data=askdata.sm_object","--exclude-table-data=askdata.sm_object_history",
                   "--exclude-table-data=askdata.sm_term","askdata_sprint_mac", stdout=sp.PIPE).stdout
        run("docker","exec","-i",CONTAINER,"pg_restore","--exit-on-error","-U","postgres","-d",name,input=data)
    except Exception:
        run("docker","exec",CONTAINER,"dropdb","-U","postgres",name)
        raise
    STATE.parent.mkdir(parents=True,exist_ok=True)
    STATE.write_text(json.dumps({"database":name})+"\n")
    return name


def listener(port):
    r=sp.run(["lsof","-nP","-t",f"-iTCP:{port}","-sTCP:LISTEN"],capture_output=True,text=True)
    return int(r.stdout.strip()) if r.stdout.strip() else None


def ensure_service(port, cmd, cwd, route, env, previous_pid):
    pid=listener(port)
    if pid:
        if pid!=previous_pid:raise RuntimeError(f"端口 {port} 已被其他服务使用")
    else:
        with (STATE.parent / f"cross-{port}.log").open("ab") as log:
            proc=sp.Popen(cmd,cwd=cwd,env=env,stdout=log,stderr=log,stdin=sp.DEVNULL,start_new_session=True)
        pid=proc.pid
    for _ in range(120):
        try:
            with urlopen(f"http://127.0.0.1:{port}"+route,timeout=2):return pid
        except OSError:time.sleep(.5)
    raise RuntimeError(f"服务 {port} 未就绪，请检查本地日志")


def main():
    ap=argparse.ArgumentParser()
    modes=ap.add_mutually_exclusive_group()
    modes.add_argument("--database-name",action="store_true",help="仅打印已准备的评测库名称")
    modes.add_argument("--new-workspace",action="store_true",help="保留上一次评测库，用新工作区重新演示首次写回")
    args=ap.parse_args()
    state=json.loads(STATE.read_text()) if STATE.exists() else {}
    if args.database_name:
        print(state["database"])
        return
    if args.new_workspace and state:
        active={p:listener(p) for p in (3112,8112)}
        for p,pid in active.items():
            if pid and pid!=state.get(f"pid_{p}"):
                raise RuntimeError(f"端口 {p} 正被其他服务占用")
        for p,pid in active.items():
            if pid:
                os.kill(pid,signal.SIGTERM)
                for _ in range(100):
                    if not listener(p):break
                    time.sleep(.2)
                else:raise RuntimeError(f"评测服务 {p} 尚未退出")
        name=prepare()
        state={"database":name}
    if not state and any(listener(p) for p in (3112,8112)):raise RuntimeError("评测端口已占用")
    name=state.get("database") or prepare()
    assert re.fullmatch(r"askdata_cross_[0-9a-f]{8}",name)
    state["database"]=name
    env=dict(os.environ)
    for line in (ROOT/"tools/field/start_mac.command").read_text().splitlines():
        if line.startswith("export "):
            for item in shlex.split(line[7:]):
                key,val=item.split("=",1)
                env[key]=val.replace("askdata_sprint_mac",name).replace("127.0.0.1:3111","127.0.0.1:3112").replace("127.0.0.1:8111","127.0.0.1:8112")
    env.update(PORT="3112",NREPL_PORT="0")
    for port,cmd,cwd,route in [
        (8112,[".venv/bin/python","-m","uvicorn","askdata.app:app","--host","127.0.0.1","--port","8112"],ROOT/"services/ai","/internal/v1/health"),
        (3112,["java","-Xmx640m","-jar","apps/core/target/askdata-standalone.jar"],ROOT,"/api/health")]:
        key=f"pid_{port}"
        state[key]=ensure_service(port,cmd,cwd,route,env,state.get(key))
        STATE.write_text(json.dumps(state)+"\n")
    print("Mac 跨源与本体评测站点 http://127.0.0.1:3112")


if __name__=="__main__":main()
