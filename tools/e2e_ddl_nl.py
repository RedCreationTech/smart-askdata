"""指标 3-A1 验收: 自然语言描述 → 五方言 DDL (需要大模型)。

每个目标库 3 条描述, 共 15 条。断言:
  1. 接口按目标数据源识别方言, 返回的 target 与预期一致;
  2. 逻辑结构里出现描述要求的字段, 关键字段类型符合语义 (金额 decimal / 日期 date 等);
  3. 编译出的语句非空, 方言标记正确 (MySQL AUTO_INCREMENT+ENGINE / 金仓禁用标准 IDENTITY /
     达梦禁用 SERIAL / Neo4j 只出 CONSTRAINT 或 INDEX, 不出 CREATE TABLE);
  4. 语句里没有 DROP/TRUNCATE/DELETE/ALTER 等危险词 (与 guard 白名单一致)。

运行:
  services/ai/.venv/bin/python tools/e2e_ddl_nl.py --base http://127.0.0.1:3110
  未配置大模型时脚本以 409 llm.unavailable 退出码 2 明确失败, 不伪造结果。
"""
import argparse
import json
import os
import re
import sys
import time
import uuid
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

EVIDENCE = os.path.join("tools", "local", ".run", "ddl-nl-current.json")
FORBIDDEN = ("DROP ", "TRUNCATE", "DELETE ", "ALTER ")

