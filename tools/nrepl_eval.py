#!/usr/bin/env python3
"""极简 nREPL 客户端: 向正在运行的 nREPL 发送 Clojure 代码并打印结果 (无第三方依赖)。

适合在终端/脚本里做 REPL 驱动开发, 不必每次重启 JVM:
    python3 tools/nrepl_eval.py '(reset)'                   # integrant.repl 重载代码并重启系统
    python3 tools/nrepl_eval.py -f apps/core/dev/scratch.clj
    python3 tools/nrepl_eval.py --ns user '(kit/sync-modules)'

端口: --port, 或 $NREPL_PORT, 或当前目录向上查找 .nrepl-port, 默认 7888。
"""
import argparse
import os
import socket
import sys
import uuid


def bencode(x) -> bytes:
    if isinstance(x, int):
        return b"i%de" % x
    if isinstance(x, str):
        x = x.encode()
    if isinstance(x, bytes):
        return b"%d:%s" % (len(x), x)
    if isinstance(x, list):
        return b"l" + b"".join(bencode(i) for i in x) + b"e"
    if isinstance(x, dict):
        return b"d" + b"".join(bencode(k) + bencode(v) for k, v in sorted(x.items())) + b"e"
    raise TypeError(type(x))


class Reader:
    def __init__(self, sock):
        self.sock, self.buf = sock, b""

    def _need(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError("nREPL 连接关闭")
            self.buf += chunk

    def _take(self, n):
        self._need(n)
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def read(self):
        self._need(1)
        c = self.buf[:1]
        if c == b"i":
            self._take(1)
            num = b""
            while True:
                ch = self._take(1)
                if ch == b"e":
                    return int(num)
                num += ch
        if c == b"l":
            self._take(1)
            out = []
            while True:
                self._need(1)
                if self.buf[:1] == b"e":
                    self._take(1)
                    return out
                out.append(self.read())
        if c == b"d":
            self._take(1)
            out = {}
            while True:
                self._need(1)
                if self.buf[:1] == b"e":
                    self._take(1)
                    return out
                k = self.read()
                out[k] = self.read()
        length = b""
        while True:
            ch = self._take(1)
            if ch == b":":
                break
            length += ch
        return self._take(int(length)).decode("utf-8", "replace")


def find_port():
    if os.environ.get("NREPL_PORT"):
        return int(os.environ["NREPL_PORT"])
    d = os.getcwd()
    while True:
        p = os.path.join(d, ".nrepl-port")
        if os.path.exists(p):
            return int(open(p).read().strip())
        if os.path.dirname(d) == d:
            return 7888
        d = os.path.dirname(d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("code", nargs="?")
    ap.add_argument("-f", "--file")
    ap.add_argument("--port", type=int)
    ap.add_argument("--ns", default="user")
    ap.add_argument("--timeout", type=float, default=600)
    a = ap.parse_args()
    code = open(a.file, encoding="utf-8").read() if a.file else (a.code or sys.stdin.read())
    s = socket.create_connection(("127.0.0.1", a.port or find_port()), timeout=a.timeout)
    msg_id = str(uuid.uuid4())
    s.sendall(bencode({"op": "eval", "code": code, "ns": a.ns, "id": msg_id}))
    r, failed = Reader(s), False
    while True:
        m = r.read()
        if m.get("id") != msg_id:
            continue
        if "out" in m:
            sys.stdout.write(m["out"])
        if "err" in m:
            sys.stderr.write(m["err"])
        if "value" in m:
            print(m["value"])
        if "ex" in m:
            failed = True
        if "done" in m.get("status", []):
            break
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
