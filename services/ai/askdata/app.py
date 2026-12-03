"""AI Plane 内部 API (docs/design/05-api-contract.md §3)。

    uvicorn askdata.app:app --port 8100

环境变量:
    AI_PLANE_TOKEN          Core 调用时的服务令牌
    PLAN_SIGNING_KEY        与 Core 共享的计划签名密钥
    ASKDATA_META_DSN        元数据库 (读取 model_release), 如 "host=localhost dbname=askdata_dev user=askdata password=askdata"
    ASKDATA_RELEASE_FILE    无元数据库时的开发模式: 直接读取语义模型 JSON (release_id 视为 1)
    ASKDATA_DATASOURCES     业务数据源连接 (见 askdata.compiler.execute.Connections)
    ASKDATA_LLM_*           大模型配置 (见 askdata.planner.llm), 不配置则使用规则规划
"""
from __future__ import annotations

import datetime as dt
import csv
import hashlib
import hmac
import io
import json
import logging
import os
import threading
import time
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from askdata import connectors
from askdata import datasource as ds_mod
from askdata import federation as fed
from askdata import graphmine as gm
from askdata import labeling
from askdata import profiling
from askdata.kb import answer as kb_answer
from askdata.kb import extract as kb_extract
from askdata.kb import parse as kb_parse
from askdata.kb.index import KbIndex
from askdata import masking
from askdata import narrate as narr
from askdata.compiler import guard
from askdata.compiler.compile import CompileError, compile_plan
from askdata.ddl import apply as ddl_apply
from askdata.ddl import author as ddl_author
from askdata.ddl import compile as ddl_compile
from askdata.ddl import guard as ddl_guard
from askdata.ddl import ir as ddl_ir
from askdata.parse import author as parse_author
from askdata.parse import builtin as parse_builtin
from askdata.parse import detect as parse_detect_mod
from askdata.parse import files as parse_files
from askdata.parse import load as parse_load
from askdata.parse import sandbox as parse_sandbox
from askdata.compiler.execute import Connections, ExecutionError, execute
from askdata.plan.models import Filter
from askdata.plan.validate import PlanInvalid, parse_plan, validate
from askdata.eval import checks as eval_checks
from askdata.planner import diagnose
from askdata.planner import llm as llm_mod
from askdata.planner.graph import Planner
from askdata.planner.link import build_value_index
from askdata.semantic.model import SemanticError, SemanticModel
from askdata.vector import embed as embed_mod
from askdata.vector.index import build_index

log = logging.getLogger("askdata.ai")


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, **details):
        self.status, self.code, self.message, self.details = status, code, message, details


# ============================================================================ 状态
class ReleaseStore:
    def __init__(self):
        self.dsn = os.environ.get("ASKDATA_META_DSN")
        self.file = os.environ.get("ASKDATA_RELEASE_FILE")
        self._models: dict[int, SemanticModel] = {}
        self._planners: dict[int, Planner] = {}
        self._lock = threading.Lock()
        self.conns = Connections(meta_dsn=self.dsn)
        self.llm = llm_mod.from_env()
        self.vector_backend: Optional[str] = None
        self._kb: Optional[KbIndex] = None

    @property
    def kb(self) -> KbIndex:
        if not self.dsn:
            raise ApiError(409, "kb.unconfigured", "未配置 ASKDATA_META_DSN, 知识库不可用")
        with self._lock:
            if self._kb is None:
                self._kb = KbIndex(self.dsn, embed_mod.from_env())
            return self._kb

    def model(self, release_id: int) -> SemanticModel:
        with self._lock:
            if release_id in self._models:
                return self._models[release_id]
        snapshot = self._load(release_id)
        m = SemanticModel(snapshot, release_id)
        with self._lock:
            self._models[release_id] = m
        return m

    def _load(self, release_id: int) -> dict:
        if self.dsn:
            import psycopg2
            with psycopg2.connect(self.dsn) as conn, conn.cursor() as cur:
                cur.execute("SELECT snapshot FROM askdata.model_release WHERE id = %s", (release_id,))
                row = cur.fetchone()
            if not row:
                raise ApiError(404, "release.not_found", f"Release {release_id} 不存在")
            return row[0] if isinstance(row[0], dict) else json.loads(row[0])
        if self.file:
            with open(self.file, encoding="utf-8") as f:
                return json.load(f)
        raise ApiError(500, "release.unconfigured", "未配置 ASKDATA_META_DSN 或 ASKDATA_RELEASE_FILE")

    def planner(self, release_id: int) -> Planner:
        with self._lock:
            p = self._planners.get(release_id)
        if p:
            return p
        m = self.model(release_id)
        try:
            vi = build_value_index(m, self.conns)
        except Exception as e:  # noqa: BLE001  值索引失败不阻塞规划, 只是少了值链接
            log.warning("值索引构建失败: %s", e)
            vi = {}
        vectors = None
        try:
            vectors = build_index(m, vi, embed_mod.from_env(), dsn=self.dsn)
        except Exception as e:  # noqa: BLE001  向量召回失败同样不阻塞规划
            log.warning("向量索引构建失败: %s", e)
        self.vector_backend = getattr(vectors, "backend", None)
        p = Planner(m, vi, llm=self.llm, vectors=vectors)
        with self._lock:
            self._planners[release_id] = p
        return p

    def value_sets(self, release_id: int) -> dict[str, set[str]]:
        return self.planner(release_id).value_sets


