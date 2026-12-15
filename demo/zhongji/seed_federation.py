#!/usr/bin/env python3
"""创建并验证中机实验跨源逻辑视图 (达梦 LIMS 结算/项目 + PG 设备预约/台账)。

    services/ai/.venv/bin/python demo/zhongji/seed_federation.py
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from seed_release import Api, CORE  # noqa: E402

VIEW_CODE = "zj_project_equip_revenue"

SQL = """
WITH rev AS (
  SELECT b."project_no",
         SUM(b."revenue_amount") AS revenue,
         SUM(b."revenue_amount" - b."cost_amount") AS gross_profit
  FROM zj_lims.ZHONGJI.settlement_bill b
  WHERE CAST(b."bill_date" AS DATE) >= DATE '2026-01-01' AND CAST(b."bill_date" AS DATE) < DATE '2026-12-15'
  GROUP BY b."project_no"
), eq AS (
  SELECT bk."project_no",
         COUNT(*) AS booking_count,
         SUM(EPOCH(bk."end_at" - bk."start_at") / 3600.0) AS booked_hours,
         COUNT(DISTINCT bk."equip_code") AS equip_count
  FROM zj_eam.zhongji.equip_booking bk
  JOIN zj_eam.zhongji.equipment e ON e."equip_code" = bk."equip_code"
  WHERE bk."start_at" >= TIMESTAMP '2026-01-01' AND bk."start_at" < TIMESTAMP '2026-12-15'
    AND bk."booking_status" <> '已取消'
  GROUP BY bk."project_no"
)
SELECT p."project_no" AS project_no,
       c."catalog_name" AS catalog_name,
       c."category" AS category,
       ROUND(r.revenue, 2) AS revenue,
       ROUND(r.gross_profit, 2) AS gross_profit,
       COALESCE(eq.booking_count, 0) AS booking_count,
       ROUND(COALESCE(eq.booked_hours, 0), 1) AS booked_hours,
       COALESCE(eq.equip_count, 0) AS equip_count,
       ROUND(r.gross_profit / NULLIF(eq.booked_hours, 0), 2) AS profit_per_equip_hour
FROM rev r
JOIN zj_lims.ZHONGJI.test_project p ON p."project_no" = r."project_no"
JOIN zj_lims.ZHONGJI.test_catalog c ON c."catalog_id" = p."catalog_id"
JOIN eq ON eq."project_no" = p."project_no"
ORDER BY r.gross_profit DESC, p."project_no"
"""


def main():
    api = Api(CORE)
    st, _ = api.call("POST", "/auth/login", {"username": "admin", "password": "demo123"})
    if st != 200:
        raise RuntimeError(f"admin 登录失败: {st}")

    st, val = api.call("POST", "/federation/validate", {"sql": SQL, "sources": ["zj_lims", "zj_eam"]})
    print("校验:", st, json.dumps(val, ensure_ascii=False)[:300])
    if st != 200 or val.get("ok") is False:
        raise RuntimeError(f"联邦 SQL 校验失败: {val}")

    _, lst = api.call("GET", "/federation/views")
    existing = next((v for v in lst.get("items", []) if v.get("code") == VIEW_CODE), None)
    body = {"code": VIEW_CODE, "name": "中机实验 · 项目毛利与设备机时投入产出",
            "description": "跨达梦 LIMS (结算账单/项目/目录) 与 PG 设备库 (预约/台账), 按项目核算 2026 年毛利与单位机时毛利。",
            "sql": SQL, "sources": ["zj_lims", "zj_eam"], "max_rows": 5000, "timeout_ms": 60000, "status": "active"}
    if existing:
        st, view = api.call("PATCH", f"/federation/views/{existing['id']}", body)
    else:
        st, view = api.call("POST", "/federation/views", body)
    if st >= 400:
        raise RuntimeError(f"保存联邦视图失败: {st} {view}")
    vid = view["id"]
    print(f"联邦视图 #{vid} ({view['version_label'] if 'version_label' in view else VIEW_CODE}) 已保存")

    t0 = time.monotonic()
    st, res = api.call("POST", f"/federation/views/{vid}/query", {"limit": 5})
    ms = int((time.monotonic() - t0) * 1000)
    if st != 200:
        raise RuntimeError(f"联邦视图查询失败: {st} {res}")
    rows = res.get("rows", [])
    cols = res.get("columns", [])
    print(f"跨源查询成功: {len(rows)} 行 (limit 5), 耗时 {ms} ms (服务端 {res.get('duration_ms', '?')} ms)")
    print("列:", cols)
    for r in rows:
        print(" ", r)


if __name__ == "__main__":
    main()
