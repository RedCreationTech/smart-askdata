"""契约测试: 与 Core (Clojure) 共用 contracts/ 下的样例, 两端结论必须一致。"""
import datetime as dt
import json

import pytest

from askdata.plan import timeutil
from askdata.plan.validate import PlanInvalid, parse_plan, validate
from conftest import ROOT

C = ROOT / "contracts"


def _load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def test_time_resolve_cases():
    for c in _load(C / "time/cases.json")["resolve"]:
        w = timeutil.resolve(c["range"], dt.date.fromisoformat(c["as_of"]))
        got = [w[0].isoformat(), w[1].isoformat()] if w else None
        assert got == c["expect"], c["note"]


def test_time_compare_cases():
    for c in _load(C / "time/cases.json")["compare"]:
        w = timeutil.compare_window(c["kind"], tuple(dt.date.fromisoformat(x) for x in c["window"]), c["range"])
        assert [w[0].isoformat(), w[1].isoformat()] == c["expect"], c


def test_acceptance_plans_are_valid(model):
    for code, raw in _load(C / "queryplan/acceptance_plans.valid.json")["plans"].items():
        assert validate(parse_plan(raw), model) == [], code


@pytest.mark.parametrize("path", sorted((C / "queryplan").glob("*.invalid.json")), ids=lambda p: p.name)
def test_invalid_plans_rejected(path, model):
    case = _load(path)
    try:
        errs = validate(parse_plan(case["plan"]), model)
    except PlanInvalid as e:
        errs = e.errors
    assert errs, path.name
    assert case["expect_code"] in {e.code for e in errs}, [e.to_dict() for e in errs]
