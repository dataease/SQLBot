"""Regression coverage for extra datasource parameters whose value contains '='."""

import ast
import urllib.parse
from pathlib import Path

import pytest
from fastapi import HTTPException

from apps.datasource.models.datasource import DatasourceConf

SOURCE = Path(__file__).parents[1] / "apps" / "db" / "db.py"


@pytest.fixture
def functions():
    """Load production functions without importing unrelated database drivers."""
    nodes = ast.parse(SOURCE.read_text(encoding="utf-8")).body
    selected = [
        node
        for node in nodes
        if isinstance(node, ast.FunctionDef)
        and node.name in {"get_extra_config", "checkParams"}
    ]
    namespace = {
        "DatasourceConf": DatasourceConf,
        "HTTPException": HTTPException,
        "List": list,
        "urllib": urllib,
    }
    exec(
        compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), "exec"),
        namespace,
    )
    return namespace


def test_extra_config_keeps_equals_sign_in_value(functions):
    conf = DatasourceConf(
        extraJdbc="init_command=SET query_timeout=600&charset=utf8mb4"
    )

    assert functions["get_extra_config"](conf) == {
        "init_command": "SET query_timeout=600",
        "charset": "utf8mb4",
    }


@pytest.mark.parametrize("extra", ["charset", "charset=", "=utf8mb4"])
def test_extra_config_rejects_malformed_param(functions, extra):
    with pytest.raises(Exception, match="is error"):
        functions["get_extra_config"](DatasourceConf(extraJdbc=extra))


def test_check_params_accepts_equals_sign_in_value(functions):
    functions["checkParams"]("init_command=SET query_timeout=600", ["local_infile"])


def test_check_params_rejects_illegal_key_with_equals_sign_in_value(functions):
    with pytest.raises(HTTPException) as error:
        functions["checkParams"]("local_infile=1=1", ["local_infile"])

    assert error.value.detail == "额外的数据库连接配置包含受限参数 local_infile，不支持该参数"
