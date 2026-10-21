"""数据源: 密码密文契约、配置解析顺序、连通/只读测试、Schema 扫描、样例数据。"""
import base64
import json
import os

import pytest

from askdata import datasource as ds
from askdata.compiler.execute import Connections
from conftest import DEFAULT_DS, ROOT

CONTRACT = json.loads((ROOT / "contracts/secrets/datasource_secret.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 密文契约 (与 Core secrets.clj 互通)
def test_decrypts_ciphertext_made_by_core():
    blob = base64.b64decode(CONTRACT["by_core"])
    assert ds.decrypt_secret(blob, CONTRACT["tenant_id"], CONTRACT["code"]) == CONTRACT["plaintext"]


def test_roundtrip_and_aad_binding():
    blob = ds.encrypt_secret("s3cret", 1, "erp")
    assert ds.decrypt_secret(blob, 1, "erp") == "s3cret"
    from cryptography.exceptions import InvalidTag
    with pytest.raises(InvalidTag):
        ds.decrypt_secret(blob, 1, "mes")          # 密文不能挪到别的数据源记录上用


def test_master_key_from_env(monkeypatch):
    key = base64.b64encode(os.urandom(32)).decode()
    monkeypatch.setenv("ASKDATA_MASTER_KEY", key)
    blob = ds.encrypt_secret("x", 1, "erp")
    monkeypatch.delenv("ASKDATA_MASTER_KEY")
    from cryptography.exceptions import InvalidTag
    with pytest.raises(InvalidTag):
        ds.decrypt_secret(blob, 1, "erp")          # 换了主密钥就解不开
    monkeypatch.setenv("ASKDATA_MASTER_KEY", "c2hvcnQ=")
    with pytest.raises(ValueError):
        ds.master_key()


# ---------------------------------------------------------------- 配置解析: 环境变量优先, 其次元数据库
@pytest.fixture(scope="module")
def meta_dsn():
    dsn = os.environ.get("ASKDATA_TEST_META_DSN", "host=localhost dbname=askdata_test user=askdata password=askdata")
    import psycopg2
    try:
        psycopg2.connect(dsn).close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"测试元数据库不可用: {e}")
    return dsn


def test_meta_datasource_is_decrypted(meta_dsn):
    import psycopg2
    cfg = DEFAULT_DS["erp"]
    with psycopg2.connect(meta_dsn) as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM askdata.datasource WHERE code = 'ut_erp'")
        cur.execute("INSERT INTO askdata.datasource (tenant_id, code, name, type, conn, secret_ciphertext)"
                    " VALUES (1, 'ut_erp', '测试', 'postgresql', %s, %s)",
                    (json.dumps({k: cfg[k] for k in ("host", "database", "user")}),
                     ds.encrypt_secret(cfg["password"], 1, "ut_erp")))
    try:
        conns = Connections(config={"erp": cfg}, meta_dsn=meta_dsn)
        got = conns.resolve("ut_erp")
        assert got["password"] == cfg["password"] and got["type"] == "postgresql"
        assert conns.resolve("erp") is cfg, "环境变量里的同名配置优先"
        assert conns.resolve("nope") is None
        assert "ut_erp" in conns.codes()
    finally:
        with psycopg2.connect(meta_dsn) as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM askdata.datasource WHERE code = 'ut_erp'")


# ---------------------------------------------------------------- 测试 / 扫描 / 样例 (需要 Demo 库)
def test_connection_reports_version_and_readonly(conns):
    ok = ds.test_connection(conns, conns.resolve("mes"))
    assert ok["ok"] and ok["version"] and ok["readonly"] is True
    bad = ds.test_connection(conns, {**conns.resolve("erp"), "password": "wrong"})
    assert not bad["ok"] and "password" in bad["error"]


def test_introspect_pg_and_mysql(conns):
    erp = ds.introspect(conns, "erp", "postgres")
    tables = {t["name"]: t for t in erp["tables"]}
    assert {"sales_order", "sales_order_line", "region"} <= set(tables)
    line = {c["name"]: c for c in tables["sales_order_line"]["columns"]}
    assert line["line_id"]["is_pk"] and line["order_id"]["fk_ref"] == "public.sales_order.order_id"
    assert line["order_id"]["profile"]["fk_source"] == "declared"
    assert line["qty"]["profile"]["null_ratio"] == 0 and line["qty"]["profile"]["samples"]
    assert tables["region"]["comment"] == "销售大区"
    mes = ds.introspect(conns, "mes", "mysql")
    batch = next(t for t in mes["tables"] if t["name"] == "production_batch")
    assert batch["comment"] == "生产批次"
    assert next(c for c in batch["columns"] if c["name"] == "line_id")["fk_ref"].endswith("production_line.line_id")


def test_fk_inferred_by_name_when_not_declared():
    t = lambda name, cols: {"schema": "s", "name": name, "columns": [  # noqa: E731
        {"name": c, "is_pk": pk, "fk_ref": None} for c, pk in cols]}
    tables = {("s", "orders"): t("orders", [("order_id", True), ("customer_id", False), ("note", False)]),
              ("s", "customers"): t("customers", [("customer_id", True), ("name", False)])}
    ds._infer_fks(tables)
    cust = tables[("s", "orders")]["columns"][1]
    assert cust["fk_ref"] == "s.customers.customer_id" and cust["fk_source"] == "inferred"
    assert tables[("s", "orders")]["columns"][2]["fk_ref"] is None


def test_sample_is_guarded_and_quoted(conns):
    r = ds.sample(conns, "erp", "postgres", "public", "region", 500)
    assert r["sql"].endswith("LIMIT 100") and '"public"."region"' in r["sql"]
    assert r["columns"] and len(r["rows"]) <= 100
    with pytest.raises(Exception):
        ds.sample(conns, "erp", "postgres", "public", "region; drop table region", 5)


# ---------------------------------------------------------------- HTTP (由 Core 代理)
def test_endpoints(conns):
    from fastapi.testclient import TestClient
    from askdata import app as appmod
    os.environ.update({"AI_PLANE_TOKEN": "t0k3n", "ASKDATA_DATASOURCES": json.dumps(DEFAULT_DS),
                       "ASKDATA_RELEASE_FILE": str(ROOT / "demo/semantic_model.json")})
    os.environ.pop("ASKDATA_META_DSN", None)
    appmod.store = None
    c = TestClient(appmod.app)
    h = {"Authorization": "Bearer t0k3n"}
    assert c.post("/internal/v1/datasource/test", headers=h, json={"code": "mes"}).json()["ok"]
    r = c.post("/internal/v1/datasource/test", headers=h, json={"config": {**DEFAULT_DS["erp"], "password": "x"}}).json()
    assert r["ok"] is False
    assert c.post("/internal/v1/datasource/test", headers=h, json={"code": "nope"}).status_code == 404
    assert len(c.post("/internal/v1/introspect", headers=h, json={"code": "mes", "profile": False}).json()["tables"]) >= 4
    s = c.post("/internal/v1/sample", headers=h, json={"code": "mes", "table": "production_line", "limit": 2}).json()
    assert len(s["rows"]) == 2
