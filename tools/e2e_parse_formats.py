"""指标2 加分项验收: YAML / XML 走确定性解析, 不依赖大模型。

覆盖 记录清单 / 配置树 / 多文档 / 命名空间 / 重复子元素 / 中文与脏编码, 并守住两条口径边界:
含 DTD 的 XML 不认领也不执行, 平铺 key: value 仍归键值对 (不与 YAML 抢样本)。

前置：Core(:3110) 与 AI Plane(:8110) 已启动。
运行：python3 tools/e2e_parse_formats.py --base http://127.0.0.1:3110
输出：docs/acceptance/evidence/closure/parse-formats.json
"""
import argparse
import base64
import json
import urllib.error
import urllib.request
from http.cookiejar import CookieJar

DEMO_PW = "zztest1234"


def client(base, username):
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def call(method, path, body=None):
        req = urllib.request.Request(
            base + "/api/v1" + path,
            method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(req) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read().decode("utf-8")
            return error.code, json.loads(raw) if raw else None

    status, result = call("POST", "/auth/login", {"username": username, "password": "demo123"})
    assert status == 200, result
    return call


def check(ok, name, detail, steps):
    steps.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'} {name}: {json.dumps(detail, ensure_ascii=False)[:420]}")
    assert ok, (name, detail)


YAML_RECORDS = """# 产线批次清单 (记录挂在 batches 键下)
batches:
  - batch_no: B25010001
    product: 液压泵
    qty: 3
    note: "含, 逗号与 引号\\""
    urgent: true
  - batch_no: B25010002
    product: 伺服阀
    qty: 5
    urgent: false
"""
YAML_LIST = """- 批次号: B25010001
  数量: 3
  备注: null
- 批次号: B25010002
  数量: 5
"""
YAML_CONFIG = """service:
  name: 智治引擎
  limits:
    cpu: 2
    mem: 4G
  features:
    - federation
    - graphmine
"""
YAML_MULTI_DOC = """- id: 1
  name: 甲
---
- id: 2
  name: 乙
"""
XML_RECORDS = """<?xml version="1.0" encoding="UTF-8"?>
<records>
  <record id="1" batch="B25010001"><name>液压泵</name><qty>3</qty></record>
  <record id="2" batch="B25010002"><name>伺服阀</name><qty>5</qty></record>
</records>
"""
XML_NAMESPACED = """<ns:batchList xmlns:ns="http://hongchuang.example/zz">
  <ns:batch code="B1"><ns:item>甲</ns:item><ns:item>乙</ns:item></ns:batch>
  <ns:batch code="B2"><ns:item>丙</ns:item></ns:batch>
</ns:batchList>
"""
XML_CONFIG = '<config><server host="10.0.0.1"><port>8080</port><tls>true</tls></server></config>'
XML_DTD = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x "y">]><r><a>1</a><a>2</a></r>'
KV_FLAT = "设备编号: ZZ-001\n试验日期: 2026-10-20\n结论: 合格\n"
FIXED_WIDTH = """NAME        QTY  DUE
液压泵        3   2026-10-30
伺服阀        5   2026-11-02
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3110")
    ap.add_argument("--out", default="docs/acceptance/evidence/closure/parse-formats.json")
    args = ap.parse_args()
    admin = client(args.base, "admin")
    steps = []

    def run(label, fmt, body, columns, rows, extra=None):
        status, out = admin("POST", "/parse/detect", {"limit": 20, **body})
        det = (out or {}).get("detect", {})
        frame = (out or {}).get("parse", {})
        got_rows = [[c for c in r] for r in frame.get("rows", [])]
        detail = {"status": status, "format": det.get("format"), "confidence": det.get("confidence"),
                  "evidence": det.get("evidence"), "requires_llm": out.get("requires_llm") if out else None,
                  "columns": frame.get("columns"), "rows": got_rows,
                  "extras": {k: v for k, v in frame.items()
                             if k in ("root", "shape", "documents", "delimiter")}}
        ok = (status == 200 and det.get("format") == fmt
              and frame.get("columns") == columns and got_rows == rows
              and frame.get("requires_llm") is False)
        if extra:
            ok = ok and extra(frame, det)
        check(ok, label, detail, steps)

    run("yaml.records_wrapper", "yaml", {"text": YAML_RECORDS},
        ["batch_no", "product", "qty", "note", "urgent"],
        [["B25010001", "液压泵", 3, '含, 逗号与 引号"', True],
         ["B25010002", "伺服阀", 5, None, False]],
        extra=lambda f, d: f.get("root") == "batches")
    run("yaml.list_with_chinese_keys", "yaml", {"text": YAML_LIST},
        ["批次号", "数量", "备注"],
        [["B25010001", 3, None], ["B25010002", 5, None]])
    run("yaml.config_tree", "yaml", {"text": YAML_CONFIG},
        ["path", "value"],
        [["service.name", "智治引擎"], ["service.limits.cpu", 2], ["service.limits.mem", "4G"],
         ["service.features[0]", "federation"], ["service.features[1]", "graphmine"]],
        extra=lambda f, d: f.get("shape") == "config_tree")
    run("yaml.multi_document", "yaml", {"text": YAML_MULTI_DOC},
        ["id", "name"], [[1, "甲"], [2, "乙"]],
        extra=lambda f, d: f.get("documents") == 2 and d["meta"]["documents"] == 2)
    run("xml.records_attrs_and_children", "xml", {"text": XML_RECORDS},
        ["id", "batch", "name", "qty"],
        [["1", "B25010001", "液压泵", "3"], ["2", "B25010002", "伺服阀", "5"]],
        extra=lambda f, d: f.get("root") == "records/record" and f.get("shape") == "records")
    run("xml.namespaced_repeated_children", "xml", {"text": XML_NAMESPACED},
        ["code", "item"],
        [["B1", '["甲", "乙"]'], ["B2", "丙"]])
    run("xml.config_tree", "xml", {"text": XML_CONFIG},
        ["path", "value"],
        [["/config/server@host", "10.0.0.1"], ["/config/server/port", "8080"],
         ["/config/server/tls", "true"]],
        extra=lambda f, d: f.get("shape") == "config_tree")

    # 2-B2 脏编码: GBK 与 BOM+CRLF 的 YAML/XML 仍要识别并逐格命中
    gbk_xml = XML_RECORDS.replace("液压泵", "液压泵").encode("gb18030")
    run("xml.gbk_file", "xml",
        {"file_name": "records.xml", "content_base64": base64.b64encode(gbk_xml).decode()},
        ["id", "batch", "name", "qty"],
        [["1", "B25010001", "液压泵", "3"], ["2", "B25010002", "伺服阀", "5"]])
    bom_yaml = ("﻿" + YAML_LIST.replace("\n", "\r\n")).encode("utf-8")
    run("yaml.bom_crlf_file", "yaml",
        {"file_name": "list.yaml", "content_base64": base64.b64encode(bom_yaml).decode()},
        ["批次号", "数量", "备注"], [["B25010001", 3, None], ["B25010002", 5, None]])

    # 口径边界 1: 含 DTD/实体声明的 XML 不认领, 也不解析执行 (防实体膨胀)
    status, out = admin("POST", "/parse/detect", {"text": XML_DTD, "limit": 5})
    det = (out or {}).get("detect", {})
    check(status == 200 and det.get("format") != "xml" and out.get("requires_llm") is True,
          "safety.xml_dtd_not_claimed", {"status": status, "format": det.get("format"),
                                         "evidence": det.get("evidence"),
                                         "requires_llm": out.get("requires_llm")}, steps)

    # 口径边界 2: 平铺 key: value 仍归键值对, YAML 不抢样本
    status, out = admin("POST", "/parse/detect", {"text": KV_FLAT, "limit": 5})
    check(status == 200 and out["detect"]["format"] == "kv" and out["parse"]["row_count"] == 3,
          "boundary.flat_pairs_stay_kv", {"format": out["detect"]["format"],
                                          "rows": out["parse"]["rows"]}, steps)

    # 2-C1: 没有预置解析器的格式仍然留给大模型
    status, out = admin("POST", "/parse/detect", {"text": FIXED_WIDTH, "limit": 5})
    check(status == 200 and out["requires_llm"] is True and out["detect"]["format"] not in ("yaml", "xml"),
          "llm_path.still_open_for_unpreset", {"format": out["detect"]["format"],
                                               "evidence": out["detect"]["evidence"],
                                               "requires_llm": out["requires_llm"]}, steps)

    payload = {
        "indicator": "指标2 加分项: YAML / XML 确定性解析 (不走大模型)",
        "base": args.base,
        "samples": {"yaml": 5, "xml": 4, "boundary": 3},
        "notes": {
            "yaml_rule": "只在出现块结构 (--- / 裸 key: / - key:) 且 PyYAML 解析通过时才认领; 平铺 key: value 仍归 kv",
            "xml_rule": "重复兄弟元素 → 记录行; 其余配置树 → 路径/值两列; 去命名空间, 同名子元素汇成列表",
            "security": "含 DOCTYPE/ENTITY 的 XML 既不认领也不交给解析器执行 (防实体膨胀与外部实体引用)",
            "llm_untouched": "定宽/自定义等没有预置解析器的格式仍返回 requires_llm=true, 2-C1 路径不变",
        },
        "steps": steps,
        "all_passed": all(s["ok"] for s in steps),
    }
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(f"\n{sum(s['ok'] for s in steps)}/{len(steps)} 通过 · 证据写入 {args.out}")


if __name__ == "__main__":
    main()