store: Optional[ReleaseStore] = None


def get_store() -> ReleaseStore:
    global store
    if store is None:
        store = ReleaseStore()
    return store


# ============================================================================ app
app = FastAPI(title="红创智能问数 AI Plane", version="0.1.0")


@app.exception_handler(ApiError)
async def _api_error(_req: Request, e: ApiError):
    return JSONResponse({"error": {"code": e.code, "message": e.message, **e.details}}, status_code=e.status)


def auth(authorization: str = Header(default="")) -> None:
    token = os.environ.get("AI_PLANE_TOKEN", "dev-ai-plane-token")
    if not hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise ApiError(401, "auth.invalid", "服务令牌无效")


class PlanRequest(BaseModel):
    run_id: Optional[str] = None
    tenant_id: int = 1
    release_id: int
    question: str
    history: list[dict] = []
    today: Optional[dt.date] = None
    locale: str = "zh-CN"


@app.post("/internal/v1/plan", dependencies=[Depends(auth)])
def plan(req: PlanRequest):
    p = get_store().planner(req.release_id)
    out = p.run(req.question, req.today or dt.date.today(), req.history)
    return {"normalized_question": out["normalized_question"], "plan": out["plan"], "source": out["source"],
            "attempts": out["attempts"], "llm_calls": out["llm_calls"], "timings": out["timings"],
            "errors": out["errors"]}


class SignedPlan(BaseModel):
    payload: str
    signature: str


def verify_signature(signed: SignedPlan) -> dict:
    key = os.environ.get("PLAN_SIGNING_KEY", "dev-plan-signing-key-change-me").encode()
    expect = "hmac-sha256:" + hmac.new(key, signed.payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, signed.signature):
        raise ApiError(400, "signature_invalid", "计划签名无效, 拒绝执行")
    return json.loads(signed.payload)


@app.post("/internal/v1/execute", dependencies=[Depends(auth)])
def execute_plan(signed: SignedPlan):
    data = verify_signature(signed)
    st = get_store()
    model = st.model(int(data["approved"]["release_id"]))
    return _run_approved(model, data, st.value_sets(model.release_id))


@app.post("/internal/v1/preview", dependencies=[Depends(auth)])
def preview(signed: SignedPlan):
    """指标试算: 快照随签名负载一起传入 (工作区草稿尚未发布), 不做值索引校验。"""
    data = verify_signature(signed)
    try:
        model = SemanticModel(data["snapshot"], 0)
    except Exception as e:  # noqa: BLE001
        raise ApiError(422, "model.invalid", f"工作区快照无效: {e}")
    try:
        out = _run_approved(model, data, None)
    except ApiError as e:
        # 试算失败多半是定义问题 (列名写错、类型不符), 对建模师而言是 422 而不是上游故障
        if e.code == "datasource.error":
            raise ApiError(422, "preview.sql_failed", f"按当前定义生成的 SQL 执行失败: {e.message}")
        raise
    out["chart"] = narr.chart_spec(data["plan"], out)
    out["text"] = narr.narrate(model, data["plan"], out)["text"]
    return out


class ModelCheck(BaseModel):
    snapshot: dict
    explain: bool = True


@app.post("/internal/v1/model/validate", dependencies=[Depends(auth)])
def validate_model(req: ModelCheck):
    from askdata.modelcheck import check_model
    return check_model(req.snapshot, get_store().conns, req.explain)


def _run_approved(model: SemanticModel, data: dict, value_sets):
    t0 = time.monotonic()
    approved = data["approved"]
    st = get_store()
    try:
        qp = parse_plan(data["plan"])
    except PlanInvalid as e:
        raise ApiError(422, "plan.schema", str(e), errors=[x.to_dict() for x in e.errors])
    errs = validate(qp, model, value_sets)
    if errs:
        raise ApiError(422, errs[0].code, errs[0].message, errors=[e.to_dict() for e in errs])
    injected = [Filter(ref=f["ref"], op=f["op"], values=f["values"]) for f in approved.get("injected_filters", [])]
    as_of = dt.date.fromisoformat(approved["as_of"])
    try:
        compiled = compile_plan(model, qp, as_of, injected)
    except CompileError as e:
        raise ApiError(422, e.code, e.message)
    t1 = time.monotonic()
    ds = model.datasources.get(compiled.datasource, {})
    bases = ([model.metric_dataset(a) for m in qp.metrics for a in model.atomic_metrics(m.ref)]
             if qp.intent == "metric_query" else [qp.detail.entity])
    ctx = guard.context_for(model, bases, injected, max_limit=ds.get("max_rows", 50000))
    try:
        guard.check(compiled.sql, compiled.dialect, ctx, compiled.params)
    except guard.GuardViolation as e:
        log.error("GUARD VIOLATION run=%s rule=%s sql=%s", approved.get("run_id"), e.rule, compiled.sql)
        raise ApiError(422, "guard.violation", e.message, rule=e.rule)
    t2 = time.monotonic()
    try:
        res = execute(compiled, st.conns, ds.get("timeout_ms", 30000))
    except ExecutionError as e:
        raise ApiError(504 if e.code == "datasource.timeout" else 502, e.code, e.message)
    out = {**compiled.to_dict(), **res.to_dict(),
           "timings": {"compile_ms": int((t1 - t0) * 1000), "guard_ms": int((t2 - t1) * 1000), "exec_ms": res.exec_ms}}
    return masking.apply(out, approved.get("column_masks", []))


