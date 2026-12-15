#!/usr/bin/env python3
"""把中机实验 3 个数据源注册进平台，完成连接测试与元数据扫描。

    bash -c 'source tools/local/env.sh && python3 demo/zhongji/setup_release.py'
"""
from __future__ import annotations

import json
import os
import sys

import httpx

CORE = os.environ.get("ASKDATA_CORE_URL", "http://127.0.0.1:3000").rstrip("/")


def main():
    client = httpx.Client(base_url=CORE + "/api/v1", timeout=120.0)
    r = client.post("/auth/login", json={"username": "admin", "password": "demo123"})
    r.raise_for_status()

    existing = {d["code"]: d for d in client.get("/datasources").json()["items"]}
    passwords = {
        "zj_lims": os.environ.get("ZZ_DM_RO_PASSWORD", "askdata_ro"),
        "zj_eam": os.environ.get("RO_PASSWORD", "askdata_ro"),
        "zj_kg": os.environ.get("ZZ_PASSWORD", "zztest1234"),
    }
    specs = [
        {"code": "zj_lims", "name": "中机实验 LIMS 经营与实验库 (达梦 DM8)", "type": "dameng",
         "conn": {"host": "127.0.0.1", "port": int(os.environ.get("ZZ_DM_PORT", "15236")),
                  "database": "ZHONGJI", "user": "askdata_ro"},
         "max_rows": 10000, "timeout_ms": 30000},
        {"code": "zj_eam", "name": "中机实验 设备与空间库 (PostgreSQL)", "type": "postgresql",
         "conn": {"host": "127.0.0.1", "port": int(os.environ.get("ZZ_PG_PORT", "15432")),
                  "database": os.environ.get("ZZ_DB", "zz"), "user": "askdata_ro"},
         "max_rows": 10000, "timeout_ms": 30000},
        {"code": "zj_kg", "name": "中机实验 业务本体知识图谱 (Neo4j)", "type": "neo4j",
         "conn": {"host": "127.0.0.1", "port": int(os.environ.get("ZZ_NEO4J_PORT", "17687")),
                  "user": "neo4j"},
         "max_rows": 50000, "timeout_ms": 30000},
    ]
    for spec in specs:
        code = spec["code"]
        payload = {**spec, "password": passwords[code]}
        if code in existing:
            ds = client.patch(f"/datasources/{existing[code]['id']}", json=payload).json()
        else:
            ds = client.post("/datasources", json=payload).json()
        ds_id = ds["id"]
        t = client.post(f"/datasources/{ds_id}/test").json()
        print(f"[数据源] {code} (id={ds_id}) 连接测试: {json.dumps(t, ensure_ascii=False)}")
        if not t.get("ok", True) and t.get("status") != "succeeded":
            sys.exit(f"连接测试失败: {code} {t}")
        scan = client.post(f"/datasources/{ds_id}/introspect?wait=true").json()
        tables = client.get(f"/datasources/{ds_id}/tables").json().get("items", [])
        print(f"[扫描] {code} 扫描状态={scan.get('status')} 发现表/节点数={len(tables)}")


if __name__ == "__main__":
    main()
