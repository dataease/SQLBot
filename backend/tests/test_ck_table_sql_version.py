"""ClickHouse table listing must survive a server version it cannot parse.

``get_version()`` returns ``''`` whenever the version query fails (limited
permissions, timeout, pool error), and the ClickHouse branch used to call
``int(db_version.split('.')[0])`` directly, so table listing raised ValueError
instead of falling back to the pre-22 query. Follow the other isolated tests
and load only the functions under test, so no driver stack is imported.
"""

import ast
import re
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[1] / "apps/db/db_sql.py"


def _load():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    wanted = {
        node.name for node in tree.body if isinstance(node, ast.FunctionDef)
    } & {"get_table_sql", "leading_version"}
    module = ast.Module(
        body=[node for node in tree.body if getattr(node, "name", None) in wanted],
        type_ignores=[],
    )
    namespace = {
        "re": re,
        # Same contract as common.utils.utils.equals_ignore_case.
        "equals_ignore_case": lambda value, *candidates: str(value or "").lower()
        in {str(candidate).lower() for candidate in candidates},
        "CoreDatasource": object,
        "DatasourceConf": object,
    }
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace


class _ClickHouseDatasource:
    type = "ck"


class _Conf:
    database = "default"
    dbSchema = ""


@pytest.mark.parametrize("version", ["", None, "v23.8", "unknown", "  "])
def test_unparsable_versions_fall_back_to_the_pre_22_query(version):
    namespace = _load()

    sql, param = namespace["get_table_sql"](_ClickHouseDatasource(), _Conf(), version)

    assert "'' as comment" in sql
    assert param == "default"


@pytest.mark.parametrize(
    ("version", "uses_comment_column"),
    [("22.8.1.2993", True), (" 23.3", True), ("21.8.1.1", False), ("9.9", False)],
)
def test_numeric_versions_still_choose_the_comment_column(version, uses_comment_column):
    namespace = _load()

    sql, _ = namespace["get_table_sql"](_ClickHouseDatasource(), _Conf(), version)

    assert ("'' as comment" not in sql) is uses_comment_column


def test_leading_version_reads_the_first_number_only():
    namespace = _load()

    leading_version = namespace["leading_version"]

    assert leading_version("23.8.1.2993") == 23
    assert leading_version("v23.8") == 0
    assert leading_version(None) == 0
    assert leading_version("") == 0