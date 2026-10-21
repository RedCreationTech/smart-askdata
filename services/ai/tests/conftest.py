import datetime as dt
import json
import os
import pathlib

import pytest
import yaml

from askdata.compiler.execute import Connections
from askdata.semantic.model import SemanticModel

ROOT = pathlib.Path(__file__).resolve().parents[3]
AS_OF = dt.date(2026, 9, 23)

DEFAULT_DS = {
    "erp": {"type": "postgresql", "host": "localhost", "database": "demo_erp", "user": "postgres", "password": "pg"},
    "mes": {"type": "mysql", "host": "localhost", "database": "demo_mes", "user": "ro", "password": "ro"},
}


@pytest.fixture(scope="session")
def model() -> SemanticModel:
    return SemanticModel(json.loads((ROOT / "demo/semantic_model.json").read_text(encoding="utf-8")))


@pytest.fixture(scope="session")
def plans() -> dict:
    return json.loads((ROOT / "contracts/queryplan/acceptance_plans.valid.json").read_text(encoding="utf-8"))["plans"]


@pytest.fixture(scope="session")
def acceptance() -> dict:
    spec = yaml.safe_load((ROOT / "demo/acceptance.yaml").read_text(encoding="utf-8"))
    return {c["code"]: c for c in spec["cases"] + spec.get("guards", [])}


@pytest.fixture(scope="session")
def conns() -> Connections:
    cfg = json.loads(os.environ["ASKDATA_DATASOURCES"]) if "ASKDATA_DATASOURCES" in os.environ else DEFAULT_DS
    c = Connections(cfg)
    try:
        for code in cfg:
            c.connect(code, 5000).close()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Demo 数据库不可用: {e}")
    return c
