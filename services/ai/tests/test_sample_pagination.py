"""预览只允许按稳定键分页，并保留空值和特殊字符。"""
from unittest.mock import MagicMock

import pytest

from askdata.compiler.execute import ExecutionError
from askdata.connectors.base import make_sql_sampler


@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
def test_sql_preview_uses_all_sort_keys_and_detects_more(dialect):
    conn = MagicMock()
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.description = [("id",), ("name",)]
    cursor.fetchall.return_value = [(2, "中文'\n"), (3, None), (4, "后一页")]
    out = make_sql_sampler(dialect, False)(conn, {}, None, "t", 2, offset=2, order_by=["id", "part"])
    assert out["rows"] == [[2, "中文'\n"], [3, None]]
    assert out["offset"] == 2 and out["has_more"] and out["pageable"]
    assert "ORDER BY" in out["sql"] and "OFFSET 2" in out["sql"]
    assert "id" in out["sql"] and "part" in out["sql"]


def test_sql_preview_without_unique_key_refuses_later_page():
    with pytest.raises(ExecutionError, match="没有可用主键"):
        make_sql_sampler("postgres", True)(MagicMock(), {}, "public", "t", 10, offset=10)
