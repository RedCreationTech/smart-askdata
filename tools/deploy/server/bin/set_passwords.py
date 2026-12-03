#!/usr/bin/env python3
"""把 Demo 账号 (密码 demo123) 改成随机密码, 写入账号文件。只用标准库 (服务器上的 Python 3.5+)。
用法: set_passwords.py http://127.0.0.1:3300 config/accounts.txt"""
import http.cookiejar
import json
import secrets
import sys
import urllib.error
import urllib.request

DEMO = ["admin", "lisi", "zhangwei", "qa_wang"]
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def main():
    base, out = sys.argv[1].rstrip("/"), sys.argv[2]
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(method, path, body=None):
        req = urllib.request.Request(base + "/api/v1" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=30) as r:
            t = r.read().decode()
            return json.loads(t) if t else None

    try:
        call("POST", "/auth/login", {"username": "admin", "password": "demo123"})
    except urllib.error.HTTPError as e:
        sys.exit("admin 已不是 demo123, 不再修改 (HTTP %s)" % e.code)
    users = {u["username"]: u for u in call("GET", "/admin/users")["items"]}
    lines = []
    for name in DEMO:
        u = users.get(name)
        if not u:
            continue
        pw = "".join(secrets.choice(ALPHABET) for _ in range(12))
        call("PUT", "/admin/users/%s" % u["id"], {
            "display_name": u["display_name"], "email": u.get("email"), "attributes": u.get("attributes") or {},
            "roles": u["roles"], "status": u.get("status") or "active", "password": pw})
        lines.append("%-10s %s    %s" % (name, pw, u["display_name"]))
    with open(out, "w") as f:
        f.write("# 红创智能问数 账号 (可在 “用户与角色” 页修改)\n" + "\n".join(lines) + "\n")
    print("已更新 %d 个账号；密码保存在受限权限的账号文件中。" % len(lines))


if __name__ == "__main__":
    main()