class NarrateRequest(BaseModel):
    run_id: Optional[str] = None
    release_id: int
    question: str
    plan: dict
    result: dict


@app.post("/internal/v1/narrate", dependencies=[Depends(auth)])
def narrate(req: NarrateRequest):
    st = get_store()
    model = st.model(req.release_id)
    out = narr.narrate(model, req.plan, req.result)
    calls = []
    if st.llm is not None and os.environ.get("ASKDATA_NARRATE_LLM") == "1" and req.result.get("rows"):
        try:
            obj, call = llm_mod.timed_call(
                st.llm, "narrate", "narrate@1", "",
                "你是数据分析师。根据查询结果用 1-3 句中文给出结论, 只能使用结果中出现的数字 (可换算为万/亿/百分比)。输出 JSON: {\"text\": \"...\"}",
                json.dumps({"question": req.question, "baseline": out["text"],
                            "columns": req.result["columns"], "rows": req.result["rows"][:50]}, ensure_ascii=False))
            calls.append(call.to_dict())
            if isinstance(obj.get("text"), str) and narr.numbers_supported(obj["text"], req.result):
                out["text"] = obj["text"]
            else:
                out["number_check"] = "failed_fallback_to_template"
        except llm_mod.LLMError as e:
            log.warning("叙述模型失败, 使用模板: %s", e)
    out["llm_calls"] = calls
    return out


class CompileRequest(BaseModel):
    plan: dict
    as_of: dt.date
    injected_filters: list[dict] = []


@app.post("/internal/v1/compile", dependencies=[Depends(auth)])
def compile_only(req: CompileRequest):
    qp = parse_plan(req.plan)
    model = get_store().model(qp.release_id)
    errs = validate(qp, model)
    if errs:
        raise ApiError(422, errs[0].code, errs[0].message, errors=[e.to_dict() for e in errs])
    c = compile_plan(model, qp, req.as_of, [Filter(**f) for f in req.injected_filters])
    return c.to_dict()


@app.get("/internal/v1/health")
def health():
    st = get_store()
    emb = embed_mod.from_env()
    return {"status": "ok", "llm": st.llm.model if st.llm else None,
            "embedding": emb.model_name if emb else None, "vector_store": st.vector_backend,
            "datasources": st.conns.codes()}


# ============================================================================ 链接诊断 (06 §3.4 测试链接)
class LinkRequest(BaseModel):
    question: str
    release_id: int                        # 值索引与向量索引沿用这个版本
    snapshot: Optional[dict] = None        # 工作区快照 (含未发布的同义词); 不传则用 release 的词典
    today: Optional[dt.date] = None


@app.post("/internal/v1/link", dependencies=[Depends(auth)])
def link_test(req: LinkRequest):
    base = get_store().planner(req.release_id)
    try:
        model, linker, rules = diagnose.for_snapshot(base, req.snapshot)
    except SemanticError as e:
        raise ApiError(422, e.code, e.message)
    return diagnose.link_report(model, linker, rules, base.vectors, req.question, req.today or dt.date.today())


# ============================================================================ 评测 (05 §2.8, 由 Core 的评测运行调用)
class EvalParse(BaseModel):
    yaml: str


@app.post("/internal/v1/eval/parse", dependencies=[Depends(auth)])
def eval_parse(req: EvalParse):
    import yaml as _yaml
    try:
        return {"cases": eval_checks.parse_cases(req.yaml)}
    except (ValueError, _yaml.YAMLError) as e:
        raise ApiError(422, "eval.invalid_cases", f"用例文件无法解析: {e}")


class EvalCheck(BaseModel):
    expect: dict
    actual: dict
    as_of: dt.date
    compare: dict = {}
    golden: Optional[dict] = None          # {datasource, sql}


@app.post("/internal/v1/eval/check", dependencies=[Depends(auth)])
def eval_check(req: EvalCheck):
    return {"checks": eval_checks.check_run(get_store().conns, req.expect, req.actual, req.as_of, req.compare, req.golden)}


# ============================================================================ 中文名称建议 (01 §4, 由 Core 的 /semantic/labels-suggest 调用)
class LabelItem(BaseModel):
    ref: str
    kind: str
    name: Optional[str] = None
    table: Optional[str] = None
    table_label: Optional[str] = None
    comment: Optional[str] = None
    data_type: Optional[str] = None
    samples: list[Any] = []


