#!/usr/bin/env python3
"""把 demo/semantic_model.json 里的 {{环境变量}} 渲染成这台机器实际的数据源连接。

    python3 demo/render_model.py --out tools/local/.run/semantic_model.json     # 本地开发 (变量见 tools/local/env.sh)
    python3 demo/render_model.py --only erp,mes --host-env ... --out ...        # 服务器部署: 只保留本机真实存在的源

规则:
  - 值写成 "{{VAR}}": 整个值就是这一个变量时按类型转换 (纯数字转成 int, 端口才是数字), 混在字符串里则原样替换。
  - 变量缺失直接报错退出 —— 绝不把 {{VAR}} 当地址写进数据库。
  - 密码不进模型文件: 每条数据源用 "password_env": "变量名" 声明从哪里取, 由 seed 加密后写入 datasource.secret_ciphertext。
    这里只检查变量有没有配置, 没配则打印警告 (数据源仍可保存, 但连接测试会因为没有密码而失败)。
  - --only 过滤数据源清单, 同时把 security.datasource_grants 里被过滤掉的编码一并删掉。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

TOKEN = re.compile(r"\{\{([A-Z0-9_]+)\}\}")


def resolve(value, missing: set):
    if isinstance(value, dict):
        return {k: resolve(v, missing) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, missing) for v in value]
    if not isinstance(value, str) or "{{" not in value:
        return value

    whole = TOKEN.fullmatch(value)
    names = TOKEN.findall(value)
    for n in names:
        if os.environ.get(n) in (None, ""):
            missing.add(n)
    if missing:
        return value
    out = TOKEN.sub(lambda m: os.environ[m.group(1)], value)
    if whole and re.fullmatch(r"-?\d+", out):
        return int(out)
    return out


def main() -> int:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="src", default=os.path.join(root, "demo/semantic_model.json"))
    ap.add_argument("--out", default="-", help="渲染结果写到哪个文件 ('-' = stdout)")
    ap.add_argument("--only", help="逗号分隔的数据源编码, 只保留这些 (部署机器上没有的源不登记)")
    args = ap.parse_args()

    with open(args.src, encoding="utf-8") as f:
        model = json.load(f)

    only = set(args.only.split(",")) if args.only else None
    if only is not None:
        model["datasources"] = [d for d in model["datasources"] if d["code"] in only]
        kept = {d["code"] for d in model["datasources"]}
        grants = model.get("security", {}).get("datasource_grants", {})
        for role in list(grants):
            grants[role] = [c for c in grants[role] if c in kept]

    missing: set[str] = set()
    model = resolve(model, missing)
    if missing:
        print("缺少环境变量, 无法渲染数据源连接: " + ", ".join(sorted(missing)), file=sys.stderr)
        print("本地开发请先 source tools/local/env.sh (它已导出这些变量)。", file=sys.stderr)
        return 2

    for d in model["datasources"]:
        env = d.get("password_env")
        if env and not os.environ.get(env):
            print(f"  ! 数据源 {d['code']} 的密码变量 {env} 未配置, 该源保存后连不上", file=sys.stderr)

    text = json.dumps(model, ensure_ascii=False, indent=2)
    if args.out == "-":
        sys.stdout.write(text)
    else:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"已渲染 {len(model['datasources'])} 个数据源 → {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
