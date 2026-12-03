"""核对演示库和验收靶库的真实服务器类型，不输出连接口令。"""
import json
import os
import sys
from datetime import datetime, timezone

import pymysql


def inspect_server(name, port, password):
    connection = pymysql.connect(host="127.0.0.1", port=port, user="root", password=password,
                                 connect_timeout=5, read_timeout=5)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION(), @@version_comment")
            version, comment = cursor.fetchone()
    finally:
        connection.close()
    identity = f"{version} {comment}".lower()
    return {"name": name, "port": port, "version": version, "version_comment": comment,
            "is_mysql": "mysql" in identity and "mariadb" not in identity}


def main():
    targets = [
        ("demo_mes", int(os.environ.get("MYSQL_PORT", "53306")),
         os.environ.get("MYSQL_ROOT_PASSWORD", "askdata-local")),
        ("acceptance_mysql", int(os.environ.get("ZZ_MYSQL_PORT", "13306")),
         os.environ.get("ZZ_PASSWORD", "zztest1234")),
    ]
    results = []
    for name, port, password in targets:
        try:
            results.append(inspect_server(name, port, password))
        except Exception as exc:  # 不回显驱动异常，避免泄露连接信息。
            results.append({"name": name, "port": port, "is_mysql": False,
                            "error_type": type(exc).__name__})
    print(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "servers": results, "passed": all(r["is_mysql"] for r in results)},
                     ensure_ascii=False))
    return 0 if all(r["is_mysql"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