class LabelSuggest(BaseModel):
    items: list[LabelItem]


@app.post("/internal/v1/labels/suggest", dependencies=[Depends(auth)])
def labels_suggest(req: LabelSuggest):
    st = get_store()
    if st.llm is None:
        raise ApiError(409, "llm.unavailable", "没有配置大模型, 无法生成中文名称建议 (可以手工修改名称)")
    if len(req.items) > 2000:
        raise ApiError(422, "labels.too_many", "一次最多 2000 个对象")
    labels, calls = labeling.suggest(st.llm, [it.model_dump() for it in req.items])
    return {"labels": labels, "llm_calls": calls, "model": st.llm.model}


# ============================================================================ 数据源 (05 §2.4, 由 Core 代理调用)
class DatasourceTest(BaseModel):
    code: Optional[str] = None
    config: Optional[dict] = None          # 保存前测试: {type, host, port, database, user, password}


@app.get("/internal/v1/datasource/types", dependencies=[Depends(auth)])
def datasource_types():
    """连接器能力清单 (智治引擎 M1): 类型/默认端口/是否可问数。"""
    return {"types": connectors.catalog()}


@app.post("/internal/v1/datasource/test", dependencies=[Depends(auth)])
def datasource_test(req: DatasourceTest):
    st = get_store()
    cfg = req.config or (st.conns.resolve(req.code) if req.code else None)
    if cfg is None:
        raise ApiError(404, "datasource.not_found", f"数据源 {req.code} 未配置")
    if connectors.get(cfg.get("type", "postgresql")) is None:
        raise ApiError(422, "datasource.unsupported", f"暂不支持 {cfg.get('type')}")
    return ds_mod.test_connection(st.conns, cfg)


@app.post("/internal/v1/datasources/reload", dependencies=[Depends(auth)])
def datasources_reload():
    st = get_store()
    return {"codes": sorted(st.conns.meta.reload()) if st.conns.meta else sorted(st.conns.config)}


class IntrospectRequest(BaseModel):
    code: str
    profile: bool = True


@app.post("/internal/v1/introspect", dependencies=[Depends(auth)])
def introspect(req: IntrospectRequest):
    try:
        return ds_mod.introspect(get_store().conns, req.code, profile=req.profile)
    except ExecutionError as e:
        raise ApiError(502, e.code, e.message)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "datasource.error", ds_mod._err(e))


class SampleRequest(BaseModel):
    code: str
    schema_name: Optional[str] = None
    table: str
    limit: int = 20
    offset: int = 0
    order_by: list[str] = []


@app.post("/internal/v1/sample", dependencies=[Depends(auth)])
def sample(req: SampleRequest):
    try:
        return ds_mod.sample(get_store().conns, req.code, schema=req.schema_name, table=req.table, limit=req.limit,
                             offset=req.offset, order_by=req.order_by)
    except guard.GuardViolation as e:
        raise ApiError(422, "guard.violation", e.message, rule=e.rule)
    except ExecutionError as e:
        raise ApiError(422 if e.code.startswith("sample.") else 502, e.code, e.message)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "datasource.error", ds_mod._err(e))


class ProfileRequest(BaseModel):
    code: str
    schema_name: Optional[str] = None
    table: str
    columns: list[dict[str, Any]]
    timeout_ms: int = 120000
    top_n: int = 5


@app.post("/internal/v1/profile", dependencies=[Depends(auth)])
def profile(req: ProfileRequest):
    try:
        return profiling.profile(get_store().conns, req.code, req.schema_name, req.table, req.columns,
                                 timeout_ms=req.timeout_ms, top_n=max(1, min(req.top_n, 20)))
    except ExecutionError as e:
        raise ApiError(502, e.code, e.message)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "profile.error", ds_mod._err(e))


# ============================================================================ 智能建库建表 (06 §4)
class DdlDraftRequest(BaseModel):
    datasource: Optional[str] = None    # 用于确定目标方言; 与 sample 二选一
    target: Optional[str] = None        # 显式指定方言, 优先于 datasource
    intent: Optional[str] = None        # 自然语言建表意图, 走大模型
    sample: Optional[dict] = None       # {columns: [...], rows: [[...]]}, 按样本推断
    table: Optional[str] = None
    schema_name: Optional[str] = None


def _ddl_target(req_datasource: Optional[str], req_target: Optional[str]) -> Optional[str]:
    if req_target:
        if connectors.get(req_target) is None:
            raise ApiError(422, "ddl.unknown_target", f"未知目标方言 {req_target}")
        return req_target
    if req_datasource:
        cfg = get_store().conns.resolve(req_datasource)
        if cfg is None:
            raise ApiError(404, "datasource.not_configured", f"数据源 {req_datasource} 未配置")
        return cfg.get("type", "postgresql")
    return None


