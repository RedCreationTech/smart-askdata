"""从 Git 克隆部署和验证 Windows x64 的智治引擎、五库和本地 Qwen。"""
import argparse
import base64
import json
import os
import platform
import secrets
import shutil
import socket
import subprocess as sp
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import datetime
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIELD = REPO / "tools/field"
STATE = REPO / "var/windows"
PYTHON = STATE / "venv/Scripts/python.exe"
COMPOSE = ["docker", "compose", "-p", "zhizhi-source", "-f", str(HERE / "compose.yml")]
META = "zhizhi_source_meta"
sys.path[:0] = [str(FIELD / "qwen_addon"), str(FIELD)]
import qwen_host as host
import qwen_models as models
from bench import client
from extra_sources import specs
from windows_qa import ready


@contextmanager
def lock(name):
    import msvcrt
    with (STATE / name).open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RuntimeError("另一个操作仍在运行，请先结束对应的服务或验证窗口。") from None
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def configure(action):
    path = STATE / "private.json"
    if not path.exists():
        if action != "install":
            raise RuntimeError("没有本机安装配置，请先运行 install。")
        existing = sp.check_output(["docker", "volume", "ls", "-q", "--filter",
                                    "label=com.docker.compose.project=zhizhi-source"], text=True)
        if existing.strip():
            raise RuntimeError("发现已有源码版数据卷，请恢复配套的 var/windows/private.json，再重新运行。")
        keys = ["PERF_PG_PASSWORD", "FIELD_EXTRA_PASSWORD", "FIELD_NEO_PASSWORD", "AI_PLANE_TOKEN", "PLAN_SIGNING_KEY"]
        config = {key: "Q5x" + secrets.token_hex(12) for key in keys}
        config["ASKDATA_MASTER_KEY"] = base64.b64encode(secrets.token_bytes(32)).decode()
        config["COOKIE_SECRET"] = secrets.token_hex(8)
        host.write(path, config)
    os.environ.update(host.read(path))
    password = os.environ["PERF_PG_PASSWORD"]
    os.environ.update(PERF_PG_PORT="56432", FIELD_APP_PASSWORD="demo123", FIELD_USER="admin",
                      HTTP_HOST="127.0.0.1", PORT="13111", NREPL_PORT="0", AI_PLANE_URL="http://127.0.0.1:18111",
                      ASKDATA_CORE_URL=models.BASE, ASKDATA_LLM_PROVIDER="openai", ASKDATA_LLM_MODEL=models.TEXT,
                      ASKDATA_LLM_BASE_URL=models.LOCAL + "/v1", ASKDATA_LLM_API_KEY=os.environ["AI_PLANE_TOKEN"],
                      ASKDATA_LLM_TIMEOUT=str(models.DRAFT_SECONDS - 50), PYTHONUTF8="1",
                      JDBC_URL=f"jdbc:postgresql://127.0.0.1:56432/{META}?user=postgres&password={password}&currentSchema=askdata,public",
                      ASKDATA_META_DSN=f"host=127.0.0.1 port=56432 dbname={META} user=postgres password={password}")
    if action != "install":
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "ASKDATA_DATASOURCES"):
            os.environ.pop(name, None)
        os.environ.update(NO_PROXY="127.0.0.1,localhost", ASKDATA_OFFLINE="1", HF_HUB_OFFLINE="1",
                          ASKDATA_EMBED="off", ASKDATA_DUCKDB_EXTENSION_DIR=str(STATE / "duckdb-extensions"))


def pg(sql, db="postgres"):
    return sp.check_output([*COMPOSE, "exec", "-T", "pg", "psql", "-XAt", "-v", "ON_ERROR_STOP=1",
                            "-U", "postgres", "-d", db, "-c", sql], encoding="utf-8").strip()


def sources():
    return {**specs(), "kg": {"name": "质量追溯图 (Neo4j)", "type": "neo4j",
                             "conn": {"host": "127.0.0.1", "port": 57689, "database": "neo4j", "user": "neo4j"}}}


