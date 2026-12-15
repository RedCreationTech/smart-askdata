#!/usr/bin/env python3
"""在运行中的 Core (nREPL 7001) 内发布中机实验语义版本，并补齐 tester 角色权限。

    bash -c 'source tools/local/env.sh && python3 demo/zhongji/seed_release.py'
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RENDERED = os.path.join(ROOT, "tools/local/.run/zhongji_model.json")
CORE = os.environ.get("ASKDATA_CORE_URL", "http://127.0.0.1:3000").rstrip("/")
NREPL_PORT = int(os.environ.get("APP_NREPL_PORT", "7001"))


class Api:
    def __init__(self, base):
        self.base = base + "/api/v1"
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=60) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")


def bencode(x) -> bytes:
    if isinstance(x, str):
        b = x.encode("utf-8")
        return f"{len(b)}:".encode() + b
    if isinstance(x, dict):
        items = sorted((bencode(k), bencode(v)) for k, v in x.items())
        return b"d" + b"".join(k + v for k, v in items) + b"e"
    if isinstance(x, (list, tuple)):
        return b"l" + b"".join(bencode(i) for i in x) + b"e"
    if isinstance(x, int):
        return f"i{x}e".encode()
    raise TypeError(type(x))


def bdecode(buf: bytes):
    def _parse(i):
        c = chr(buf[i])
        if c == "i":
            j = buf.index(b"e", i)
            return int(buf[i + 1:j]), j + 1
        if c == "l":
            i += 1
            out = []
            while buf[i:i + 1] != b"e":
                v, i = _parse(i)
                out.append(v)
            return out, i + 1
        if c == "d":
            i += 1
            out = {}
            while buf[i:i + 1] != b"e":
                k, i = _parse(i)
                v, i = _parse(i)
                out[k.decode("utf-8", "replace")] = v
            return out, i + 1
        j = buf.index(b":", i)
        n = int(buf[i:j])
        return buf[j + 1:j + 1 + n], j + 1 + n

    return _parse(0)[0]


def nrepl_eval(code: str, timeout: float = 60.0):
    with socket.create_connection(("127.0.0.1", NREPL_PORT), timeout=timeout) as s:
        s.sendall(bencode({"op": "eval", "code": code, "id": "zj-seed"}))
        s.settimeout(timeout)
        buf = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
            try:
                msg = bdecode(buf)
            except (ValueError, IndexError):
                continue
            buf = b""
            if "err" in msg:
                raise RuntimeError(msg["err"].decode("utf-8", "replace"))
            if "value" in msg:
                return msg["value"].decode("utf-8", "replace")
            if "ex" in msg:
                raise RuntimeError(str(msg))
    raise RuntimeError("nREPL 未返回 value")


def main():
    subprocess.run([sys.executable, os.path.join(ROOT, "demo/render_model.py"),
                    "--in", os.path.join(ROOT, "demo/zhongji/semantic_model.json"),
                    "--out", RENDERED], check=True)
    code = (
        "(do (require '[hongchuang.askdata.seed :as seed] '[hongchuang.askdata.plan.sign :as sign] "
        "'[jsonista.core :as json] '[clojure.string :as str] '[integrant.repl.state :as state]) "
        "(let [q (:db.sql/query-fn state/system) f " + json.dumps(RENDERED) + "] "
        "(seed/seed-demo! q f (:askdata/secrets state/system)) "
        "(let [model (json/read-value (slurp f) json/keyword-keys-object-mapper) "
        "snap (dissoc model :security) h (sign/sha256 (sign/canonical-json snap)) "
        "cur (some->> (q :get-active-release {:tenant_id 1}) :release_id (hash-map :id) (q :get-release))] "
        "(if (and cur (= h (:snapshot_hash cur)) (str/starts-with? (:version_label cur) \"zhongji-v\")) "
        "{:release_id (:id cur) :version_label (:version_label cur) :changed false} "
        "(let [label (loop [i 1] (let [l (if (= i 1) \"zhongji-v1\" (str \"zhongji-v1.\" i))] "
        "(if (q :find-release-by-label {:tenant_id 1 :version_label l}) (recur (inc i)) l))) "
        "{:keys [id]} (q :insert-release! {:tenant_id 1 :version_label label :snapshot (json/write-value-as-string snap) "
        ":snapshot_hash h :notes \"中机实验语义模型\" :validation (json/write-value-as-string {:ok true :source \"seed\"}) :published_by nil})] "
        "(q :set-active-release! {:tenant_id 1 :release_id id :switched_by nil}) "
        "(q :mark-release-activated! {:tenant_id 1 :id id}) "
        "{:release_id id :version_label label :changed true})))))"
    )
    print("nREPL seed-release ->", nrepl_eval(code))

    client = Api(CORE)
    print("登录 admin:", client.call("POST", "/auth/login", {"username": "admin", "password": "demo123"}))
    tester_role = {"code": "tester", "name": "实验员", "permissions": ["ask", "export"]}
    _, pol = client.call("GET", "/admin/policies")
    existing = next((r for r in pol.get("roles", []) if r.get("code") == "tester"), None)
    if existing:
        st, body = client.call("PUT", f"/admin/roles/{existing['id']}", tester_role)
    else:
        st, body = client.call("POST", "/admin/roles", tester_role)
    if st >= 400:
        raise RuntimeError(f"保存 tester 角色失败: {st} {body}")
    st, rels = client.call("GET", "/releases")
    items = rels.get("items", rels if isinstance(rels, list) else [])
    print("当前生效版本:", [{k: x.get(k) for k in ("id", "version_label", "active")} for x in items if x.get("active")])
    for u in ["admin", "chen_lab", "lin_tester"]:
        print(f"登录 {u}:", client.call("POST", "/auth/login", {"username": u, "password": "demo123"}))


if __name__ == "__main__":
    main()