@app.post("/internal/v1/ddl/draft", dependencies=[Depends(auth)])
def ddl_draft(req: DdlDraftRequest):
    target = _ddl_target(req.datasource, req.target)
    try:
        if req.intent:
            st = get_store()
            if st.llm is None:
                raise ApiError(409, "llm.unavailable", "没有配置大模型, 无法按意图生成建表语句 (可以改用 sample 推断)")
            spec, meta = ddl_author.draft(st.llm, req.intent, req.sample, req.table, req.schema_name)
        elif req.sample:
            spec = ddl_ir.from_sample(req.sample.get("columns") or [], req.sample.get("rows") or [],
                                      req.table or "t_sample", req.schema_name)
            meta = {"source": "sample"}
        else:
            raise ApiError(422, "ddl.input_required", "需要 intent (自然语言) 或 sample (数据样本) 之一")
        out = {"ir": ddl_ir.to_dict(spec), "meta": meta}
        if target:
            out["target"] = target
            out["ddl"] = ddl_compile.compile_ddl(spec, target)
        return out
    except ddl_ir.DdlError as e:
        raise ApiError(422, e.code, e.message)
    except ddl_guard.DdlViolation as e:
        raise ApiError(422, "ddl.guard_violation", e.message, rule=e.rule)


class DdlPlanRequest(BaseModel):
    ir: dict
    target: str


@app.post("/internal/v1/ddl/plan", dependencies=[Depends(auth)])
def ddl_plan(req: DdlPlanRequest):
    if connectors.get(req.target) is None:
        raise ApiError(422, "ddl.unknown_target", f"未知目标方言 {req.target}")
    try:
        return ddl_apply.plan(ddl_ir.parse(req.ir), req.target)
    except ddl_ir.DdlError as e:
        raise ApiError(422, e.code, e.message)


class DdlApplyRequest(BaseModel):
    datasource: str
    ir: dict
    dry_run: bool = True
    confirm: bool = False


@app.post("/internal/v1/ddl/apply", dependencies=[Depends(auth)])
def ddl_apply_ep(req: DdlApplyRequest):
    try:
        return ddl_apply.run(get_store().conns, req.datasource, ddl_ir.parse(req.ir),
                             confirm=req.confirm, dry_run=req.dry_run)
    except ddl_ir.DdlError as e:
        raise ApiError(422, e.code, e.message)
    except ExecutionError as e:
        raise ApiError(502, e.code, e.message)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "ddl.error", ds_mod._err(e))


# ============================================================================ 多模态/半结构化解析 (指标 2)
class ParseInput(BaseModel):
    text: Optional[str] = None
    file_name: Optional[str] = None
    content_base64: Optional[str] = None


class ParseDetectRequest(ParseInput):
    limit: int = 100


def _parse_input(req: ParseInput) -> dict:
    return parse_files.to_text(req.text, req.file_name, req.content_base64)


def _trim_frame(out: dict, limit: int) -> dict:
    lim = max(1, min(int(limit), 1000))
    return {**out, "rows": out.get("rows", [])[:lim], "previewed": min(lim, len(out.get("rows", [])))}


def _builtin_preview(src, confirmed_format=None):
    meta = src["meta"]
    if "document_table" in src:
        fmt = "document_table"
        det = {"format": fmt, "confidence": 1.0, "encoding": "utf-8",
               "evidence": "按文档表格单元格提取，共 %d 张同表头的表" % meta["table_count"], "meta": {}}
        frame = src["document_table"]
    elif meta.get("table_warning") or meta.get("empty_pages"):
        fmt = "text"
        det = {"format": fmt, "confidence": 0.0, "encoding": "utf-8",
               "evidence": meta.get("table_warning") or "部分页面没有文字层，请人工核对", "meta": {}}
        frame = parse_builtin.parse(fmt, src["text"], {})
    else:
        det = parse_detect_mod.detect(src["text"], meta.get("encoding", "utf-8"), src["file_name"])
        fmt = confirmed_format or det["format"]
        return det, parse_builtin.parse(fmt, src["text"], det["meta"])
    if confirmed_format and confirmed_format != fmt:
        raise parse_builtin.ParseError("parse.format_changed", "文件与已确认的格式不一致，请重新识别")
    return det, frame


@app.post("/internal/v1/parse/detect", dependencies=[Depends(auth)])
def parse_detect(req: ParseDetectRequest):
    try:
        src = _parse_input(req)
        det, out = _builtin_preview(src)
        return {"file_name": src["file_name"], "source": src["meta"], "detect": det,
                "parse": _trim_frame(out, req.limit), "requires_llm": out.get("requires_llm", False)}
    except parse_detect_mod.DetectError as e:
        raise ApiError(422, e.code, e.message)
    except parse_builtin.ParseError as e:
        raise ApiError(422, e.code, e.message)
    except parse_files.InputError as e:
        raise ApiError(422, e.code, e.message)


class ParseCodegenRequest(ParseInput):
    instruction: Optional[str] = None
    columns: Optional[list[str]] = None
    max_attempts: int = 3
    timeout_ms: int = 8000
    limit: int = 100