def initialize(java, out):
    if pg(f"SELECT count(*) FROM pg_database WHERE datname='{META}'") == "0":
        pg(f"CREATE DATABASE {META}")
    if pg("SELECT to_regclass('public.windows_source_initialized') IS NOT NULL", META) == "t":
        return
    pg("""BEGIN; CREATE SCHEMA IF NOT EXISTS field_bench;
        CREATE TABLE IF NOT EXISTS field_bench.inspection_sample (batch_id varchar(20) PRIMARY KEY, qty integer NOT NULL);
        INSERT INTO field_bench.inspection_sample VALUES ('BX-0007',12),('BX-0021',20),('BX-0083',8)
        ON CONFLICT (batch_id) DO NOTHING; COMMIT""")
    cfgs = sources()
    credentials = {"eam": "PERF_PG_PASSWORD", "kg": "FIELD_NEO_PASSWORD"}
    model = {
        "release": {"version_label": "windows-field-v1", "protocol": "1.0"},
        "datasources": [{"code": code, "name": cfg["name"], "type": cfg["type"], "conn": cfg["conn"],
                         "password_env": credentials.get(code, "FIELD_EXTRA_PASSWORD")} for code, cfg in cfgs.items()],
        "datasets": [{"ref": "ds.inspection", "label": "检验批次", "datasource": "eam", "primary_key": ["batch_id"],
                      "source": {"kind": "table", "schema": "field_bench", "table": "inspection_sample"}}],
        "relationships": [], "dimensions": [], "terms": [],
        "metrics": [{"ref": "metric.inspection_qty", "label": "检验数量", "type": "simple",
                     "measure": {"dataset": "ds.inspection", "agg": "sum", "expr": "qty"},
                     "definition_text": "三个示例批次的数量合计"}],
        "security": {"users": host.read(REPO / "demo/semantic_model.json")["security"]["users"],
                     "datasource_grants": {"admin": list(cfgs), "modeler": list(cfgs), "analyst": ["eam"]},
                     "metric_grants": [{"role": "analyst", "selector": "metric.inspection_qty", "effect": "allow"}],
                     "row_policies": []}}
    host.write(STATE / "seed.json", model)
    seed = "(do ((requiring-resolve 'hongchuang.askdata.seed/run) {:file \"seed.json\" :profile :prod}) (shutdown-agents) (System/exit 0))"
    with (out / "seed.log").open("wb") as log:
        sp.run([java, "-Xmx1g", "-Dfile.encoding=UTF-8", "-cp", "askdata-standalone.jar", "clojure.main", "-e", seed],
               cwd=STATE, stdout=log, stderr=sp.STDOUT, check=True, timeout=480)
    pg("CREATE TABLE public.windows_source_initialized (created_at timestamptz DEFAULT now()); "
       "INSERT INTO public.windows_source_initialized DEFAULT VALUES", META)


def check_sources(call, out):
    have = {ds["code"]: ds for ds in call("GET", "/datasources")["items"]}
    results = {}
    for code, spec in sources().items():
        ds = have.get(code, {})
        if ds.get("type") != spec["type"] or any(ds.get("conn", {}).get(k) != v for k, v in spec["conn"].items()):
            raise ValueError("登记的数据源与本次部署不一致 " + code)
        deadline = time.monotonic() + 240
        while True:
            result = call("POST", f"/datasources/{ds['id']}/test")
            results[code] = {k: result.get(k) for k in ("ok", "version", "latency_ms")}
            host.write(out / "five-databases.json", results)
            if result.get("ok") is True:
                print(f"{code}: {spec['type']} {result.get('version') or '连接查询通过'}", flush=True)
                break
            if time.monotonic() > deadline:
                raise RuntimeError(spec["name"] + " 连接未通过，请查看 docker compose 日志。")
            time.sleep(3)
    return results


def startup(out):
    for port in (13111, 18111, 19111):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    java = shutil.which("java")
    if java is None:
        raise RuntimeError("当前 PATH 找不到 Java 21，请重新打开 PowerShell。")
    sp.run([*COMPOSE, "up", "-d", "--pull", "never", "--wait", "--wait-timeout", "360"], check=True)
    initialize(java, out)
    def terminate(proc):
        if proc.poll() is None:
            sp.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
            proc.wait(timeout=30)
    with ExitStack() as stack:
        def launch(name, cmd, url):
            path = out / (name + ".log")
            log = stack.enter_context(path.open("wb"))
            proc = sp.Popen(cmd, cwd=STATE, stdout=log, stderr=sp.STDOUT, creationflags=sp.CREATE_NEW_PROCESS_GROUP)
            stack.callback(terminate, proc)
            ready(proc, url, path)
            return proc
        router = models.Router(os.environ["AI_PLANE_TOKEN"])
        llama = STATE / "offline/llama/llama-server.exe"
        children = [launch("model", models.router_command(STATE, llama, 19111, router.key), models.LOCAL + "/health"),
                    launch("ai", [PYTHON, "-m", "uvicorn", "askdata.app:app", "--host", "127.0.0.1",
                                  "--port", "18111"], os.environ["AI_PLANE_URL"] + "/internal/v1/health"),
                    launch("core", [java, "-Xmx1g", "-Dfile.encoding=UTF-8",
                                    f"-Daskdata.ddl-draft-timeout-ms={models.DRAFT_SECONDS * 1000}",
                                    "-jar", "askdata-standalone.jar"], models.BASE + "/api/health")]
        check_sources(client(models.BASE), out)
        check_services(router)
        print(f"五库已连通，本地模型已登记。可用内存 {host.memory()['available_GiB']} GiB。", flush=True)
        print(f"{models.BASE}   admin / demo123   保持此窗口，另开 PowerShell 运行 verify。Ctrl+C 关闭应用。", flush=True)
        while all(p.poll() is None for p in children):
            time.sleep(2)
        raise RuntimeError("有应用服务提前退出，日志目录 " + str(out))


