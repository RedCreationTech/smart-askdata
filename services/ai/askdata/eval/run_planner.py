"""规划器评测 (不需要业务数据库, 只需要语义模型与值索引快照)。

    python -m askdata.eval.run_planner --set acceptance --mode llm --repeat 3 --report out/eval.json
    python -m askdata.eval.run_planner --set paraphrases --mode hybrid

mode: rule (只用规则) | hybrid (规则可信时不调模型) | llm (每题都调模型); 模型配置见 askdata/planner/llm.py。
MVP 通过标准 (07 §4): 验收集在同一 Release 上连续 3 次全部通过。
"""
import argparse
import datetime as dt
import json
import pathlib
import statistics
import time

import yaml

from askdata.eval.plan_check import check_plan
from askdata.planner import llm as llm_mod
from askdata.planner.graph import Planner
from askdata.semantic.model import SemanticModel

ROOT = pathlib.Path(__file__).resolve().parents[4]


def load_cases(name: str):
    if name == "acceptance":
        spec = yaml.safe_load((ROOT / "demo/acceptance.yaml").read_text(encoding="utf-8"))
        cases = []
        for c in spec["cases"] + spec["guards"]:
            exp = c["expect"]
            if exp.get("reject", {}).get("reason") == "policy_denied":
                exp = {"intent": "metric_query"}          # 权限拒绝在 Core 审批完成, 规划层应给出正常计划
            cases.append({"code": c["code"], "q": c["question"], "history": c.get("history", []), "expect": exp})
        return cases, dt.date.fromisoformat(spec["as_of"])
    spec = yaml.safe_load((ROOT / f"services/ai/tests/fixtures/{name}.yaml").read_text(encoding="utf-8"))
    return [{"code": f"P{i + 1:02d}", **c} for i, c in enumerate(spec["cases"])], dt.date.fromisoformat(spec["as_of"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="paraphrases", choices=["acceptance", "paraphrases", "recall"])
    ap.add_argument("--mode", default=None, choices=[None, "rule", "hybrid", "llm"])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--report")
    ap.add_argument("--vectors", default="on", choices=["on", "off"], help="向量召回 (需要本地向量模型)")
    a = ap.parse_args()

    model = SemanticModel(json.loads((ROOT / "demo/semantic_model.json").read_text(encoding="utf-8")))
    vi = json.loads((ROOT / "services/ai/tests/fixtures/value_index.json").read_text(encoding="utf-8"))
    client = llm_mod.from_env()
    if a.mode in ("hybrid", "llm") and client is None:
        raise SystemExit("mode=%s 需要配置 ASKDATA_LLM_PROVIDER / ASKDATA_LLM_API_KEY / ASKDATA_LLM_MODEL" % a.mode)
    vectors = None
    if a.vectors == "on":
        from askdata.vector.embed import from_env as embedder_from_env
        from askdata.vector.index import build_index
        vectors = build_index(model, vi, embedder_from_env(), mode="memory")
        print("向量召回:", "开启" if vectors else "不可用 (未加载向量模型)")
    planner = Planner(model, vi, llm=client, mode=a.mode, vectors=vectors)
    cases, as_of = load_cases(a.set)

    rounds, details = [], []
    for rnd in range(1, a.repeat + 1):
        ok = 0
        for c in cases:
            t0 = time.monotonic()
            hist = [{"question": h, "plan": planner.run(h, as_of)["plan"]} for h in c.get("history", [])]
            try:
                out = planner.run(c["q"], as_of, hist)
                fails = check_plan(c["expect"], out["plan"], as_of) + [e["message"] for e in out["errors"]]
                # also: 同样可接受的其他结果 (如大模型把“感冒灵”直接对应到具体产品), 任一满足即通过
                if fails and not out["errors"] and any(not check_plan(alt, out["plan"], as_of) for alt in c.get("also", [])):
                    fails = []
            except Exception as e:  # noqa: BLE001
                out, fails = {"source": "error", "llm_calls": [], "plan": None}, [f"异常: {e}"]
            ms = int((time.monotonic() - t0) * 1000)
            ok += not fails
            details.append({"round": rnd, "code": c["code"], "question": c["q"], "passed": not fails, "fails": fails,
                            "source": out.get("source"), "ms": ms, "llm_calls": out.get("llm_calls", []),
                            "plan": out.get("plan")})
            print(f"[{rnd}] {'✓' if not fails else '✗'} {c['code']} {c['q']}  ({out.get('source')}, {ms} ms)"
                  + ("" if not fails else f"\n      {fails}"))
        rounds.append(ok)
        print(f"第 {rnd} 轮: {ok}/{len(cases)} 通过\n")

    calls = [x for d in details for x in d["llm_calls"]]
    summary = {"set": a.set, "mode": planner.mode, "model": getattr(client, "model", None), "cases": len(cases),
               "rounds": rounds, "all_passed_every_round": all(r == len(cases) for r in rounds),
               "llm_calls": len(calls),
               "llm_ms_p50": statistics.median([c["ms"] for c in calls]) if calls else None,
               "llm_ms_max": max([c["ms"] for c in calls]) if calls else None,
               "tokens_in": sum(c["in_tokens"] for c in calls), "tokens_out": sum(c["out_tokens"] for c in calls)}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if a.report:
        p = pathlib.Path(a.report)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"summary": summary, "details": details}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
