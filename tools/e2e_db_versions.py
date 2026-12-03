"""逐个运行资源受限的临时真实数据库，核验版本、只读权限、元数据和 DDL。"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

import psycopg2
import pymysql
from askdata import datasource
from askdata.compiler.execute import Connections
from askdata.ddl import apply as ddl_apply, ir

IMAGES = (("postgresql", "postgres:15-alpine"), ("postgresql", "postgres:17-alpine"), ("mysql", "mysql:9.6"))
PASSWORD = "temporary_compat_test"


def available_memory():
    out = subprocess.run(["docker", "exec", "askdata-local-pg-1", "cat", "/proc/meminfo"],
                         check=True, capture_output=True, text=True, timeout=10).stdout
    return int(next(line.split()[1] for line in out.splitlines() if line.startswith("MemAvailable:"))) // 1024


def execute(cmd, **kwargs):
    return subprocess.run(cmd, check=True, capture_output=True, text=True, **kwargs)


def wait_database(kind, port):
    end = time.monotonic() + 120
    while time.monotonic() < end:
        try:
            if kind == "postgresql":
                return psycopg2.connect(host="127.0.0.1", port=port, dbname="postgres", user="postgres",
                                        password=PASSWORD, connect_timeout=2)
            return pymysql.connect(host="127.0.0.1", port=port, user="root", password=PASSWORD, connect_timeout=2)
        except Exception:
            time.sleep(2)
    raise RuntimeError("临时数据库 120 秒内未就绪")


def test_database(kind, image, port, minimum):
    name = "askdata-compat-" + uuid.uuid4().hex[:12]
    available = available_memory()
    if available < minimum:
        raise RuntimeError(f"Docker 可用内存 {available} MiB 低于 {minimum} MiB")
    command = ["docker", "run", "-d", "--rm", "--pull", "never", "--name", name,
               "--memory", "640m", "--memory-swap", "640m", "--cpus", "1.0", "--pids-limit", "128",
               "-p", f"127.0.0.1:{port}:{5432 if kind == 'postgresql' else 3306}"]
    command += (["-e", f"POSTGRES_PASSWORD={PASSWORD}", image] if kind == "postgresql" else
                ["-e", f"MYSQL_ROOT_PASSWORD={PASSWORD}", image, "--innodb-buffer-pool-size=96M",
                 "--performance-schema=OFF", "--max-connections=40", "--character-set-server=utf8mb4"])
    execute(command, timeout=30)
    result = {"image": image, "type": kind, "container_memory_mib": 640,
              "container_cpus": 1, "docker_available_before_mib": available, "checks": {}}
    try:
        admin = wait_database(kind, port)
        try:
            with admin.cursor() as cur:
                if kind == "postgresql":
                    cur.execute("CREATE USER compat_ro WITH PASSWORD %s", (PASSWORD,))
                    cur.execute("CREATE TABLE zz_parent (id integer PRIMARY KEY)")
                    cur.execute("CREATE TABLE zz_child (id integer PRIMARY KEY, parent_id integer REFERENCES zz_parent(id), note text)")
                    cur.execute("COMMENT ON TABLE zz_child IS '验收子表'")
                    cur.execute("COMMENT ON COLUMN zz_child.note IS '备注'")
                    cur.execute("INSERT INTO zz_parent VALUES (1)")
                    cur.execute("INSERT INTO zz_child VALUES (1,1,'中文，特殊字符'),(2,1,NULL)")
                    cur.execute("GRANT USAGE ON SCHEMA public TO compat_ro")
                    cur.execute("GRANT SELECT ON zz_parent, zz_child TO compat_ro")
                    dbname, admin_user, schema = "postgres", "postgres", "public"
                else:
                    cur.execute("SELECT VERSION(), @@version_comment")
                    mysql_identity = " ".join(str(x) for x in cur.fetchone())
                    cur.execute("CREATE DATABASE compat CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
                    cur.execute("CREATE USER 'compat_ro'@'%%' IDENTIFIED BY %s", (PASSWORD,))
                    cur.execute("CREATE TABLE compat.zz_parent (id integer PRIMARY KEY)")
                    cur.execute("CREATE TABLE compat.zz_child (id integer PRIMARY KEY, parent_id integer, "
                                "note text COMMENT '备注', FOREIGN KEY (parent_id) REFERENCES zz_parent(id)) COMMENT='验收子表'")
                    cur.execute("INSERT INTO compat.zz_parent VALUES (1)")
                    cur.execute("INSERT INTO compat.zz_child VALUES (1,1,'中文，特殊字符'),(2,1,NULL)")
                    cur.execute("GRANT SELECT, SHOW VIEW ON compat.* TO 'compat_ro'@'%'")
                    dbname, admin_user, schema = "compat", "root", "compat"
            admin.commit()
        finally:
            admin.close()
        common = {"type": kind, "host": "127.0.0.1", "port": port, "database": dbname, "password": PASSWORD}
        ro, writer = {**common, "user": "compat_ro"}, {**common, "user": admin_user}
        conns = Connections({"read": ro, "write": writer})
        status = datasource.test_connection(conns, ro)
        result["server_version"] = status.get("version")
        result["checks"]["connect_readonly"] = bool(status.get("ok") and status.get("readonly"))
        metadata = datasource.introspect(conns, "read", profile=False)
        table = next(x for x in metadata["tables"] if x["schema"] == schema and x["name"] == "zz_child")
        cols = {x["name"]: x for x in table["columns"]}
        result["checks"]["comments_and_fk"] = (table.get("comment") == "验收子表" and
            cols["note"].get("comment") == "备注" and cols["id"].get("is_pk") and
            cols["parent_id"].get("fk_ref") == f"{schema}.zz_parent.id" and
            (cols["parent_id"].get("profile") or {}).get("fk_source") == "declared")
        pages = [datasource.sample(conns, "read", schema=schema, table="zz_child", limit=1,
                                   offset=n, order_by=["id"]) for n in (0, 1)]
        id_index = pages[0]["columns"].index("id")
        note_index = pages[0]["columns"].index("note")
        result["checks"]["preview_pages_values"] = ([p["rows"][0][id_index] for p in pages] == [1, 2] and
            [p["rows"][0][note_index] for p in pages] == ["中文，特殊字符", None] and
            pages[0]["has_more"] and not pages[1]["has_more"])
        try:
            if kind == "postgresql":
                illegal = psycopg2.connect(host="127.0.0.1", port=port, dbname=dbname,
                                           user="compat_ro", password=PASSWORD, connect_timeout=5)
            else:
                illegal = pymysql.connect(host="127.0.0.1", port=port, database=dbname,
                                          user="compat_ro", password=PASSWORD, connect_timeout=5)
            try:
                with illegal.cursor() as cur:
                    cur.execute(f"CREATE TABLE {schema}.zz_forbidden (id integer)")
                illegal.commit()
                result["checks"]["readonly_denies_create"] = False
            finally:
                illegal.close()
        except Exception as exc:
            result["checks"]["readonly_denies_create"] = (
                getattr(exc, "pgcode", None) == "42501" if kind == "postgresql"
                else bool(exc.args and exc.args[0] in (1044, 1142, 1227)))
            result["readonly_create_error_type"] = type(exc).__name__
            result["readonly_create_error_code"] = getattr(exc, "pgcode", None) if kind == "postgresql" else exc.args[0]
        spec = ir.from_sample(["item_id", "name", "amount"], [[1, "甲", "1.23456789"]], "zz_generated")
        applied = ddl_apply.run(conns, "write", spec, confirm=True, dry_run=False)
        result["checks"]["ddl_execute_readback"] = bool(applied.get("readback", {}).get("ok") and applied.get("executed"))
        result["checks"]["real_mysql_identity"] = (kind != "mysql" or
            ("mariadb" not in mysql_identity.lower() and "mysql" in mysql_identity.lower()))
        if kind == "mysql":
            result["mysql_identity"] = mysql_identity
        result["ok"] = all(result["checks"].values())
        return result
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=30)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--execute", action="store_true", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--min-available-mib", type=int, default=1536)
    args = parser.parse_args()
    evidence = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "scope": "顺序启动本机 Docker 临时容器；每次一个，结束删除本次容器及其临时数据", "cases": []}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for i, (kind, image) in enumerate(IMAGES):
        print(f"开始 {image}", flush=True)
        try:
            case = test_database(kind, image, 26432 + i if kind == "postgresql" else 26306 + i,
                                 args.min_available_mib)
        except Exception as exc:
            case = {"image": image, "type": kind, "ok": False, "error_type": type(exc).__name__,
                    "error": str(exc).splitlines()[0][:300]}
        evidence["cases"].append(case)
        evidence["passed"] = sum(bool(x.get("ok")) for x in evidence["cases"])
        evidence["total"] = len(IMAGES)
        out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{'PASS' if case['ok'] else 'FAIL'} {image} {case.get('checks', case.get('error'))}", flush=True)
        if not case["ok"]:
            break
    return 0 if evidence["passed"] == len(IMAGES) else 1


if __name__ == "__main__":
    raise SystemExit(main())