@app.post("/internal/v1/parse/codegen", dependencies=[Depends(auth)])
def parse_codegen(req: ParseCodegenRequest):
    if req.columns and (len(req.columns) > parse_builtin.MAX_COLUMNS or len(set(req.columns)) != len(req.columns)
                        or any(not c.strip() for c in req.columns)):
        raise ApiError(422, "parse.invalid_columns", "目标字段请使用非空且唯一的列名，最多 200 列")
    st = get_store()
    if st.llm is None:
        raise ApiError(409, "llm.unavailable", "没有配置大模型, 无法生成解析代码")
    try:
        src = _parse_input(req)
        out = parse_author.generate(st.llm, src["text"], req.instruction, req.columns,
                                    max_attempts=max(1, min(req.max_attempts, 5)),
                                    timeout_ms=max(1000, min(req.timeout_ms, 30000)))
        return {"file_name": src["file_name"], "source": src["meta"], **out,
                "preview": _trim_frame(out["preview"], req.limit)}
    except parse_files.InputError as e:
        raise ApiError(422, e.code, e.message)
    except parse_sandbox.SandboxError as e:
        raise ApiError(422, e.code, e.message, logs=e.logs)


class ParseRunRequest(ParseInput):
    code: str
    timeout_ms: int = 8000
    limit: int = 100


@app.post("/internal/v1/parse/run", dependencies=[Depends(auth)])
def parse_run(req: ParseRunRequest):
    try:
        src = _parse_input(req)
        out = parse_sandbox.run(req.code, src["text"], timeout_ms=max(1000, min(req.timeout_ms, 30000)))
        return {"file_name": src["file_name"], **_trim_frame(out, req.limit)}
    except parse_files.InputError as e:
        raise ApiError(422, e.code, e.message)
    except parse_sandbox.SandboxError as e:
        raise ApiError(422, e.code, e.message, logs=e.logs)


def _full_parse(req) -> tuple[dict, dict]:
    """入库/导出必须重新解析原始输入，绝不复用被裁剪的页面预览。"""
    src = parse_files.to_text(req.text, req.file_name, req.content_base64)
    if getattr(req, "code", None) and req.code.strip():
        if len(src["text"]) > parse_sandbox.MAX_TEXT:
            raise parse_builtin.ParseError("parse.full_input_truncated",
                f"解析代码的完整输入超过 {parse_sandbox.MAX_TEXT} 字符，未执行入库或导出；请拆分文件后重试")
        frame = parse_sandbox.run(req.code, src["text"],
                                  timeout_ms=max(1000, min(getattr(req, "timeout_ms", 30000), 60000)))
        meta = {"mode": "sandbox", "file_name": src["file_name"]}
    else:
        det, frame = _builtin_preview(src, getattr(req, "detected_format", None))
        fmt = getattr(req, "detected_format", None) or det["format"]
        if frame.get("requires_llm"):
            raise parse_builtin.ParseError(
                "parse.code_required", "该格式需要使用已确认的解析代码才能全量处理")
        meta = {"mode": "builtin", "format": fmt, "file_name": src["file_name"]}
    if frame.get("width_error_count"):
        first = frame["width_errors"][0]
        raise parse_builtin.ParseError("parse.csv_width",
            f"CSV 有 {frame['width_error_count']} 条记录列数异常。第 {first['line']} 行起的记录有 "
            f"{first['actual']} 列，表头有 {first['expected']} 列，请修正后重试")
    if frame.get("truncated"):
        raise parse_builtin.ParseError(
            "parse.full_result_truncated", "解析结果已截断（行数上限 50000），未执行入库或导出；请拆分文件或检查解析代码")
    meta.update({"parsed_rows": len(frame.get("rows") or []), "full_parse": True})
    return frame, meta


class ParseLoadRequest(BaseModel):
    datasource: str
    table: str
    schema_name: Optional[str] = None
    columns: Optional[list[str]] = None
    rows: Optional[list[list[Any]]] = None
    text: Optional[str] = None
    file_name: Optional[str] = None
    content_base64: Optional[str] = None
    code: Optional[str] = None
    detected_format: Optional[str] = None
    timeout_ms: int = 30000
    create: bool = False


@app.post("/internal/v1/parse/load", dependencies=[Depends(auth)])
def parse_load_ep(req: ParseLoadRequest):
    try:
        columns, rows, parse_meta = req.columns, req.rows, {"mode": "legacy_rows"}
        if (req.text is not None and req.text.strip()) or req.content_base64:
            frame, parse_meta = _full_parse(req)
            columns, rows = frame.get("columns"), frame.get("rows")
        if not columns or not rows:
            raise parse_builtin.ParseError("parse.no_rows", "没有可写入的完整解析结果")
        out = parse_load.load(get_store().conns, req.datasource, req.table, columns, rows,
                              schema=req.schema_name, create=req.create)
        return {**out, "parse": parse_meta}
    except parse_load.LoadError as e:
        raise ApiError(502 if e.code.startswith("datasource.") else 422, e.code, e.message)
    except parse_builtin.ParseError as e:
        raise ApiError(422, e.code, e.message)
    except parse_files.InputError as e:
        raise ApiError(422, e.code, e.message)
    except parse_sandbox.SandboxError as e:
        raise ApiError(422, e.code, e.message, logs=e.logs)
    except ExecutionError as e:
        raise ApiError(502, e.code, e.message)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "parse.load_error", ds_mod._err(e))


