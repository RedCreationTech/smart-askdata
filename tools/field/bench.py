"""通过登录后的 Core HTTP 接口测试全表画像和文件导入，并用目标数据库独立回读。"""
import argparse
import base64
import json
import os
import platform
import time
import uuid
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, Request

from prepare import query


def client(base, username=None, password=None, *, timeout=330):
    opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def call(method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(base.rstrip("/") + "/api/v1" + path, data=data, method=method,
                      headers={"Content-Type": "application/json"})
        try:
            with opener.open(req, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as error:
            raise RuntimeError(f"{path} HTTP {error.code} {error.read().decode()[:400]}") from None

    call("POST", "/auth/login", {"username": username or os.getenv("FIELD_USER", "admin"),
                                "password": password or os.environ["FIELD_APP_PASSWORD"]})
    return call


def source(call, host):
    conn = {"host": host, "port": int(os.getenv("PERF_PG_PORT", "56432")),
            "database": "postgres", "user": "postgres"}
    code = "sprint_volume"
    src = next((s for s in call("GET", "/datasources")["items"] if s["code"] == code), None)
    if src is None:
        src = call("POST", "/datasources", {"code": code, "name": "现场赛容量样本", "type": "postgresql",
                   "conn": conn, "password": os.environ["PERF_PG_PASSWORD"]})
    elif any(str(src["conn"].get(k)) != str(v) for k, v in conn.items()):
        raise ValueError("已存在同名数据源且连接目标不同")
    sid = src["id"]
    scan = call("POST", f"/datasources/{sid}/introspect?wait=true")
    if scan.get("status") == "failed":
        raise RuntimeError(scan.get("error"))
    tables = call("GET", f"/datasources/{sid}/tables")["items"]
    tid = next(t["id"] for t in tables if t["schema_name"] == "field_bench" and t["table_name"] == "volume_20m")
    return sid, tid


def profile(call, tid, expected):
    start = time.perf_counter()
    result = call("POST", f"/tables/{tid}/profile")
    seconds = time.perf_counter() - start
    cols = {c["name"]: c for c in result["columns"]}
    flags = {str(v["value"]): v["count"] for v in cols["quality_flag"]["top_values"]}
    ok = (result["scope"] == "full_table" and result["row_count"] == expected["rows"]
          and cols["record_id"]["distinct_count"] == expected["distinct_record_ids"]
          and flags.get("0") == expected["flagged_rows"] and len(cols) == 4)
    return {"passed": ok, "seconds": seconds, "response": result}


def ingest(call, sid, folder):
    name = "import_" + uuid.uuid4().hex[:16]
    raw = (folder / "volume.csv").read_bytes()
    expected = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["expected"]
    body = {"file_name": "volume.csv", "content_base64": base64.b64encode(raw).decode(),
            "schema_name": "field_bench", "table": name, "create": True}
    start = time.perf_counter()
    result = call("POST", f"/datasources/{sid}/parse/load", body)
    seconds = time.perf_counter() - start
    aggregate = list(map(int, query(f"""SELECT count(*), count(distinct record_id), sum(record_id),
        sum(amount_cent), count(*) filter (where quality_flag::text in ('0','false'))
        FROM field_bench.{name}""").split("|")))
    keys = ("rows", "distinct_record_ids", "sum_id", "sum_amount_cent", "flagged_rows")
    correct = (aggregate == [expected[k] for k in keys] and result["inserted"] == expected["rows"]
               and result["governance"]["ok"] and result["governance"]["profile"]["row_count"] == expected["rows"])
    rate = expected["rows"] * 60 / seconds
    return {"passed": bool(correct and rate >= 30000), "correct": bool(correct), "seconds": seconds,
            "rows_per_minute": rate, "database_check": dict(zip(keys, aggregate)), "table": name,
            "inserted": result["inserted"], "profile_rows": result["governance"]["profile"]["row_count"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("test", choices=["profile", "import"])
    ap.add_argument("--base", required=True)
    ap.add_argument("--pg-host", default="127.0.0.1", help="AI 服务访问当前基准数据库时使用的主机名")
    ap.add_argument("--data", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    evidence = {"test": args.test, "utc": datetime.now(timezone.utc).isoformat(), "os": platform.platform(),
                "base": args.base, "passed": False}
    try:
        call = client(args.base)
        sid, tid = source(call, args.pg_host)
        if args.test == "profile":
            expected = json.loads((args.data / "test-20m/manifest.json").read_text(encoding="utf-8"))["expected"]
            evidence.update(profile(call, tid, expected))
        else:
            evidence.update(ingest(call, sid, args.data / "test-30k"))
    except Exception as exc:
        evidence["error"] = str(exc)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({k: v for k, v in evidence.items() if k != "response"})
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
