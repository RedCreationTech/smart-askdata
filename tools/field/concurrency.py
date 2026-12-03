"""独立评测实例上保留 400 个不同身份，各自登录，同步发起 20 个三万行画像任务。"""
import argparse
import concurrent.futures as futures
import json
import os
import platform
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from bench import client
from prepare import query


def deadlocks(container, database):
    if not database.replace("_", "").isalnum():
        raise ValueError("不合法的元数据库名")
    sql = f"select deadlocks from pg_stat_database where datname='{database}'"
    return int(subprocess.check_output(["docker", "exec", container, "psql", "-U", "postgres",
                                        "-Atqc", sql], text=True))


def run(args, result):
    admin = client(args.base)
    sources = admin("GET", "/datasources")["items"]
    sid = next(s["id"] for s in sources if s["code"] == "sprint_volume")
    tables = admin("GET", f"/datasources/{sid}/tables")["items"]
    table = next(t for t in tables if t["schema_name"] == "field_bench" and
                 (t["table_name"] == args.table if args.table else t["table_name"].startswith("import_")))
    result["table"] = table["table_name"]
    known = {u["username"] for u in admin("GET", "/admin/users")["items"]}
    password = os.environ["FIELD_LOAD_PASSWORD"]
    names = [f"field_p3_{i:03}" for i in range(1, 401)]

    def login(name):
        if name not in known:
            # Each worker uses its own admin session for account creation.
            creator = client(args.base)
            creator("POST", "/admin/users", {"username": name, "display_name": "容量复测 " + name[-3:],
                    "password": password, "roles": ["modeler"]})
        return client(args.base, name, password)

    with futures.ThreadPoolExecutor(max_workers=6) as pool:
        sessions = list(pool.map(login, names))
    entries = list(zip(names, sessions))
    def verify(entry):
        expected, call = entry
        current = call("GET", "/me")
        if current["username"] != expected:
            raise ValueError("会话身份不符")
        return current["id"]

    with futures.ThreadPoolExecutor(max_workers=12) as pool:
        result["unique_before"] = len(set(pool.map(verify, entries)))
        before = deadlocks(args.meta_container, args.meta_db)
        data_before = int(query("select deadlocks from pg_stat_database where datname=current_database()"))
        barrier = threading.Barrier(20, timeout=60)
        active = 0
        peak = 0
        lock = threading.Lock()

        def task(i):
            nonlocal peak, active
            barrier.wait()
            with lock:
                active += 1
                peak = max(peak, active)
            start = time.perf_counter()
            try:
                profile = sessions[i]("POST", f"/tables/{table['id']}/profile")
                columns = {c["name"]: c for c in profile["columns"]}
                if profile["row_count"] != 30000 or columns["record_id"]["distinct_count"] != 30000:
                    raise ValueError(f"任务 {i} 返回内容不符")
                start_ns, end_ns = profile["execution_ns"]
                return {"user": names[i], "server_start_ns": start_ns, "server_end_ns": end_ns,
                        "rows": profile["row_count"], "seconds": time.perf_counter() - start}
            finally:
                with lock:
                    active -= 1

        start = time.perf_counter()
        with futures.ThreadPoolExecutor(max_workers=20) as workers:
            jobs = [workers.submit(task, i) for i in range(20)]
            # Heartbeats use other identities; task sessions aren't shared across threads.
            result["background_identities"] = len(set(pool.map(verify, entries[20:])))
            result["tasks"] = [job.result() for job in jobs]
        result["task_and_heartbeat_seconds"] = time.perf_counter() - start
        result["client_peak_inflight"] = peak
        result["unique_after"] = len(set(pool.map(verify, entries)))
        after = deadlocks(args.meta_container, args.meta_db)
        result.update(meta_deadlocks_before=before, meta_deadlocks_after=after)
        events = [(task[key], change) for task in result["tasks"]
                  for key, change in [("server_start_ns", 1), ("server_end_ns", -1)]]
        concurrency = server_peak = 0
        for _, change in sorted(events):
            concurrency += change
            server_peak = max(server_peak, concurrency)
        result["server_peak_executing"] = server_peak
        data_after = int(query("select deadlocks from pg_stat_database where datname=current_database()"))
        result.update(source_deadlocks_before=data_before, source_deadlocks_after=data_after)
        result["passed"] = (result["unique_before"] == result["unique_after"] == 400 and peak == 20
                            and result["background_identities"] == 380 and after == before
                            and data_before == data_after and server_peak == 20)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", required=True)
    ap.add_argument("--table", help="P2 生成的三万行目标表")
    ap.add_argument("--meta-container", required=True)
    ap.add_argument("--meta-db", required=True)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    result = dict(passed=False, utc=datetime.now(timezone.utc).isoformat(), os=platform.platform())
    try:
        run(args, result)
    except Exception as exc:
        result["error"] = str(exc)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(result)
    raise SystemExit(0 if result["passed"] else 1)