class ParseExportRequest(ParseInput):
    code: Optional[str] = None
    detected_format: Optional[str] = None
    output_format: str = "csv"
    timeout_ms: int = 30000


@app.post("/internal/v1/parse/export", dependencies=[Depends(auth)])
def parse_export_ep(req: ParseExportRequest):
    try:
        frame, meta = _full_parse(req)
        fmt = req.output_format.lower()
        if fmt == "csv":
            buf = io.StringIO(newline="")
            writer = csv.writer(buf)
            writer.writerow(frame["columns"])
            writer.writerows(frame["rows"])
            content, mime, ext = "\ufeff" + buf.getvalue(), "text/csv;charset=utf-8", "csv"
        elif fmt == "json":
            records = [dict(zip(frame["columns"], row)) for row in frame["rows"]]
            content, mime, ext = json.dumps(records, ensure_ascii=False, indent=2), "application/json;charset=utf-8", "json"
        else:
            raise parse_builtin.ParseError("parse.export_format", "只支持导出 CSV 或 JSON")
        base = os.path.splitext(req.file_name or "parsed_data")[0] or "parsed_data"
        return {"file_name": f"{base}.{ext}", "mime": mime, "content": content,
                "row_count": len(frame["rows"]), "columns": frame["columns"], "parse": meta}
    except parse_builtin.ParseError as e:
        raise ApiError(422, e.code, e.message)
    except parse_files.InputError as e:
        raise ApiError(422, e.code, e.message)
    except parse_sandbox.SandboxError as e:
        raise ApiError(422, e.code, e.message, logs=e.logs)


# ============================================================================ 跨源逻辑视图 (指标 4)
class FederationRequest(BaseModel):
    sql: str
    sources: list[str] = []
    params: dict[str, Any] = {}
    limit: int = 200
    timeout_ms: int = 30000
    mode: Optional[str] = None              # auto | attach | materialize (测试用)
    policies: list[dict[str, Any]] = []     # Core 已解析到物理表/字段的行列策略
    offset: int = 0
    sort_by: Optional[str] = None
    sort_order: str = "asc"


def _federation_status(code: str) -> int:
    if code == "federation.timeout":
        return 504
    if code.startswith(("federation.source_", "federation.attach_failed", "federation.materialize_failed")):
        return 502
    return 422


@app.post("/internal/v1/federation/validate", dependencies=[Depends(auth)])
def federation_validate(req: FederationRequest):
    try:
        return fed.validate(get_store().conns, req.sql, req.sources)
    except fed.FederationError as e:
        raise ApiError(_federation_status(e.code), e.code, e.message)


@app.post("/internal/v1/federation/query", dependencies=[Depends(auth)])
def federation_query(req: FederationRequest):
    try:
        return fed.query(get_store().conns, req.sql, req.sources, req.params,
                         limit=req.limit, timeout_ms=req.timeout_ms, mode=req.mode,
                         policies=req.policies, offset=req.offset,
                         sort_by=req.sort_by, sort_order=req.sort_order)
    except fed.FederationError as e:
        raise ApiError(_federation_status(e.code), e.code, e.message)


# ============================================================================ 图关系挖掘 (指标 5)
class GraphSource(BaseModel):
    datasource: str


class GraphSearch(BaseModel):
    datasource: str
    label: str = ""
    keyword: str = ""
    limit: int = 20


class GraphNeighbors(BaseModel):
    rel_type: str = ""
    datasource: str
    node_id: str
    depth: int = 1
    limit: int = 300


class GraphPath(BaseModel):
    datasource: str
    from_id: str
    to_id: str
    max_depth: int = 10


class GraphAllPaths(BaseModel):
    datasource: str
    from_id: str
    to_id: str
    max_depth: int = 6
    max_paths: int = 20


class GraphCommunities(BaseModel):
    datasource: str
    label: str = ""
    limit: int = 600
    min_size: int = 2


class GraphPatterns(BaseModel):
    datasource: str
    limit: int = 200


class GraphCypher(BaseModel):
    datasource: str
    cypher: str
    params: dict[str, Any] = {}
    limit: int = 200


def _graph_status(code: str) -> int:
    if code == "graph.datasource_not_found" or code == "graph.node_not_found":
        return 404
    if code in ("graph.connect_failed", "graph.driver_missing", "graph.networkx_missing"):
        return 502
    return 422


def _graph_call(fn, *args, **kwargs):
    try:
        return fn(get_store().conns, *args, **kwargs)
    except gm.GraphMineError as e:
        raise ApiError(_graph_status(e.code), e.code, e.message, **e.details)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "graph.error", ds_mod._err(e))


@app.post("/internal/v1/graph/overview", dependencies=[Depends(auth)])
def graph_overview(req: GraphSource):
    return _graph_call(gm.overview, req.datasource)


@app.post("/internal/v1/graph/search", dependencies=[Depends(auth)])
def graph_search(req: GraphSearch):
    return _graph_call(gm.search, req.datasource, label=req.label, keyword=req.keyword, limit=req.limit)


