"""Tests for MCP chart image URL construction in request_picture."""

import ast
import json
import os
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def _load_request_picture(server_image_host: str, post_mock: Mock):
    source = Path(__file__).resolve().parents[1] / "apps/chat/task/llm.py"
    functions = [
        node
        for node in ast.parse(source.read_text(encoding="utf-8")).body
        if isinstance(node, ast.FunctionDef) and node.name == "request_picture"
    ]
    assert functions, "request_picture not found in apps/chat/task/llm.py"
    namespace = {
        "os": os,
        "urllib": urllib,
        "orjson": SimpleNamespace(
            dumps=lambda value: json.dumps(value).encode("utf-8")
        ),
        "requests": SimpleNamespace(post=post_mock),
        "settings": SimpleNamespace(
            MCP_IMAGE_PATH="/opt/sqlbot/images",
            MCP_IMAGE_HOST="http://localhost:3000",
            SERVER_IMAGE_TIMEOUT=10,
            SERVER_IMAGE_HOST=server_image_host,
        ),
    }
    exec(
        compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"),
        namespace,
    )
    return namespace["request_picture"]


@pytest.mark.parametrize(
    ("server_image_host", "expected_url"),
    [
        (
            "http://192.168.1.10:8000/images",
            "http://192.168.1.10:8000/images/c_12_r_34.png",
        ),
        (
            "http://192.168.1.10:8000/images/",
            "http://192.168.1.10:8000/images/c_12_r_34.png",
        ),
        (
            "https://example.com/sqlbot/images",
            "https://example.com/sqlbot/images/c_12_r_34.png",
        ),
        (
            "http://192.168.1.10:8000",
            "http://192.168.1.10:8000/c_12_r_34.png",
        ),
        (
            "http://192.168.1.10:8000/images//",
            "http://192.168.1.10:8000/images/c_12_r_34.png",
        ),
    ],
)
def test_request_picture_preserves_server_image_host_path_prefix(
    server_image_host, expected_url
):
    post_mock = Mock()
    request_picture = _load_request_picture(server_image_host, post_mock)

    request_path, error = request_picture(
        chat_id=12,
        record_id=34,
        chart={"type": "bar", "columns": []},
        data={"data": []},
    )

    assert error is None
    assert request_path == expected_url
    post_mock.assert_called_once()
