"""语义模型发布前校验 (01 §4 发布校验清单 3/4): 每个指标都必须能编译, 并可选在数据源上 EXPLAIN。"""
from __future__ import annotations

import datetime as dt
from typing import Optional

from askdata.compiler.compile import CompileError, compile_plan
from askdata.compiler.execute import Connections
from askdata.plan.validate import parse_plan, validate
from askdata.semantic.model import SemanticError, SemanticModel


def metric_probe_plan(model: SemanticModel, ref: str, dimension: Optional[str] = None,
                      time: Optional[dict] = None, grain: Optional[str] = None, limit: int = 50) -> dict:
    order = ([{"ref": ref, "dir": "desc"}] if dimension else [])
    if grain and not dimension:
        order = []
    return {"version": "1.0", "intent": "metric_query", "question": f"试算 {model.label(ref)}", "release_id": max(model.release_id, 1),
            "metrics": [{"ref": ref}], "dimensions": [{"ref": dimension}] if dimension else [],
            "time": {"dimension": None, "range": time or {"type": "to_date", "unit": "year"}, "grain": grain},
            "filters": [], "compare": [], "having": [], "order_by": order, "limit": limit, "detail": None,
            "clarify": None, "reject": None, "assumptions": [], "evidence": [], "confidence": 1.0}


def check_model(snapshot: dict, conns: Optional[Connections] = None, explain: bool = False,
                as_of: Optional[dt.date] = None) -> dict:
    errors, warnings = [], []
    try:
        model = SemanticModel(snapshot, 0)
    except SemanticError as e:
        return {"ok": False, "errors": [{"ref": None, "code": e.code, "message": e.message}], "warnings": []}
    except (KeyError, TypeError) as e:
        return {"ok": False, "errors": [{"ref": None, "code": "model.invalid", "message": f"快照结构错误: {e}"}], "warnings": []}
    as_of = as_of or dt.date.today()
    for ref in sorted(model.metrics):
        try:
            atomics = model.atomic_metrics(ref)
            for a in atomics:
                if model.metric_dataset(a) not in model.datasets:
                    raise SemanticError("model.unknown_ref", f"度量数据集不存在")
            plan = parse_plan(metric_probe_plan(model, ref))
            errs = validate(plan, model)
            if errs:
                errors.append({"ref": ref, "code": errs[0].code, "message": errs[0].message})
                continue
            compiled = compile_plan(model, plan, as_of)
        except (CompileError, SemanticError) as e:
            errors.append({"ref": ref, "code": e.code, "message": e.message})
            continue
        if explain and conns is not None:
            try:
                conn = conns.connect(compiled.datasource, 10000)
                try:
                    with conn.cursor() as cur:
                        cur.execute("EXPLAIN " + compiled.driver_sql, compiled.params)
                        cur.fetchall()
                finally:
                    conn.close()
            except Exception as e:  # noqa: BLE001
                msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
                errors.append({"ref": ref, "code": "model.explain_failed", "message": f"数据库无法执行: {msg}"})
        if not model.metrics[ref].get("definition_text"):
            warnings.append({"ref": ref, "code": "model.no_definition", "message": "缺少口径说明, 答案中将无法展示口径"})
    for d, dd in model.dimensions.items():
        if dd["dataset"] not in model.datasets:
            errors.append({"ref": d, "code": "model.unknown_ref", "message": f"维度所在数据集不存在 {dd['dataset']}"})
    return {"ok": not errors, "errors": errors, "warnings": warnings}
