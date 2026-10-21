#!/usr/bin/env python3
"""从镜像仓库 (默认 docker.m.daocloud.io 镜像站) 拉取 linux/amd64 镜像, 生成 docker-archive 并 docker load。

用途: 老版本 Docker (如 18.03) 拉取新镜像时报 "missing signature key" —— 它不认识 OCI 格式的镜像清单。
这个脚本自己按 Registry HTTP API 下载配置与各层, 组装成老 Docker 也能 load 的 docker-archive。
只用 Python 3.6+ 标准库。

用法: regpull.py [--registry docker.m.daocloud.io] [--cache DIR] library/python:3.11-slim [pgvector/pgvector:pg16 ...]
载入后的镜像名与参数相同 (如 library/python:3.11-slim → python:3.11-slim)。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

INDEX_TYPES = ("application/vnd.docker.distribution.manifest.list.v2+json", "application/vnd.oci.image.index.v1+json")
MANIFEST_TYPES = ("application/vnd.docker.distribution.manifest.v2+json", "application/vnd.oci.image.manifest.v1+json")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)
UA = {"User-Agent": "docker/18.03 regpull"}   # 对象存储 (Cloudflare) 会拒绝默认的 Python-urllib UA


class Registry:
    def __init__(self, host):
        self.host = host
        self.tokens = {}

    def _token(self, repo, challenge):
        m = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        q = {"service": m.get("service", ""), "scope": "repository:%s:pull" % repo}
        url = m["realm"] + "?" + urllib.parse.urlencode(q)
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            d = json.loads(r.read().decode())
        return d.get("token") or d.get("access_token")

    def get(self, repo, path, accept=None, stream_to=None):
        url = "https://%s/v2/%s/%s" % (self.host, repo, path)
        for attempt in range(6):
            headers = dict(UA)
            if accept:
                headers["Accept"] = ", ".join(accept)
            if repo in self.tokens:
                headers["Authorization"] = "Bearer " + self.tokens[repo]
            try:
                resp = OPENER.open(urllib.request.Request(url, headers=headers), timeout=120)
            except urllib.error.HTTPError as e:
                if e.code == 401 and repo not in self.tokens:
                    self.tokens[repo] = self._token(repo, e.headers.get("WWW-Authenticate", ""))
                    continue
                if e.code in (301, 302, 303, 307, 308):
                    # 跳转到对象存储: 不带仓库的 Authorization
                    resp = urllib.request.urlopen(urllib.request.Request(e.headers["Location"], headers=UA), timeout=120)
                elif e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    time.sleep(3 * (attempt + 1))
                    continue
                else:
                    raise RuntimeError("%s → HTTP %s %s" % (url, e.code, e.read()[:200]))
            except (urllib.error.URLError, OSError) as e:
                if attempt < 5:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise
            if stream_to is None:
                return resp.headers.get("Content-Type", ""), resp.read()
            try:
                with open(stream_to, "wb") as f:
                    shutil.copyfileobj(resp, f, 1 << 20)
                return resp.headers.get("Content-Type", ""), None
            except (OSError, urllib.error.URLError) as e:  # 下载中断: 重试
                if attempt < 5:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise
        raise RuntimeError("重试次数用完: " + url)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def pull(reg, ref, cache, load=True):
    name, _, tag = ref.rpartition(":")
    if not name or "/" in tag:
        name, tag = ref, "latest"
    ctype, body = reg.get(name, "manifests/" + tag, INDEX_TYPES + MANIFEST_TYPES)
    doc = json.loads(body.decode())
    mt = doc.get("mediaType") or ctype.split(";")[0]
    if mt in INDEX_TYPES or "manifests" in doc:
        pick = [m for m in doc["manifests"]
                if m.get("platform", {}).get("os") == "linux" and m.get("platform", {}).get("architecture") == "amd64"
                and m.get("platform", {}).get("variant") in (None, "")]
        if not pick:
            raise RuntimeError("%s 没有 linux/amd64 版本" % ref)
        ctype, body = reg.get(name, "manifests/" + pick[0]["digest"], MANIFEST_TYPES)
        doc = json.loads(body.decode())
    os.makedirs(cache, exist_ok=True)
    work = tempfile.mkdtemp(prefix="regpull-", dir=cache)
    try:
        cfg_digest = doc["config"]["digest"]
        cfg_name = cfg_digest.split(":")[1] + ".json"
        _, cfg = reg.get(name, "blobs/" + cfg_digest)
        assert "sha256:" + hashlib.sha256(cfg).hexdigest() == cfg_digest, "配置摘要不符"
        with open(os.path.join(work, cfg_name), "wb") as f:
            f.write(cfg)
        layers = []
        total = len(doc["layers"])
        for i, layer in enumerate(doc["layers"]):
            d = layer["digest"]
            blob = os.path.join(cache, d.replace(":", "_"))
            if not (os.path.exists(blob) and sha256_file(blob) == d):
                t0 = time.time()
                reg.get(name, "blobs/" + d, stream_to=blob + ".part")
                if sha256_file(blob + ".part") != d:
                    raise RuntimeError("层 %s 摘要不符" % d)
                os.rename(blob + ".part", blob)
                print("  层 %d/%d %.1f MB %.0f 秒" % (i + 1, total, os.path.getsize(blob) / 1e6, time.time() - t0), flush=True)
            else:
                print("  层 %d/%d 已缓存" % (i + 1, total), flush=True)
            rel = "%s/layer.tar" % d.split(":")[1]
            target = os.path.join(work, rel)
            if not os.path.exists(target):          # 同一层可能出现多次 (如空层)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.link(blob, target)
            layers.append(rel)
        short = re.sub(r"^library/", "", name)
        with open(os.path.join(work, "manifest.json"), "w") as f:
            json.dump([{"Config": cfg_name, "RepoTags": ["%s:%s" % (short, tag)], "Layers": layers}], f)
        archive = os.path.join(cache, "%s_%s.tar" % (short.replace("/", "_"), tag))
        with tarfile.open(archive, "w") as tar:
            for entry in sorted(os.listdir(work)):
                tar.add(os.path.join(work, entry), arcname=entry)
        if load:
            subprocess.check_call(["docker", "load", "-i", archive])
            os.remove(archive)
        return "%s:%s" % (short, tag)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", default="docker.m.daocloud.io")
    ap.add_argument("--cache", default="/var/tmp/regpull")
    ap.add_argument("--no-load", action="store_true")
    ap.add_argument("images", nargs="+")
    a = ap.parse_args()
    reg = Registry(a.registry)
    for ref in a.images:
        print("== " + ref, flush=True)
        print("   → " + pull(reg, ref, a.cache, load=not a.no_load), flush=True)


if __name__ == "__main__":
    sys.exit(main())
