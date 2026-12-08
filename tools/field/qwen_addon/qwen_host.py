"""Windows field kit machine state and local-only evidence collection."""
import ctypes
import hashlib
import json
import os
import platform
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "run"
RECEIPT = WORK / "qwen-active.json"
GIB = 1024 ** 3
DATABASES = {
    "PostgreSQL": "zhizhi-field-pg-1",
    "MySQL": "zhizhi-field-extra-wms-1",
    "达梦 DM8": "zhizhi-field-extra-lims-1",
    "人大金仓 KingbaseES": "zhizhi-field-extra-srm-1",
    "Neo4j": "zhizhi-field-graph-neo-1",
}


def utc():
    return datetime.now(timezone.utc).isoformat()


def output_folder():
    out = WORK / datetime.now().strftime("qwen-%Y%m%d-%H%M%S-%f")
    out.mkdir(parents=True)
    return out


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(path)


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def media(hashes=True):
    prior = read(ROOT / "manifest.json")
    addon = read(ROOT / "qwen-manifest.json")
    if sha256(ROOT / "manifest.json") != addon["base_manifest_sha256"]:
        raise ValueError("主包版本不匹配，请使用现场赛 Windows x64 离线冻结版。")
    for name in ["jre/bin/java.exe", "offline/llama/llama-server.exe", "tools/extra_sources.py"]:
        if name not in prior or not (ROOT / name).is_file():
            raise FileNotFoundError("缺少主包组件 " + name)
    for name in ("mysql", "kingbase", "dm8"):
        path = ROOT / "offline/databases" / (name + ".tar")
        if not path.is_file():
            raise FileNotFoundError("缺少五库数据源包 " + str(path))
    for name, expected in addon["files"].items():
        path = ROOT / name
        if path.stat().st_size != expected["bytes"] or (hashes and sha256(path) != expected["sha256"]):
            raise ValueError("增量包文件校验失败 " + name)
    return {"base_manifest_sha256": addon["base_manifest_sha256"],
            "addon_manifest_sha256": sha256(ROOT / "qwen-manifest.json"), "full_hash_check": hashes}


def memory():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint32) for name in ("length", "load")] + [
            (name, ctypes.c_uint64) for name in ("physical", "available", "commit_limit", "commit_available",
                                                 "virtual", "virtual_available", "extended")]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx failed")
    return {"physical_bytes": status.physical, "available_bytes": status.available,
            "available_GiB": round(status.available / GIB, 2), "load_percent": status.load}


def database_state():
    env = os.environ.copy()
    if env.get("ProgramFiles"):
        env["PATH"] = str(Path(env["ProgramFiles"]) / "Docker/Docker/resources/bin") + os.pathsep + env["PATH"]
    try:
        result = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True,
                                text=True, timeout=20, env=env)
        running = set(result.stdout.splitlines()) if result.returncode == 0 else set()
        engine = "available" if result.returncode == 0 else "unavailable"
    except (OSError, subprocess.TimeoutExpired):
        running, engine = set(), "unavailable"
    states = {label: name in running for label, name in DATABASES.items()}
    return {"engine": engine, "running": states, "running_count": sum(states.values())}


def snapshot(label, require_five=False):
    db = database_state()
    state = {"stage": label, "time": utc(), "windows": platform.platform(), "memory": memory(), "databases": db}
    print(f"{label} | 五库 {db['running_count']}/5 | 可用物理内存 {state['memory']['available_GiB']} GiB", flush=True)
    if require_five and db["running_count"] != 5:
        raise RuntimeError("五库未全部运行，请查看 QwenStart 窗口和数据库回读记录。")
    return state


class NetworkProof:
    def __init__(self, out):
        self.file = out / "network.jsonl"
        self.pids = []
        self.errors = []
        self.samples = 0
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.poll, daemon=True)

    def sample(self):
        from windows_offline import network_ok
        try:
            args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "tools/qwen_network.ps1")]
            pids = self.pids.copy()
            if pids:
                args.extend(["-Processes", ",".join(map(str, pids))])
            sample = json.loads(subprocess.check_output(args, timeout=45, encoding="utf-8"))
            self.samples += 1
            if not network_ok(sample):
                self.errors.append("有活动物理网卡、默认路由或非回环连接")
        except Exception as error:
            self.errors.append(str(error))
            sample = {"time": utc(), "sampling_error": str(error)}
        with self.file.open("a", encoding="utf-8") as log:
            log.write(json.dumps(sample, ensure_ascii=False) + "\n")

    def poll(self):
        while not self.stop.wait(4):
            self.sample()

    def start(self):
        self.sample()
        self.worker.start()

    def finish(self):
        self.stop.set()
        self.worker.join()
        self.sample()
        return {"passed": self.samples >= 2 and not self.errors, "samples": self.samples,
                "errors": list(dict.fromkeys(self.errors)), "log": self.file.name}
