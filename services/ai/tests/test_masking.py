"""列级脱敏的取值规则。"""
from askdata import masking


def test_mask_value():
    assert masking.mask_value("13812345678") == "138****5678"
    assert masking.mask_value("张伟") == "张*"
    assert masking.mask_value("王") == "*"
    assert masking.mask_value("上海瑞达") == "上**达"
    assert masking.mask_value("苏州高新社区卫生服务中心") == "苏州********中心"
    assert masking.mask_value(12345) == "1***5"
    assert masking.mask_value(None) is None


def test_apply_only_touches_masked_columns():
    res = {"columns": [{"ref": "dim.customer_name"}, {"ref": "metric.sales_revenue"}],
           "rows": [["张伟", 100.0], [None, 50.0]]}
    out = masking.apply(res, [{"ref": "dim.customer_name", "mode": "mask"}, {"ref": "dim.other", "mode": "mask"}])
    assert out["rows"] == [["张*", 100.0], [None, 50.0]]
    assert out["columns"][0]["masked"] is True and "masked" not in out["columns"][1]
    assert masking.apply({"columns": [], "rows": []}, []) == {"columns": [], "rows": []}
