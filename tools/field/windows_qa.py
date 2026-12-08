"""Windows x64 本机复测。所有程序、镜像、样本和测试用例均从解压目录读取。"""
import argparse
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
WORK = ROOT / "run"
CORE_PORT, AI_PORT = 13111, 18111
BASE = f"http://127.0.0.1:{CORE_PORT}"


def verify_files():
    for name, expected in json.loads((ROOT / "manifest.json").read_text(encoding="utf-8")).items():
        with (ROOT / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("交付文件校验失败 " + name)


def ready(child, url, log):
    for _ in range(120):
        if child.poll() is not None:
            raise RuntimeError(f"服务提前退出，详见 {log}")
        try:
            with urlopen(url, timeout=1) as r:
                if r.status == 200:
                    return
        except OSError:
            time.sleep(1)
    raise RuntimeError(f"启动超时，详见 {log}")


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def run(mode):
    if mode=="stop":
        os.environ["PATH"]=str(Path(os.environ["ProgramFiles"])/"Docker/Docker/resources/bin")+os.pathsep+os.environ["PATH"]
        for name in ["zhizhi-field-pg-1","zhizhi-field-graph-neo-1","zhizhi-field-extra-wms-1","zhizhi-field-extra-lims-1","zhizhi-field-extra-srm-1"]:
            result=subprocess.run(["docker","ps","-q","--filter","name=^/"+name+"$"],capture_output=True,text=True,check=True)
            if result.stdout.strip():subprocess.run(["docker","stop",name],check=True)
        return
    started=time.monotonic()
    verify_files()
    if mode == "verify":
        print("交付文件 SHA-256 全部匹配。")
        return
    from prepare import DOCKER, query
    WORK.mkdir(exist_ok=True)
    offline=(ROOT/"offline/assistant.vsix").is_file()
    if mode=="offline" and not offline:
        raise ValueError("当前介质缺少离线组件")
    out = WORK / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out.mkdir()
    network=None
    qwen = mode == "models"
    five_only = mode == "memory"
    if qwen or five_only:
        import qwen_host as host
        if not offline:
            raise ValueError("请先解压原 Windows 离线冻结版。")
        snapshots = [host.snapshot("启动前")]
        host.write(out / "five-memory.json", {"status": "starting", "snapshots": snapshots})
        print("本次启动证据目录", out, flush=True)
    if qwen:
        import qwen_models as models
        from qwen_field import release_models, serve
        host.RECEIPT.unlink(missing_ok=True)
        media = host.media()
        network = host.NetworkProof(out)
        host.write(out / "qwen-startup.json", {"status": "starting", "snapshots": snapshots, "media": media})
        network.start()
    if offline:
        from windows_offline import NetworkLog, docker_ready
        if mode=="offline":
            network=NetworkLog(ROOT,out)
            network.start()
        docker_ready(ROOT)
        if mode=="offline":
            import platform
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r"SOFTWARE\Microsoft\Cryptography") as key:
                guid=winreg.QueryValueEx(key,"MachineGuid")[0]
            containers=subprocess.check_output(["docker","ps","--format","{{.Names}}"],text=True).splitlines()
            warm=sorted(set(containers)&{"zhizhi-field-pg-1","zhizhi-field-graph-neo-1"})
            proof={"windows":platform.platform(),"machine_fingerprint":hashlib.sha256(guid.encode()).hexdigest()[:16],
                "baseline_containers_already_running":warm,"extension_preexisted":bool(list((WORK/"extensions").glob("zhizhi.offline-parser-*"))),
                "prior_local_state":(WORK/"local.json").exists()}
            (out/"cold-start.json").write_text(json.dumps(proof,indent=2),encoding="utf-8")
            (out/"offline-result.json").write_text(json.dumps({"passed":False,"state":"started"}),encoding="utf-8")
            if warm:raise RuntimeError("数据库已运行，请关闭启动窗口并运行 Stop.cmd，再进行冷启动复测。")
    state = WORK / "local.json"
    if not state.exists():
        config = {key: secrets.token_hex(16) for key in ["PERF_PG_PASSWORD", "FIELD_NEO_PASSWORD",
                  "AI_PLANE_TOKEN", "PLAN_SIGNING_KEY"]}
        config["COOKIE_SECRET"] = secrets.token_hex(8)
        import base64
        config["ASKDATA_MASTER_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode()
        with state.open("x", encoding="utf-8") as file:
            json.dump(config, file)
    os.environ.update(json.loads(state.read_text(encoding="utf-8")))
    os.environ.update(FIELD_APP_PASSWORD="demo123", FIELD_LOAD_PASSWORD="demo123", FIELD_USER="admin",
                      PERF_PG_PORT="56432", FIELD_PG_IMAGE="zhizhi-field-pg:16.15-amd64",
                      FIELD_NEO_IMAGE="zhizhi-field-neo:5-amd64", ASKDATA_OFFLINE="1", ASKDATA_EMBED="off",
                      ASKDATA_BENCH_TIMINGS="1", ASKDATA_DUCKDB_EXTENSION_DIR=str(ROOT / "duckdb-extensions"),
                      PLAYWRIGHT_DIR=str(ROOT / "browser"), FIELD_BROWSER_CHANNEL="msedge")
    if offline:
        os.environ.update(ASKDATA_LLM_PROVIDER="openai",ASKDATA_LLM_MODEL="qwen2.5-coder-3b-field",
            ASKDATA_LLM_BASE_URL="http://127.0.0.1:19111/v1",ASKDATA_LLM_API_KEY=os.environ["AI_PLANE_TOKEN"],
            ASKDATA_LLM_TIMEOUT="240",NO_PROXY="localhost,127.0.0.1",HF_HUB_OFFLINE="1")
        for name in ("HTTP_PROXY","HTTPS_PROXY","ALL_PROXY"):
            os.environ.pop(name,None)
    if qwen:
        os.environ.update(ASKDATA_LLM_MODEL=models.TEXT, ASKDATA_LLM_TIMEOUT=str(models.DRAFT_SECONDS - 50),
                          LLAMA_CACHE=str(WORK / "qwen-cache"))
    if five_only:
        for setting in ("ASKDATA_LLM_PROVIDER", "ASKDATA_LLM_MODEL", "ASKDATA_LLM_API_KEY"):
            os.environ.pop(setting, None)
    for port in [CORE_PORT, AI_PORT]+([19111] if offline else []):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                raise RuntimeError(f"端口 {port} 正在使用，请先关闭上一轮评测")
    for tar, image in [("pg-amd64.tar", os.environ["FIELD_PG_IMAGE"]), ("neo-amd64.tar", os.environ["FIELD_NEO_IMAGE"])]:
        from field_images import ensure_image
        ensure_image(ROOT/tar,image)
    data = WORK / "data"
    py = [sys.executable, "-X", "utf8"]
    def script(name, *args):
        subprocess.run(py + [str(TOOLS / name), *map(str, args)], check=True, cwd=ROOT)
    script("prepare.py", "--archive", ROOT / "volume.zip", "--out", data)
    if query("select count(*) from pg_database where datname='field_meta'") == "0":
        subprocess.run(DOCKER + ["exec", "-T", "pg", "createdb", "-U", "postgres", "field_meta"], check=True)
    probe = DOCKER + ["exec", "-T", "pg", "psql", "-XAt", "-U", "postgres", "-d", "field_meta", "-c"]
    if subprocess.check_output(probe + ["select to_regclass('askdata.app_user') is null"], text=True).strip() == "t":
        with (ROOT / "field_meta.dump").open("rb") as db:
            subprocess.run(DOCKER + ["exec", "-T", "pg", "pg_restore", "-U", "postgres", "-d", "field_meta",
                           "--single-transaction", "--no-owner", "--no-privileges"], stdin=db, check=True)
    password = os.environ["PERF_PG_PASSWORD"]
    os.environ.update(JDBC_URL=f"jdbc:postgresql://127.0.0.1:56432/field_meta?user=postgres&password={password}&currentSchema=askdata,public",
                      ASKDATA_META_DSN=f"host=127.0.0.1 port=56432 dbname=field_meta user=postgres password={password}",
                      ASKDATA_CORE_URL=BASE, HTTP_HOST="127.0.0.1", PORT=str(CORE_PORT), NREPL_PORT="0",
                      AI_PLANE_URL=f"http://127.0.0.1:{AI_PORT}")
    with ExitStack() as stack:
        def launch(name, cmd, url):
            log = out / (name + ".log")
            stream = stack.enter_context(log.open("wb"))
            proc = subprocess.Popen(cmd, stdout=stream, stderr=subprocess.STDOUT, cwd=ROOT)
            stack.callback(stop, proc)
            if network:network.pids.append(proc.pid)
            ready(proc, url, log)
        if offline and not five_only:
            from offline_assistant import install
            extension=install(ROOT,out)
        if offline and not (qwen or five_only):
            launch("model",[str(ROOT/"offline/llama/llama-server.exe"),"--offline","--host","127.0.0.1","--port","19111",
                   "-m",str(ROOT/"offline/model.gguf"),"--alias",os.environ["ASKDATA_LLM_MODEL"],
                   "--api-key",os.environ["ASKDATA_LLM_API_KEY"],"-c","8192","-np","1"],"http://127.0.0.1:19111/health")
        launch("ai", py + ["-m", "uvicorn", "askdata.app:app", "--host", "127.0.0.1", "--port", str(AI_PORT)],
               os.environ["AI_PLANE_URL"] + "/internal/v1/health")
        java = ROOT / "jre/bin/java.exe"
        core_cmd = models.core_command(ROOT, java) if qwen else [str(java), "-Xmx1g", "-jar", str(ROOT / "askdata-standalone.jar")]
        launch("core", core_cmd, BASE + "/api/health")
        from graph import prepare as prepare_graph
        prepare_graph(BASE)
        from bench import client, source
        source(client(BASE), "127.0.0.1")
        if qwen or five_only:
            script("extra_sources.py")
            snapshots.append(host.snapshot("五库实查及业务服务就绪，加载模型前", require_five=True))
            truth = WORK / "extra-truth.json"
            import shutil
            shutil.copyfile(truth, out / "five-databases.json")
            host.write(out / "five-memory.json", {"status": "ready", "model_loaded": False,
                       "snapshots": snapshots, "database_results": "five-databases.json"})
            if five_only:
                print("五库及业务服务的内存已实测，见", out / "five-memory.json", flush=True)
                return
        if qwen:
            command = models.router_command(ROOT, ROOT / "offline/llama/llama-server.exe",
                                            19111, os.environ["AI_PLANE_TOKEN"])
            launch("qwen-router", command, models.LOCAL + "/health")
            router = models.Router(os.environ["AI_PLANE_TOKEN"])
            stack.callback(release_models, router)
            registry = router.states()
            if set(registry) != {models.TEXT, models.VISION} or any(s["state"] != "unloaded" for s in registry.values()):
                raise RuntimeError("两套本地模型没有处于按需加载状态。")
            receipt = {"platform": sys.platform, "status": "ready", "app": BASE, "router": models.LOCAL, "models": registry,
                       "pids": network.pids, "startup_folder": out.name, "time": host.utc(),
                       "snapshots": snapshots, "media": media, "five_database_truth_sha256": host.sha256(truth),
                       "startup_network": network.finish()}
            host.write(out / "qwen-startup.json", receipt)
            host.write(host.RECEIPT, receipt)
            stack.callback(host.RECEIPT.unlink, missing_ok=True)
            serve(receipt)
            return
        (out/"startup.json").write_text(json.dumps({"platform":sys.platform,"app":BASE,"model":os.getenv("ASKDATA_LLM_MODEL"),
            "seconds_including_verification_and_database_preparation":round(time.monotonic()-started,2)},indent=2),encoding="utf-8")
        if mode == "serve":
            import webbrowser
            webbrowser.open(BASE)
            print(BASE + "   admin / demo123   Ctrl+C 结束", flush=True)
            while True:
                time.sleep(1)
        print("结果目录", out, flush=True)
        failures = []
        def attempt(name, action):
            try:
                action()
            except Exception as exc:
                failures.append(f"{name}: {exc}")
        if offline:
            from windows_offline import exercise_editor
            from offline_check import check
            attempt("安装、激活与生成",lambda:exercise_editor(ROOT,out,extension))
            attempt("代码写库与自然语言建模",lambda:check(BASE,out))
        if mode=="offline":
            network.finish()
            cold={"passed":not failures,"errors":failures,"network":"network.jsonl",
                  "scope":"从启动前至模型用例结束的网卡、默认路由与产品进程 TCP 采样"}
            (out/"offline-result.json").write_text(json.dumps(cold,ensure_ascii=False,indent=2),encoding="utf-8")
            if failures:raise RuntimeError("\n".join(failures))
            print("断网启动与本机推理复测通过",out)
            return
        for test, label in [("profile", "P1"), ("import", "P2-1"), ("import", "P2-2"), ("import", "P2-3")]:
            attempt(label, lambda: script("bench.py", test, "--base", BASE, "--data", data, "--out", out / (label + ".json")))
        attempt("治理流程", lambda: script("flow.py", "--base", BASE, "--out", out / "flow.json"))
        os.environ.update(CORE_BASE=BASE, EVIDENCE_DIR=str(out / "canvas"), FIELD_FLOW_RESULT=str(out / "flow.json"),
                          FIELD_EXPECTED=str(TOOLS / "fixtures/expected.json"))
        attempt("拖拽画布", lambda: subprocess.run([str(ROOT / "browser/node.exe"), str(TOOLS / "canvas.cjs")], check=True))
        attempt("P3", lambda: script("concurrency.py", "--base", BASE, "--meta-container", "zhizhi-field-pg-1",
                                     "--meta-db", "field_meta", "--out", out / "P3.json"))
        attempt("P4", lambda: subprocess.run([str(ROOT / "browser/node.exe"), str(TOOLS / "browser.cjs"),
                                               BASE, str(out)], check=True))
        if failures:
            raise RuntimeError("\n".join(failures))
        print("复测完成", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["test", "serve", "verify", "offline","stop","models","memory"], default="test", nargs="?")
    mode=parser.parse_args().mode
    if mode=="verify":
        run(mode)
    else:
        import msvcrt
        WORK.mkdir(exist_ok=True)
        with (WORK/"service.lock").open("a+b") as lock:
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise SystemExit("另一窗口正在启动或测试该目录。")
            run(mode)