@app.post("/internal/v1/graph/neighbors", dependencies=[Depends(auth)])
def graph_neighbors(req: GraphNeighbors):
    return _graph_call(gm.neighbors, req.datasource, req.node_id, depth=req.depth, limit=req.limit, rel_type=req.rel_type)


@app.post("/internal/v1/graph/shortest-path", dependencies=[Depends(auth)])
def graph_shortest_path(req: GraphPath):
    return _graph_call(gm.shortest_path, req.datasource, req.from_id, req.to_id, max_depth=req.max_depth)


@app.post("/internal/v1/graph/all-paths", dependencies=[Depends(auth)])
def graph_all_paths(req: GraphAllPaths):
    return _graph_call(gm.all_simple_paths, req.datasource, req.from_id, req.to_id,
                       max_depth=req.max_depth, max_paths=req.max_paths)


@app.post("/internal/v1/graph/communities", dependencies=[Depends(auth)])
def graph_communities(req: GraphCommunities):
    return _graph_call(gm.communities, req.datasource, label=req.label, limit=req.limit, min_size=req.min_size)


class GraphCypher(BaseModel):
    datasource: str
    cypher: str
    params: dict[str, Any] = {}
    limit: int = 200


@app.post("/internal/v1/graph/cypher", dependencies=[Depends(auth)])
def graph_cypher(req: GraphCypher):
    return _graph_call(gm.run_cypher, req.datasource, req.cypher, params=req.params, limit=req.limit)


@app.post("/internal/v1/graph/patterns", dependencies=[Depends(auth)])
def graph_patterns(req: GraphPatterns):
    return _graph_call(gm.relationship_patterns, req.datasource, limit=req.limit)


# ============================================================================ 知识库 (05 §3.6, 由 Core 调用)
class KbParse(BaseModel):
    file_name: str
    content_base64: str


@app.post("/internal/v1/kb/parse", dependencies=[Depends(auth)])
def kb_parse_file(req: KbParse):
    import base64
    import binascii

    try:
        data = base64.b64decode(req.content_base64, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError(422, "kb.invalid_content", "文件内容不是合法的 base64")
    t0 = time.monotonic()
    try:
        out = kb_parse.parse(req.file_name, data)
    except kb_parse.ParseError as e:
        raise ApiError(422, e.code, e.message)
    except Exception as e:  # noqa: BLE001  解析库的各种异常统一报 “无法解析”
        log.exception("解析失败: %s", req.file_name)
        raise ApiError(422, "kb.corrupt", f"无法解析文件: {e}")
    out["ms"] = int((time.monotonic() - t0) * 1000)
    return out


class KbIndexRequest(BaseModel):
    document_ids: list[int]
    remove: bool = False


@app.post("/internal/v1/kb/index", dependencies=[Depends(auth)])
def kb_index(req: KbIndexRequest):
    kb = get_store().kb
    if req.remove:
        kb.drop(req.document_ids)
        return {"removed": len(req.document_ids)}
    return kb.load(req.document_ids)


class KbSearch(BaseModel):
    query: str
    doc_ids: list[int] = []
    k: int = 6


@app.post("/internal/v1/kb/search", dependencies=[Depends(auth)])
def kb_search(req: KbSearch):
    t0 = time.monotonic()
    if not req.doc_ids:            # 没有可见文档: 只判断问法 (Core 据此决定是否用指标口径说明回答)
        from askdata.kb import text as kt
        return {"hits": [], "kind": kt.question_kind(req.query), "tokens": kt.query_tokens(req.query), "mode": None, "ms": 0}
    out = get_store().kb.search(req.query, req.doc_ids, max(1, min(req.k, 20)))
    out["ms"] = int((time.monotonic() - t0) * 1000)
    return out


class KbSource(BaseModel):
    n: int
    title: str = ""
    location: Optional[str] = None
    content: str
    strong: bool = False
    kind: str = "document"


class KbAnswer(BaseModel):
    question: str
    sources: list[KbSource]


@app.post("/internal/v1/kb/answer", dependencies=[Depends(auth)])
def kb_answer_question(req: KbAnswer):
    st = get_store()
    t0 = time.monotonic()
    out = kb_answer.answer(st.llm, req.question, [s.model_dump() for s in req.sources])
    out["ms"] = int((time.monotonic() - t0) * 1000)
    return out


class KbChunk(BaseModel):
    n: int
    title: str = ""
    location: Optional[str] = None
    content: str


class KbExtract(BaseModel):
    chunks: list[KbChunk]
    objects: dict


@app.post("/internal/v1/kb/extract", dependencies=[Depends(auth)])
def kb_extract_suggestions(req: KbExtract):
    st = get_store()
    if st.llm is None:
        raise ApiError(409, "llm.unavailable", "没有配置大模型, 无法从资料中提取口径建议")
    out = kb_extract.suggest(st.llm, [c.model_dump() for c in req.chunks], req.objects)
    out["model"] = st.llm.model
    out["truncated"] = len(req.chunks) > kb_extract.MAX_CHUNKS
    return out
