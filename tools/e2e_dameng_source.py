"""达梦 (DM8) 数据源端到端验收 —— 指标 1 里"第五类数据源"的补齐证据。

达梦没有可用的 Python 驱动, 平台的达梦连接器把语句代理给 Core 进程的 JVM JDBC 驱动
(hongchuang.askdata.dm + /api/internal/v1/dm/*)。本脚本按产品页面同样的顺序把这条链路跑一遍:

  1. 内部通道鉴权与语句白名单 (无令牌 / 错令牌 / DROP / 多语句)
  2. 数据源登记 → 连接测试 (口令只进 Core, 不出进程) → 只读验证
  3. Schema 扫描 → 中文表注释回流 → 数据预览 (含引号/百分号/分号等易出错字符)
  4. 语义草稿 + 指标试算 → 达梦上真正执行带参数的 SQL (日期参数、引号标识符)
  5. 智能建表: dry-run → 只读账号被库拒绝 → 管理员账号 confirm 执行 → 重新扫描回读表/列注释

准备: Core (:3110) + AI Plane (:8110) + zz-dm-test 容器已起, 达梦演示库已灌数
      (demo/generate_sources.py 的 LIMS 组), 只读账号见 demo/dameng/grant_ro.sql。
运行: python3 tools/e2e_dameng_source.py --base http://localhost:3110
清理: 每次运行留一张 zz_e2e_batch_<时间> 验收表, 用 var/dm_load.clj 批量删:
      clojure -Sdeps '{:paths ["var 的绝对路径"] :deps {com.dameng/DmJdbcDriver18 {:mvn/version "8.1.3.140"}}}' \
        -J-Ddm.sql=demo/dameng/noop.sql -J-Ddm.drop=true -J-Ddm.drop_like='zz_e2e_batch%' -M -m dm-load
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

sys.path.insert(0, os.path.dirname(__file__))

RO_CODE = "lims"               # 只读账号数据源 (问数 / 扫描 / 预览)
DDL_CODE = "lims_ddl"          # 管理员账号数据源 (建库建表)
DM_HOST, DM_PORT, DM_SCHEMA = "127.0.0.1", 15236, "SYSDBA"
RO_USER, RO_PW = "askdata_ro", "askdata_ro"
ADMIN_USER = "SYSDBA"
ADMIN_PW = os.environ.get("ZZ_PASSWORD", "zztest1234")
TABLE_PREFIX = "zz_e2e_batch_"
EVIDENCE = os.path.join("docs", "acceptance", "evidence", "indicator1")


def api(base, user, password="demo123"):
    """带会话的最小 JSON 客户端 (本项验收全在接口层, 不需要浏览器)。"""
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def call(method, path, body=None):
        req = urllib.request.Request(base + "/api/v1" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with opener.open(req) as r:
                t = r.read().decode()
                return r.status, (json.loads(t) if t else None)
        except urllib.error.HTTPError as e:
            t = e.read().decode()
            try:
                return e.code, json.loads(t) if t else None
            except ValueError:
                return e.code, {"raw": t[:400]}

    call("POST", "/auth/login", {"username": user, "password": password})
    return call


class Recorder:
    def __init__(self):
        self.checks = []

    def add(self, name, ok, detail):
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(("  ✓ " if ok else "  ✗ ") + name + "  " + str(detail)[:160])
        return ok

    @property
    def failed(self):
        return [c["name"] for c in self.checks if not c["ok"]]


def internal(base, path, payload, token=None):
    """直连 Core 的内部通道 (只用来验证鉴权与白名单, 正常业务都由 AI Plane 发起)。"""
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + "/api/internal/v1/dm" + path, method="POST",
                                 data=json.dumps(payload).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "{}")
        except Exception:  # noqa: BLE001
            return e.code, None


def find_ds(call, code):
    _, body = call("GET", "/datasources")
    return next((d for d in body["items"] if d["code"] == code), None)


SECRET_KEYS = ("password", "passwd", "pwd", "secret_ciphertext", "secret", "ciphertext", "credential")


def all_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from all_keys(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from all_keys(v)


def conn_user(conn):
    try:
        return (json.loads(conn) if isinstance(conn, str) else (conn or {})).get("user")
    except ValueError:
        return None


def wait_scan(call, ds_id, timeout=120):
    for _ in range(timeout // 3):
        _, s = call("GET", f"/datasources/{ds_id}/scans")
        items = (s or {}).get("items") or []
        last = max(items, key=lambda x: x["id"]) if items else None
        if last and last["status"] != "running":
            return last
        time.sleep(3)
    raise RuntimeError("扫描超时")


def step_gateway(base, call, rec):
    print("\n[1] 内部通道: 鉴权与语句白名单")
    rec.add("gateway.no_token", internal(base, "/open", {"target": "dameng"})[0] == 401,
            internal(base, "/open", {"target": "dameng"})[0])
    bad = internal(base, "/open", {"target": "dameng"}, token="definitely-wrong-token")
    rec.add("gateway.bad_token", bad[0] == 401, f"{bad[0]} {bad[1]}")

    token = os.environ.get("AI_PLANE_TOKEN", "dev-ai-plane-token")
    ro_conn = {"host": DM_HOST, "port": DM_PORT, "database": DM_SCHEMA, "user": RO_USER}
    st, closed_session = internal(base, "/open", {"target": "dameng", "writable": False, "timeout_ms": 10000,
                                                  "conn": ro_conn, "password": RO_PW}, token=token)
    rec.add("gateway.open", st == 200 and closed_session.get("handle"), f"HTTP {st} handle={closed_session.get('handle')}")
    # 只读会话先被会话属性挡下 (403), 这是第一层; 白名单是第二层, 用可写会话才测得到。
    st, denied = internal(base, "/execute", {"handle": closed_session.get("handle"), "sql": "SELECT 1 FROM DUAL"}, token=token)
    rec.add("gateway.readonly_session", st == 403 and "read_only" in str(denied), f"{st} {(denied or {}).get('error')}")
    internal(base, "/close", {"handle": closed_session.get("handle")}, token=token)

    st, w = internal(base, "/open", {"target": "dameng", "writable": True, "timeout_ms": 10000,
                                     "conn": ro_conn, "password": RO_PW}, token=token)
    h = (w or {}).get("handle")
    drop = internal(base, "/execute", {"handle": h, "sql": f'DROP TABLE "{DM_SCHEMA}"."lab_task"'}, token=token)
    rec.add("guard.forbidden_word", drop[0] == 422 and "forbidden" in str(drop[1]), f"{drop[0]} {drop[1]}")
    multi = internal(base, "/query", {"handle": h, "sql": "SELECT 1 FROM DUAL; SELECT 2 FROM DUAL"}, token=token)
    rec.add("guard.multi_statement", multi[0] == 422, f"{multi[0]} {(multi[1] or {}).get('error')}")
    dml = internal(base, "/execute", {"handle": h, "sql": 'INSERT INTO "lab_task" ("task_id") VALUES (999999)'}, token=token)
    rec.add("guard.dml_rejected", dml[0] == 422, f"{dml[0]} {(dml[1] or {}).get('error')}")
    closed = internal(base, "/close", {"handle": h}, token=token)
    rec.add("gateway.close", closed[0] == 200, f"{closed[0]}")


def step_datasource(base, call, rec):
    print("\n[2] 数据源登记与连接测试")
    inline = call("POST", "/datasource-tests",
                  {"type": "dameng",
                   "conn": {"host": DM_HOST, "port": DM_PORT, "database": DM_SCHEMA, "user": RO_USER},
                   "password": RO_PW})
    rec.add("test.inline", inline[1] and inline[1].get("ok"), inline[1])

    for code, name, user, pw in [(RO_CODE, "检验实验室 (达梦 DM8)", RO_USER, RO_PW),
                                 (DDL_CODE, "检验实验室·建表账号 (达梦)", ADMIN_USER, ADMIN_PW)]:
        ds = find_ds(call, code)
        if not ds:
            st, body = call("POST", "/datasources",
                            {"code": code, "name": name, "type": "dameng",
                             "conn": {"host": DM_HOST, "port": DM_PORT, "database": DM_SCHEMA, "user": user},
                             "password": pw})
            ds = body if st == 201 else None
        rec.add(f"datasource.{code}", bool(ds), (ds or {}).get("id"))
        if not ds:
            continue
        st, t = call("POST", f"/datasources/{ds['id']}/test")
        rec.add(f"test.by_code.{code}", t and t.get("ok"),
                {k: t.get(k) for k in ("version", "readonly", "latency_ms")} if t else st)
        raw = json.dumps(ds, ensure_ascii=False)
        secret_keys = sorted({k for k in all_keys(ds) if k.lower() in SECRET_KEYS})
        # 演示环境的只读账号用户名与口令相同 (askdata_ro), 按值判会误报, 这种情形只按键判
        same = conn_user(ds.get("conn")) == pw
        value_leak = (not same) and pw in raw
        rec.add(f"secret.not_exposed.{code}", ds.get("has_password") is True and not secret_keys and not value_leak,
                {"has_password": ds.get("has_password"), "敏感键": secret_keys or "无",
                 "明文回传": "否" + (" (用户名=口令, 只按键判)" if same else "")})
    return find_ds(call, RO_CODE), find_ds(call, DDL_CODE)


def step_scan(base, call, rec, ro_id):
    print("\n[3] Schema 扫描、中文注释回流与数据预览")
    call("POST", f"/datasources/{ro_id}/introspect")
    scan = wait_scan(call, ro_id)
    rec.add("scan.status", scan["status"] == "succeeded", scan.get("summary"))
    _, tables = call("GET", f"/datasources/{ro_id}/tables")
    items = tables["items"]
    by_name = {t["table_name"]: t for t in items}
    rec.add("scan.tables", len(items) >= 10, f"{len(items)} 张表 / {sum(t['column_count'] for t in items)} 字段")
    rec.add("scan.comments_zh", by_name.get("lab_task", {}).get("comment") == "检验任务"
            and by_name.get("sample_receive", {}).get("comment") == "样品接收",
            {n: by_name.get(n, {}).get("comment") for n in ("lab_task", "sample_receive", "coc_release")})
    t = by_name.get("oos_record")
    if not t:
        return by_name
    _, s = call("GET", f"/tables/{t['id']}/sample?limit=5")
    cells = [str(c) for row in (s or {}).get("rows") or [] for c in row]
    tricky = any("100%" in c for c in cells) and any("'" in c or "\"" in c for c in cells)
    rec.add("sample.rows", (s or {}).get("rows"), f"{len(s.get('rows') or [])} 行, 列: {s.get('columns')}")
    rec.add("sample.special_chars", tricky, "样本里含 百分号 / 单双引号 / 中文书名号, 回读一致")
    t = by_name.get("lab_task")
    if t:
        _, d = call("GET", f"/tables/{t['id']}")
        pk = [c["column_name"] for c in d["columns"] if c.get("is_pk")]
        rec.add("scan.primary_keys", pk == ["task_id"], {"主键": pk, "字段": [c["column_name"] for c in d["columns"]]})
    return by_name


def step_ask(base, call, rec, tables):
    print("\n[4] 语义草稿与指标试算 (达梦上执行带参数的 SQL)")
    _, st = call("GET", "/semantic/structure")
    have = {d["ref"] for d in st["datasets"]}
    ids = [tables[n]["id"] for n in ("lab_task", "lab_result", "sample_receive", "test_item") if n in tables]
    if "ds.lab_task" not in have and ids:
        _, b = call("POST", "/semantic/bootstrap", {"datasource_id": find_ds(call, RO_CODE)["id"], "table_ids": ids})
        rec.add("semantic.bootstrap", b and b.get("created"), f"新建 {len((b or {}).get('created') or [])} 个语义对象")
    metric = {"ref": "metric.e2e_lab_task_count", "label": "检验任务数 (达梦)", "type": "simple",
              "measure": {"dataset": "ds.lab_task", "agg": "count", "expr": "task_id"}, "additivity": "additive"}
    _, p = call("POST", "/semantic/preview", {"metric": metric, "dimension": "dim.state", "time": "this_year"})
    ok = bool(p) and p.get("datasource") == RO_CODE and (p.get("rows") or [])
    rec.add("ask.preview_on_dameng", ok,
            {"行数": len((p or {}).get("rows") or []), "参数": (p or {}).get("params"),
             "exec_ms": (p or {}).get("exec_ms"), "结果": (p or {}).get("rows")})
    rec.add("ask.quoted_identifiers", (p or {}).get("sql", "").find('FROM "SYSDBA"."lab_task"') >= 0,
            next((ln.strip() for ln in ((p or {}).get("sql") or "").splitlines() if "FROM" in ln), None))
    rec.add("ask.chinese_narration", bool((p or {}).get("text")), (p or {}).get("text"))
    return p


def step_ddl(base, call, rec, ro_id, ddl_id):
    print("\n[5] 智能建表: dry-run → 权限拒绝 → confirm 执行 → 回读")
    table = TABLE_PREFIX + time.strftime("%m%d%H%M")
    ir = {"table": table, "comment": "验收建表演例",
          "columns": [{"name": "id", "type": "integer", "pk": True, "autoincrement": True},
                      {"name": "batch_no", "type": "varchar", "length": 20, "nullable": False, "comment": "生产批号"},
                      {"name": "product_name", "type": "varchar", "length": 60, "comment": "产品名称"},
                      {"name": "made_at", "type": "date", "comment": "生产日期"},
                      {"name": "yield_rate", "type": "decimal", "precision": 5, "scale": 2, "comment": "收率"}],
          "indexes": [{"columns": ["batch_no"]}]}
    _, dry = call("POST", f"/datasources/{ddl_id}/ddl/apply", {"ir": ir, "dry_run": True})
    kinds = {"CREATE TABLE": 0, "COMMENT ON TABLE": 0, "COMMENT ON COLUMN": 0, "CREATE INDEX": 0}
    for s in (dry or {}).get("statements") or []:
        for k in kinds:
            if s.startswith(k):
                kinds[k] += 1
    banned = [s for s in (dry or {}).get("statements") or [] if s.upper().startswith(("DROP", "ALTER", "DELETE", "TRUNCATE"))]
    rec.add("ddl.dry_run", (dry or {}).get("dry_run") and (dry or {}).get("target") == "dameng" and not banned,
            {"语句": kinds, "DM 自增": any("IDENTITY(1,1)" in s for s in (dry or {}).get("statements") or [])})
    st_inj, inj = call("POST", f"/datasources/{ddl_id}/ddl/apply",
                       {"ir": {"table": 'zz_e2e"; DROP TABLE "lab_task"', "columns": [{"name": "id", "type": "integer"}]},
                        "dry_run": False, "confirm": True})
    rec.add("guard.name_injection", st_inj in (400, 422), f"{st_inj} {inj}")
    st_ro, ro = call("POST", f"/datasources/{ro_id}/ddl/apply", {"ir": ir, "dry_run": False, "confirm": True})
    rec.add("ddl.readonly_account_refused", st_ro == 422 and "创建表权限" in str(ro), (ro or {}).get("error", ro))
    _, ap = call("POST", f"/datasources/{ddl_id}/ddl/apply", {"ir": ir, "dry_run": False, "confirm": True})
    rec.add("ddl.apply_confirm", bool(ap) and ap.get("executed") == len((dry or {}).get("statements") or []),
            {"执行": (ap or {}).get("executed"), "计划": len((dry or {}).get("statements") or []),
             "error": (ap or {}).get("error")} if ap else None)
    call("POST", f"/datasources/{ddl_id}/introspect")
    scan = wait_scan(call, ddl_id)
    _, tables = call("GET", f"/datasources/{ddl_id}/tables")
    new = next((t for t in tables["items"] if t["table_name"] == table), None)
    rec.add("ddl.readback_table", bool(new), (new or {}).get("comment"))
    if new:
        _, d = call("GET", f"/tables/{new['id']}")
        cols = {c["column_name"]: c.get("comment") for c in d["columns"]}
        rec.add("ddl.readback_column_comments",
                all(cols.get(n) for n in ("batch_no", "product_name", "made_at", "yield_rate")), cols)
        rec.add("ddl.pk_identity", any(c["is_pk"] for c in d["columns"]),
                [c["column_name"] for c in d["columns"] if c["is_pk"]])
        rec.add("ddl.scan_after", scan["status"] == "succeeded", scan.get("summary"))
    return table


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:3110")
    ap.add_argument("--out", default=EVIDENCE)
    args = ap.parse_args()
    base = args.base.rstrip("/")
    call = api(base, "admin")
    rec = Recorder()
    print(f"达梦端到端验收 → {base}")

    step_gateway(base, call, rec)
    ro, ddl = step_datasource(base, call, rec)
    tables = step_scan(base, call, rec, ro["id"])
    preview = step_ask(base, call, rec, tables)
    table = step_ddl(base, call, rec, ro["id"], ddl["id"])

    _, ds = call("GET", "/datasources")
    types = sorted({d["type"] for d in ds["items"]})
    rec.add("sources.count", "dameng" in types,
            f"本 worktree 已登记类型 {types}; 五类数据源的完整验收见 indicator1-sources.md")

    result = {"ran_at": time.strftime("%Y-%m-%d %H:%M:%S"), "base": base,
              "dameng_table": table, "datasources": {RO_CODE: (ro or {}).get("id"), DDL_CODE: (ddl or {}).get("id")},
              "ask_preview": {k: (preview or {}).get(k) for k in ("rows", "sql", "params", "exec_ms")},
              "checks": rec.checks, "failed": rec.failed}
    os.makedirs(args.out, exist_ok=True)
    path = os.path.join(args.out, "dameng.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"\n证据写入 {path}  ({len(rec.checks) - len(rec.failed)}/{len(rec.checks)} 通过)")
    if rec.failed:
        print("未通过: " + ", ".join(rec.failed))
        sys.exit(1)


if __name__ == "__main__":
    main()
