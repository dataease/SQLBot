"""Regression tests for chat record formatting with malformed JSON fields."""

import ast
from dataclasses import asdict, dataclass
from pathlib import Path

import orjson
import pytest
import sqlparse


@dataclass
class _StubChatRecordResult:
    id: int = 1
    chat_id: int = 1
    sql_answer: str | None = None
    chart_answer: str | None = None
    analysis: str | None = None
    predict: str | None = None
    sql_reasoning_content: str | None = None
    chart_reasoning_content: str | None = None
    analysis_reasoning_content: str | None = None
    predict_reasoning_content: str | None = None
    data: str | None = None
    predict_data: str | None = None
    sql: str | None = None
    duration: float | None = None
    total_tokens: int | None = None

    def model_dump(self):
        return asdict(self)


@pytest.fixture(scope="module")
def format_record():
    # Follow the existing isolated tests without importing the chat/LLM stack.
    source = Path(__file__).resolve().parents[1] / "apps/chat/curd/chat.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    node = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "format_record"
    )
    namespace = {
        "ChatRecordResult": _StubChatRecordResult,
        "orjson": orjson,
        "sqlparse": sqlparse,
    }
    exec(
        compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"),
        namespace,
    )
    return namespace["format_record"]


@pytest.mark.parametrize(
    "field",
    ["sql_answer", "chart_answer", "analysis", "predict"],
)
def test_format_record_handles_malformed_braced_json(format_record, field):
    malformed = '{"reasoning_content": "truncated}'
    record = _StubChatRecordResult(**{field: malformed})

    result = format_record(record)

    assert result[field] == malformed


def test_format_record_parses_valid_json_fields(format_record):
    record = _StubChatRecordResult(
        sql_answer='{"reasoning_content": "sql thinking"}',
        chart_answer='{"reasoning_content": "chart thinking"}',
        analysis='{"reasoning_content": "analysis thinking", "content": "analysis body"}',
        predict='{"reasoning_content": "predict thinking", "content": "predict body"}',
    )

    result = format_record(record)

    assert result["sql_answer"] == "sql thinking"
    assert result["chart_answer"] == "chart thinking"
    assert result["analysis_thinking"] == "analysis thinking"
    assert result["analysis"] == "analysis body"
    assert result["predict"] == "predict thinking"
    assert result["predict_content"] == "predict body"