def check_services(router):
    with build_opener(ProxyHandler({})).open(os.environ["AI_PLANE_URL"] + "/internal/v1/health", timeout=10) as response:
        ai = json.load(response)
    if ai.get("llm") != models.TEXT or set(router.states()) != {models.TEXT, models.VISION}:
        raise RuntimeError("AI 服务或本地模型清单与安装配置不符")


def verify(out, vision=False):
    receipt = {"passed": False, "install": host.read(STATE / "installed.json"), "time": host.utc(),
               "platform": platform.platform(), "architecture": platform.machine()}
    try:
        router = models.Router(os.environ["AI_PLANE_TOKEN"])
        check_services(router)
        call = client(models.BASE, timeout=models.DRAFT_SECONDS + 30)
        receipt["databases"] = check_sources(call, out)
        receipt["memory_before_model"] = host.memory()
        print(f"五库运行后，可用物理内存 {receipt['memory_before_model']['available_GiB']} GiB。", flush=True)
        receipt["models_before"] = router.states()
        if vision:
            image = out / "inspection.png"
            expected = models.sample_image(image)
            router.load(models.VISION)
            try:
                image_result = models.read_image(router, image, expected)
                host.write(out / "vision.json", image_result)
                models.render_vision(out, image_result)
                if not image_result["passed"]:
                    raise RuntimeError("视觉模型输出与本次生成的图片不符，详见 vision.json")
            finally:
                router.unload()
        print("开始通过产品执行 Qwen3.6 自然语言建表。", flush=True)
        proof = models.verify_text(out, call, "eam", pg)
        if not proof["passed"]:
            raise RuntimeError("模型回执或独立 SQL 回读未通过，详见 text.json")
        receipt["passed"] = True
    except Exception as exc:
        receipt["error"] = str(exc)
        raise
    finally:
        host.write(out / "result.json", receipt)
    print("五库连接、Qwen3.6 自然语言建表和独立 SQL 回读均已通过。")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["install", "start", "verify", "stop"])
    ap.add_argument("--vision", action="store_true", help="在验证 Qwen3.6 建表前，先用 Qwen3-VL 读图并对照原图")
    args = ap.parse_args()
    action = args.action
    if args.vision and action != "verify":
        ap.error("--vision 用于 verify")
    if (sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}
            or sys.maxsize <= 2**32 or sys.version_info[:2] != (3, 12)):
        ap.exit(2, "请使用 Windows x64 的 py -3.12 运行此入口。\n")
    if action in {"start", "verify"} and Path(sys.executable).resolve() != PYTHON.resolve():
        if not PYTHON.exists():
            ap.exit(2, "找不到项目的 Python 环境，请先运行 install。\n")
        # Both foreground processes receive Ctrl+C. The owner of the service processes
        # must finish its ExitStack before this launcher returns to PowerShell.
        with sp.Popen([PYTHON, "-X", "utf8", __file__, *sys.argv[1:]]) as worker:
            while True:
                try:
                    return worker.wait()
                except KeyboardInterrupt:
                    continue
    STATE.mkdir(parents=True, exist_ok=True)
    with lock("verify.lock" if action == "verify" else "setup.lock"):
        configure(action)
        if action == "install":
            from install import install
            install(REPO, STATE, PYTHON, COMPOSE)
        elif action == "stop":
            sp.run([*COMPOSE, "stop"], check=True)
        else:
            if not (STATE / "installed.json").exists():
                ap.exit(2, "联网安装尚未完成，请先运行 install。\n")
            out = STATE / "runs" / (action + "-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
            out.mkdir(parents=True)
            print("本次记录", out, flush=True)
            if action == "start":
                startup(out)
            else:
                verify(out, args.vision)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("已退出。数据库可用 stop 暂停。")
        sys.exit(130)