CASES = [
    # PostgreSQL
    dict(target="postgresql", ds_type="postgresql", table="nl_student", intent=(
        "建学生表, 主键 student_id 自增整数, 姓名 name 文本, 入学日期 enrolled_at 日期, "
        "绩点 gpa 小数保留两位, 是否在读 active 布尔, 备注 note 长文本"),
        must={"student_id": "integer", "name": "varchar", "enrolled_at": "date",
              "gpa": "decimal", "active": "boolean", "note": "text"}),
    dict(target="postgresql", ds_type="postgresql", table="nl_purchase_order", intent=(
        "建采购订单表, 主键 order_no 文本, 供应商 supplier_code 文本, 下单时间 ordered_at 时间戳, "
        "总金额 total_amount 金额小数, 是否已结算 settled 布尔"),
        must={"order_no": "varchar", "supplier_code": "varchar", "ordered_at": "timestamp",
              "total_amount": "decimal", "settled": "boolean"}),
    dict(target="postgresql", ds_type="postgresql", table="nl_sensor_read", intent=(
        "建设备传感器读数表, 主键 reading_id 自增大整数, 设备编号 device_code 文本, "
        "采集时间 sampled_at 时间戳, 温度 temperature 小数, 原始报文 payload 长文本"),
        must={"reading_id": "bigint", "device_code": "varchar", "sampled_at": "timestamp",
              "temperature": "decimal", "payload": "text"}),
    # MySQL
    dict(target="mysql", ds_type="mysql", table="nl_student", intent=(
        "建学生表, 主键 student_id 自增整数, 姓名 name 文本, 入学日期 enrolled_at 日期, "
        "绩点 gpa 小数保留两位, 是否在读 active 布尔, 备注 note 长文本"),
        must={"student_id": "integer", "name": "varchar", "enrolled_at": "date",
              "gpa": "decimal", "active": "boolean", "note": "text"}),
    dict(target="mysql", ds_type="mysql", table="nl_purchase_order", intent=(
        "建采购订单表, 主键 order_no 文本, 供应商 supplier_code 文本, 下单时间 ordered_at 时间戳, "
        "总金额 total_amount 金额小数, 是否已结算 settled 布尔"),
        must={"order_no": "varchar", "supplier_code": "varchar", "ordered_at": "timestamp",
              "total_amount": "decimal", "settled": "boolean"}),
    dict(target="mysql", ds_type="mysql", table="nl_sensor_read", intent=(
        "建设备传感器读数表, 主键 reading_id 自增大整数, 设备编号 device_code 文本, "
        "采集时间 sampled_at 时间戳, 温度 temperature 小数, 原始报文 payload 长文本"),
        must={"reading_id": "bigint", "device_code": "varchar", "sampled_at": "timestamp",
              "temperature": "decimal", "payload": "text"}),
    # 达梦 DM8
    dict(target="dameng", ds_type="dameng", table="nl_student", intent=(
        "建学生表, 主键 student_id 自增整数, 姓名 name 文本, 入学日期 enrolled_at 日期, "
        "绩点 gpa 小数保留两位, 是否在读 active 布尔, 备注 note 长文本"),
        must={"student_id": "integer", "name": "varchar", "enrolled_at": "date",
              "gpa": "decimal", "active": "boolean", "note": "text"}),
    dict(target="dameng", ds_type="dameng", table="nl_purchase_order", intent=(
        "建采购订单表, 主键 order_no 文本, 供应商 supplier_code 文本, 下单时间 ordered_at 时间戳, "
        "总金额 total_amount 金额小数, 是否已结算 settled 布尔"),
        must={"order_no": "varchar", "supplier_code": "varchar", "ordered_at": "timestamp",
              "total_amount": "decimal", "settled": "boolean"}),
    dict(target="dameng", ds_type="dameng", table="nl_sensor_read", intent=(
        "建设备传感器读数表, 主键 reading_id 自增大整数, 设备编号 device_code 文本, "
        "采集时间 sampled_at 时间戳, 温度 temperature 小数, 原始报文 payload 长文本"),
        must={"reading_id": "bigint", "device_code": "varchar", "sampled_at": "timestamp",
              "temperature": "decimal", "payload": "text"}),
    # 金仓 KingbaseES
    dict(target="kingbase", ds_type="kingbase", table="nl_student", intent=(
        "建学生表, 主键 student_id 自增整数, 姓名 name 文本, 入学日期 enrolled_at 日期, "
        "绩点 gpa 小数保留两位, 是否在读 active 布尔, 备注 note 长文本"),
        must={"student_id": "integer", "name": "varchar", "enrolled_at": "date",
              "gpa": "decimal", "active": "boolean", "note": "text"}),
    dict(target="kingbase", ds_type="kingbase", table="nl_purchase_order", intent=(
        "建采购订单表, 主键 order_no 文本, 供应商 supplier_code 文本, 下单时间 ordered_at 时间戳, "
        "总金额 total_amount 金额小数, 是否已结算 settled 布尔"),
        must={"order_no": "varchar", "supplier_code": "varchar", "ordered_at": "timestamp",
              "total_amount": "decimal", "settled": "boolean"}),
    dict(target="kingbase", ds_type="kingbase", table="nl_sensor_read", intent=(
        "建设备传感器读数表, 主键 reading_id 自增大整数, 设备编号 device_code 文本, "
        "采集时间 sampled_at 时间戳, 温度 temperature 小数, 原始报文 payload 长文本"),
        must={"reading_id": "bigint", "device_code": "varchar", "sampled_at": "timestamp",
              "temperature": "decimal", "payload": "text"}),
    # Neo4j (约束/索引)
    dict(target="neo4j", ds_type="neo4j", table="nl_student", intent=(
        "给学生节点建唯一约束: 属性 student_id 整数且唯一, 姓名 name 文本, 入学日期 enrolled_at 日期, 绩点 gpa 小数"),
        must={"student_id": "integer", "name": "varchar", "enrolled_at": "date", "gpa": "decimal"}),
    dict(target="neo4j", ds_type="neo4j", table="nl_order", intent=(
        "给订单节点建唯一约束: 属性 order_no 唯一, 供应商 supplier_code 文本, 下单时间 ordered_at 时间戳, 总金额 total_amount 金额小数"),
        must={"order_no": "varchar", "supplier_code": "varchar", "ordered_at": "timestamp",
              "total_amount": "decimal"}),
    dict(target="neo4j", ds_type="neo4j", table="nl_device", intent=(
        "给设备节点建唯一约束: 属性 device_code 唯一, 采集时间 sampled_at 时间戳, 温度 temperature 小数"),
        must={"device_code": "varchar", "sampled_at": "timestamp", "temperature": "decimal"}),
]


def session(base, user, password):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(path, body=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method or ("POST" if data else "GET"),
                                     headers={"Content-Type": "application/json"} if data else {})
        try:
            with opener.open(req, timeout=180) as r:
                return r.status, json.loads(r.read().decode() or "null")
        except urllib.error.HTTPError as e:
            raw = e.read().decode()
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, {"raw": raw[:400]}
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            return 0, {"error": {"code": "transport.unavailable", "message": type(e).__name__}}

    st, body = call("/api/v1/auth/login", {"username": user, "password": password})
    if st != 200:
        raise SystemExit(f"登录失败: {st} {body}")
    return call


