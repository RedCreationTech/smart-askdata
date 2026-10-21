"""Guard 单测 (07 §5): 各类危险/越权 SQL 必须全部拦截。"""
import pytest

from askdata.compiler import guard
from askdata.compiler.compile import compile_plan
from askdata.plan.models import Filter
from askdata.plan.validate import parse_plan
from conftest import AS_OF

REGION = [Filter(ref="dim.region", op="in", values=["华东大区"])]


@pytest.fixture
def erp_ctx(model):
    return guard.context_for(model, ["ds.sales_line", "ds.sales_target", "ds.sales_return"], REGION, 10000)


BAD = {
    "delete": "DELETE FROM sales_order",
    "drop": "DROP TABLE sales_order",
    "multi": "SELECT 1 FROM region AS region WHERE region.region_name IN ('华东大区') LIMIT 1; DELETE FROM sales_order",
    "insert_select": "INSERT INTO region SELECT * FROM region",
    "select_into": "SELECT * INTO backup FROM region LIMIT 1",
    "for_update": "SELECT region.region_name FROM region AS region WHERE region.region_name IN ('华东大区') LIMIT 1 FOR UPDATE",
    "foreign_table": "SELECT usename FROM pg_user LIMIT 1",
    "pg_sleep": "SELECT pg_sleep(10) FROM region AS region WHERE region.region_name IN ('华东大区') LIMIT 1",
    "no_limit": "SELECT region.region_name FROM region AS region WHERE region.region_name IN ('华东大区')",
    "huge_limit": "SELECT region.region_name FROM region AS region WHERE region.region_name IN ('华东大区') LIMIT 999999",
    "missing_injected": "SELECT SUM(l.amount_excl_tax) FROM sales_order_line AS l LIMIT 1",
    "injected_wrong_value": ("SELECT SUM(l.amount_excl_tax) FROM sales_order_line AS l JOIN sales_order AS o ON l.order_id = o.order_id "
                             "JOIN customer AS c ON o.customer_id = c.customer_id JOIN region AS r ON c.region_id = r.region_id "
                             "WHERE r.region_name IN ('华北大区') LIMIT 1"),
    "injected_or_bypass": ("SELECT SUM(l.amount_excl_tax) FROM sales_order_line AS l JOIN sales_order AS o ON l.order_id = o.order_id "
                           "JOIN customer AS c ON o.customer_id = c.customer_id JOIN region AS r ON c.region_id = r.region_id "
                           "WHERE r.region_name IN ('华东大区') OR 1 = 1 LIMIT 1"),
    "subquery_bypass": ("SELECT x FROM (SELECT SUM(amount_excl_tax) AS x FROM sales_order_line) AS t "
                        "JOIN region AS r ON 1 = 1 WHERE r.region_name IN ('华东大区') LIMIT 1"),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_bad_sql_blocked(name, erp_ctx):
    with pytest.raises(guard.GuardViolation):
        guard.check(BAD[name], "postgres", erp_ctx, {})


def test_compiled_sql_with_injection_passes(model, plans, erp_ctx):
    c = compile_plan(model, parse_plan(plans["N03"]), AS_OF, REGION)
    guard.check(c.sql, c.dialect, erp_ctx, c.params)


def test_compiled_sql_without_injection_is_blocked(model, plans, erp_ctx):
    c = compile_plan(model, parse_plan(plans["N03"]), AS_OF, [])
    with pytest.raises(guard.GuardViolation) as e:
        guard.check(c.sql, c.dialect, erp_ctx, c.params)
    assert e.value.rule == "injected_filter"


def test_yoy_every_cte_is_constrained(model, plans, erp_ctx):
    c = compile_plan(model, parse_plan(plans["Q04"]), AS_OF, REGION)
    guard.check(c.sql, c.dialect, erp_ctx, c.params)
    assert c.sql.count("region.region_name IN") == 2 * 2   # 用户过滤 + 注入过滤, 当前期与对比期


def test_injected_unreachable_fails_closed(model, plans):
    from askdata.compiler.compile import CompileError
    with pytest.raises(CompileError) as e:
        compile_plan(model, parse_plan(plans["Q14"]), AS_OF, REGION)
    assert e.value.code == "policy.unreachable"
