"""Local inference and two independently checkable field exercises."""
import base64
import html
import json
import os
import re
import secrets
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from qwen_host import sha256, write

TEXT = "qwen3.6-35b-a3b-iq2-xxs"
VISION = "qwen3-vl-4b-instruct-q4-k-m"
BASE = "http://127.0.0.1:13111"
LOCAL = "http://127.0.0.1:19111"
MODELS = "offline/qwen-models"
DRAFT_SECONDS = 1200


def core_command(root, java, memory="-Xmx1g"):
    classpath = os.pathsep.join(str(root / name) for name in (MODELS + "/core-draft.jar", "askdata-standalone.jar"))
    return [str(java), memory, "-Djava.net.preferIPv4Stack=true", f"-Daskdata.ddl-draft-timeout-ms={DRAFT_SECONDS * 1000}",
            "-cp", classpath, "hongchuang.askdata.core"]


class Router:
    def __init__(self, key, base=LOCAL):
        self.base = base
        self.key = key
        self.http = build_opener(ProxyHandler({}))

    def request(self, route, data=None, timeout=600):
        payload = None if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = Request(self.base + route, data=payload, headers={
            "Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        try:
            with self.http.open(req, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            raise RuntimeError(f"本地推理 {route} HTTP {exc.code}: {exc.read(700).decode(errors='replace')}") from exc

    def states(self):
        return {item["id"]: {"state": item["status"]["value"], "failed": bool(item["status"].get("failed"))}
                for item in self.request("/models", timeout=25)["data"]}

    def wait(self, model, wanted):
        deadline = time.monotonic() + 480
        while time.monotonic() < deadline:
            states = self.states()
            if model not in states:
                raise RuntimeError("模型清单没有 " + model)
            state = states[model]
            if state["state"] == wanted:
                return states
            if wanted == "loaded" and state["failed"]:
                raise RuntimeError("模型进程退出，请查看 qwen-router.log")
            time.sleep(1)
        raise TimeoutError("等待本地模型状态 " + model + " " + wanted)

    def unload(self):
        for model, state in self.states().items():
            if state["state"] != "unloaded":
                self.request("/models/unload", {"model": model})
                self.wait(model, "unloaded")

    def load(self, model):
        self.unload()
        start = time.perf_counter()
        self.request("/models/load", {"model": model})
        states = self.wait(model, "loaded")
        if set(states) != {VISION, TEXT} or any(s["state"] != "unloaded" for k, s in states.items() if k != model):
            raise RuntimeError("模型清单或单模型驻留检查失败")
        return {"seconds": round(time.perf_counter() - start, 2), "models": states}


def router_command(root, exe, port, key):
    cache = root / "run/qwen-cache"
    cache.mkdir(parents=True, exist_ok=True)
    return [str(exe), "--offline", "--host", "127.0.0.1", "--port", str(port),
            "--models-dir", "run/qwen-cache", "--models-preset", MODELS + "/models.ini",
            "--models-max", "1", "--timeout", str(DRAFT_SECONDS + 30), "--api-key", key]


def sample_image(path):
    from PIL import Image, ImageDraw, ImageFont
    # Separate image pixels from the inference prompt and choose fresh values on every run.
    values = {"batch": "BX-" + str(1000 + secrets.randbelow(9000)), "qty": 10 + secrets.randbelow(80)}
    image = Image.new("RGB", (800, 320), "#ffffff")
    draw = ImageDraw.Draw(image)
    windows_font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf"
    fonts = [windows_font, Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
             Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")]
    font = next((str(p) for p in fonts if p.is_file()), None)
    def face(size):
        return ImageFont.truetype(font, size) if font else ImageFont.load_default(size=size)
    draw.text((42, 24), "Inspection record", font=face(34), fill="#1c303d")
    draw.rectangle((40, 90, 757, 267), outline="#293e48", width=3)
    draw.line((40, 169, 757, 169), fill="#293e48", width=2)
    draw.line((472, 90, 472, 267), fill="#293e48", width=2)
    for xy, title in [((67, 110), "Batch ID"), ((501, 110), "Quantity")]:
        draw.text(xy, title, font=face(31), fill="#283641")
    draw.text((66, 192), values["batch"], font=face(42), fill="#111111")
    draw.text((501, 192), str(values["qty"]), font=face(42), fill="#111111")
    image.save(path)
    return values


def read_image(router, image, expected=None):
    data = image.read_bytes()
    if len(data) > 8 * 1024 ** 2:
        raise ValueError("请选择 8 MiB 以内的 PNG 或 JPEG 图片")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    else:
        raise ValueError("请选择 PNG 或 JPEG 图片")
    prompt = ("Read the batch ID and quantity exactly from the picture. "
              'Return just one JSON object with keys "batch" (string) and "qty" (integer).'
              if expected is not None else "请用中文说明图片内容，逐项转录能够辨认的文字、编号和数值。")
    parts = [{"type": "image_url", "image_url": {"url": "data:" + mime + ";base64," +
              base64.b64encode(data).decode("ascii")}}, {"type": "text", "text": prompt}]
    started = time.perf_counter()
    result = router.request("/v1/chat/completions", {"model": VISION,
        "messages": [{"role": "user", "content": parts}], "temperature": 0, "max_tokens": 256})
    answer = result["choices"][0]["message"]["content"]
    proof = {"model": result["model"], "image": image.name, "image_sha256": sha256(image),
             "prompt": prompt, "answer": answer, "usage": result.get("usage"),
             "seconds": round(time.perf_counter() - started, 2), "review": "exact_reference" if expected is not None else "manual"}
    valid = result["model"] == VISION and isinstance(answer, str) and bool(answer.strip())
    if expected is not None:
        text = re.sub(r'^\s*```(?:json)?\s*|\s*```\s*$', '', answer or '', flags=re.I)
        try:
            extracted = json.loads(text)
        except ValueError:
            extracted = None
        proof.update(expected=expected, extracted=extracted)
        valid = (valid and isinstance(extracted, dict) and extracted.get("batch") == expected["batch"]
                 and type(extracted.get("qty")) is int and extracted["qty"] == expected["qty"])
    proof["passed"] = valid
    return proof


def render_vision(out, result):
    if result["passed"] and "expected" in result:
        status = "批次和数量均与随机样本相符"
    elif "expected" in result:
        status = "请核对模型读数与样本"
    else:
        status = "自选图片 · 请人工核对原图和转录"
    document = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>智治引擎 · 本地读图</title>
<style>body{font:18px/1.6 system-ui;max-width:880px;margin:4vw auto;padding:24px;color:#182c3b}
img{max-width:100%;max-height:460px;border:1px solid #bdcbd2}pre{white-space:pre-wrap;background:#f0f5f5;padding:20px}small{overflow-wrap:anywhere}</style>
<h1>本地模型读图</h1><p>{status}</p><img src="{image}" alt="提交给模型的原图"><h2>模型原始返回</h2><pre>{answer}</pre>
<p>{model} · 请求耗时 {seconds} 秒</p><small>原图 SHA-256　{digest}</small></html>"""
    (out / "vision.html").write_text(document.replace("{status}", status).replace("{image}", html.escape(result["image"], quote=True))
        .replace("{model}", html.escape(result["model"])).replace("{seconds}", str(result["seconds"]))
        .replace("{digest}", result["image_sha256"]).replace("{answer}", html.escape(result["answer"] or "")), encoding="utf-8")


def text_test(out, base=BASE):
    from qwen_bench import client
    from prepare import query
    return verify_text(out, client(base, timeout=DRAFT_SECONDS + 30), "sprint_volume", query)


def verify_text(out, call, datasource, query):
    """Exercise the product API and compare its result with an independent PostgreSQL connection."""
    sid = next(s["id"] for s in call("GET", "/datasources")["items"] if s["code"] == datasource)
    route = f"/datasources/{sid}/ddl/"
    table = "qwen_field_" + secrets.token_hex(5)
    intent = ("建一张检验批次数量表，只要两个字段。batch_id 是唯一主键，类型为字符串 varchar(20)，"
              "保留字母与前导零。qty 是必填整数 int，不要其他字段。")
    started = time.perf_counter()
    proof = {"table": "field_bench." + table, "intent": intent, "passed": False}
    write(out / "text.json", proof)
    draft = call("POST", route + "draft", {"table": table, "schema_name": "field_bench", "intent": intent})
    proof.update(model_receipt=draft["meta"], ddl=draft["ddl"], ir=draft["ir"],
                 draft_seconds=round(time.perf_counter() - started, 2))
    write(out / "text.json", proof)
    ir = draft["ir"]
    if (draft["meta"].get("source") != "intent" or draft["meta"].get("model") != TEXT
        or ir.get("table") != table or ir.get("schema") != "field_bench"
        or {c["name"] for c in ir["columns"]} != {"batch_id", "qty"}):
        raise ValueError("产品返回的模型、目标表或字段与本次测试不符，详见 text.json")
    call("POST", route + "apply", {"ir": ir, "dry_run": True})
    applied = call("POST", route + "apply", {"ir": ir, "dry_run": False, "confirm": True})
    sql = ("SELECT json_object_agg(column_name,json_build_array(data_type,character_maximum_length,is_nullable)) "
           f"FROM information_schema.columns WHERE table_schema='field_bench' AND table_name='{table}'")
    pk_sql = ("SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid "
              f"AND a.attnum=ANY(i.indkey) WHERE i.indisprimary AND i.indrelid='field_bench.{table}'::regclass")
    cols = json.loads(query(sql))
    pk = query(pk_sql)
    proof.update(product_readback=applied["readback"], columns_sql=sql, columns=cols, primary_key_sql=pk_sql,
                 primary_key=pk, seconds=round(time.perf_counter() - started, 2))
    proof["passed"] = (applied["readback"].get("ok") is True and applied.get("executed", 0) >= 1
                       and cols == {"batch_id": ["character varying", 20, "NO"], "qty": ["integer", None, "NO"]}
                       and pk == "batch_id")
    write(out / "text.json", proof)
    return proof