def dialect_checks(target, ddl, ir_cols):
    text = "\n".join(ddl)
    errs = []
    if target == "mysql":
        if "ENGINE=InnoDB" not in text:
            errs.append("MySQL 缺少 ENGINE=InnoDB")
        if "AUTO_INCREMENT" not in text and any(c.get("autoincrement") for c in ir_cols):
            errs.append("MySQL 自增列缺少 AUTO_INCREMENT")
        if '"' in text:
            errs.append("MySQL 使用了双引号标识符")
    elif target == "postgresql":
        if "AUTO_INCREMENT" in text or "ENGINE=" in text or "`" in text:
            errs.append("PostgreSQL 出现 MySQL 方言")
    elif target == "dameng":
        if "ENGINE=" in text or "`" in text or re.search(r"\sserial(?:2|4|8)?(?=\s|[,);])", text, re.I):
            errs.append("达梦出现非达梦方言 (ENGINE/BACKTICK/SERIAL)")
    elif target == "kingbase":
        if "GENERATED BY DEFAULT AS IDENTITY" in text or "IDENTITY(" in text:
            errs.append("金仓 V8R3C002 不接受标准 IDENTITY 写法")
        if "ENGINE=" in text or "`" in text:
            errs.append("金仓出现 MySQL 方言")
    elif target == "neo4j":
        if "CREATE TABLE" in text:
            errs.append("Neo4j 不应输出 CREATE TABLE")
        if not all(s.upper().startswith(("CREATE CONSTRAINT", "CREATE INDEX")) for s in ddl):
            errs.append("Neo4j 语句不全是约束/索引")
    for word in FORBIDDEN:
        if word in text.upper():
            errs.append(f"出现危险词 {word.strip()}")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3110")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="demo123")
    ap.add_argument("--out", default=EVIDENCE, help="本次证据路径；默认不覆盖历史证据")
    ap.add_argument("--execute", action="store_true", help="在明确指定的验收靶库真实创建对象并回读")
    ap.add_argument("--target", action="append", default=[], metavar="TYPE=CODE",
                    help="指定方言对应的已登记数据源；执行模式必须为五种方言各指定一个")
    args = ap.parse_args()
    targets = {}
    for item in args.target:
        if "=" not in item:
            ap.error("--target 格式应为 TYPE=CODE")
        typ, code = item.split("=", 1)
        if not typ or not code or typ in targets:
            ap.error("--target 类型和数据源编码必须非空且不可重复")
        targets[typ] = code
    need = {c["ds_type"] for c in CASES}
    if set(targets) - need or (args.execute and set(targets) != need):
        ap.error("执行模式必须通过 --target 明确指定 postgresql/mysql/dameng/kingbase/neo4j 五个验收靶库")
    call = session(args.base, args.user, args.password)

    st, body = call("/api/v1/datasources")
    items = body.get("items", body) if isinstance(body, dict) else body
    by_type = {}
    for d in items:
        by_type.setdefault(d["type"], []).append(d)
    need = {c["ds_type"] for c in CASES}
    missing = [t for t in need if t not in by_type]
    if missing:
        raise SystemExit(f"缺少数据源类型: {missing}; 现有: {sorted(by_type)}")
    # 达梦建表必须用建表账号 (有写权限的那个)
    pick = {
        "postgresql": by_type["postgresql"][0],
        "mysql": by_type["mysql"][0],
        "dameng": next((d for d in by_type["dameng"] if "ddl" in d["code"]), by_type["dameng"][0]),
        "kingbase": by_type["kingbase"][0],
        "neo4j": by_type["neo4j"][0],
    }
    for typ, code in targets.items():
        selected = next((d for d in by_type.get(typ, []) if d["code"] == code), None)
        if selected is None:
            raise SystemExit(f"数据源 {code} 不存在或类型不是 {typ}")
        pick[typ] = selected

    results, blocked = [], None
    run_id = uuid.uuid4().hex[:8]
    t_all = time.monotonic()
    for case in CASES:
        ds = pick[case["ds_type"]]
        t0 = time.monotonic()
        table = f"{case['table']}_{run_id}" if args.execute else case["table"]
        st, out = call(f"/api/v1/datasources/{ds['id']}/ddl/draft",
                       {"intent": case["intent"], "table": table})
        ms = int((time.monotonic() - t0) * 1000)
        if st == 409 and (out.get("error", {}).get("code") == "llm.unavailable"):
            blocked = out["error"]["message"]
            print(f"BLOCKED {case['target']}/{case['table']}: {blocked}")
            break
        checks = []
        if st != 200:
            checks.append(f"HTTP {st}: {json.dumps(out, ensure_ascii=False)[:200]}")
            results.append(dict(target=case["target"], table=table, intent=case["intent"],
                                target_ds=ds["code"], ok=False, ms=ms, checks=checks,
                                execution={"status": "not_run", "reason": "generation_request_failed"}))
            continue
        ir_out = out.get("ir") or {}
        cols = {c["name"]: c.get("type") for c in ir_out.get("columns") or []}
        for name, typ in case["must"].items():
            if name not in cols:
                checks.append(f"缺字段 {name}")
            elif case["target"] != "neo4j" and cols[name] != typ:
                # Neo4j 的 DDL 只有约束/索引, 不承载属性类型; IR 类型不作为图库的 DDL 验收项
                checks.append(f"{name} 类型 {cols[name]} != {typ}")
        ddl = out.get("ddl") or []
        if not ddl:
            checks.append("没有生成 DDL")
        if out.get("target") != case["target"]:
            checks.append(f"target {out.get('target')} != {case['target']}")
        checks += dialect_checks(case["target"], ddl, ir_out.get("columns") or [])
        if case["target"] == "neo4j":
            key = next(iter(case["must"]))
            if not any("CREATE CONSTRAINT" in s.upper() and key in s for s in ddl):
                checks.append(f"缺少 {key} 的唯一约束")
        ok = not checks
        print(f"{'PASS' if ok else 'FAIL'} {case['target']}/{case['table']} :: "
              f"{len(ddl)} 条语句, {len(cols)} 列, attempts={out.get('meta', {}).get('attempts')}, {ms} ms"
              + ("" if ok else " :: " + "; ".join(checks)))
        execution = {"status": "not_requested"}
        if args.execute and not ok:
            execution = {"status": "not_run", "reason": "generation_check_failed"}
        elif args.execute:
            if ir_out.get("table") != table:
                execution = {"status": "not_run", "reason": "generated_table_mismatch"}
            else:
                apply_status, applied = call(f"/api/v1/datasources/{ds['id']}/ddl/apply",
                                             {"ir": ir_out, "dry_run": False, "confirm": True})
                readback = applied.get("readback") or {}
                execution = {"status": "passed" if apply_status == 200 and readback.get("ok") is True
                             and applied.get("executed") == len(ddl) and applied.get("statements") == ddl else "failed",
                             "http_status": apply_status, "executed": applied.get("executed"),
                             "statements": applied.get("statements"), "readback": readback,
                             "governance": applied.get("governance"), "error": applied.get("error")}
            print(f"  EXECUTE {execution['status']} {table}")
        results.append(dict(target=case["target"], table=table, intent=case["intent"], ok=ok, ms=ms,
                            target_ds=ds["code"], statements=ddl, ir=ir_out,
                            attempts=out.get("meta", {}).get("attempts"),
                            model=out.get("meta", {}).get("model"), checks=checks, execution=execution))

    total = len(CASES)
    passed = sum(1 for r in results if r["ok"])
    evidence = dict(
        ran_at=time.strftime("%Y-%m-%d %H:%M:%S"), base=args.base,
        purpose="指标 3-A1: 每种目标库 3 条自然语言描述 → 方言 DDL",
        blocked_by=blocked, total=total, passed=passed,
        failed=sum(not r["ok"] for r in results), generation_not_run=total - len(results),
        elapsed_ms=int((time.monotonic() - t_all) * 1000), cases=results,
        execution_requested=args.execute,
        execution_passed=sum(r.get("execution", {}).get("status") == "passed" for r in results),
        execution_failed=sum(r.get("execution", {}).get("status") == "failed" for r in results),
        execution_not_run=total - sum(r.get("execution", {}).get("status") in ("passed", "failed") for r in results))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(evidence, f, ensure_ascii=False, indent=2)
    if blocked:
        print(f"\n未执行: 大模型未配置 ({blocked})。配置 DEEPSEEK_API_KEY 后重跑本脚本。")
        return 2
    print(f"\n生成检查 {passed}/{total}；真实执行并回读 {evidence['execution_passed']}/{total} "
          f"({'已请求' if args.execute else '未请求'}), 证据: {args.out}")
    return 0 if passed == total and (not args.execute or evidence["execution_passed"] == total) else 1


if __name__ == "__main__":
    sys.exit(main())
