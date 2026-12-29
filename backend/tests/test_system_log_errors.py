"""system_log must not hide the error of the call it audits."""

import ast
import asyncio
import functools
import inspect
import time
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Dict, Union
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

SOURCE = (
    Path(__file__).resolve().parents[1] / "common/audit/schemas/logger_decorator.py"
)


class Status(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"


class LogConfig(SimpleNamespace):
    def __init__(self, **overrides):
        super().__init__(
            **{
                "operation_type": "create",
                "resource_id_expr": None,
                "result_id_expr": None,
                "remark_expr": None,
                "save_on_success_only": False,
                "ignore_errors": False,
                **overrides,
            }
        )


def load_system_log(create_log_record):
    node = next(
        n
        for n in ast.parse(SOURCE.read_text(encoding="utf-8")).body
        if getattr(n, "name", None) == "system_log"
    )
    operations = ("LOGIN", "DELETE", "CREATE_OR_UPDATE", "UPDATE", "CREATE")
    namespace = {
        "Callable": Callable,
        "Dict": Dict,
        "HTTPException": HTTPException,
        "LogConfig": LogConfig,
        "OperationStatus": Status,
        "OperationType": SimpleNamespace(**{name: name.lower() for name in operations}),
        "RequestContext": SimpleNamespace(get_request=lambda: None),
        "SystemLogger": SimpleNamespace(create_log_record=create_log_record),
        "Union": Union,
        "functools": functools,
        "inspect": inspect,
        "time": time,
    }
    module = ast.Module(body=[node], type_ignores=[])
    exec(compile(module, str(SOURCE), "exec"), namespace)
    return namespace["system_log"]


def call(func):
    async def run():
        try:
            result = func()
            return await result if inspect.isawaitable(result) else result
        finally:
            # The sync wrapper writes its log from a task on the running loop.
            await asyncio.sleep(0)

    return asyncio.run(run())


def endpoint(is_async, error=None):
    def sync_endpoint():
        if error:
            raise error
        return "ok"

    async def async_endpoint():
        return sync_endpoint()

    return async_endpoint if is_async else sync_endpoint


@pytest.mark.parametrize("is_async", [True, False])
@pytest.mark.parametrize("success_only, logged", [(True, 0), (False, 1)])
def test_errors_reach_the_caller(is_async, success_only, logged):
    create_log_record = AsyncMock()
    decorator = load_system_log(create_log_record)(
        LogConfig(save_on_success_only=success_only)
    )
    error = HTTPException(status_code=400, detail="Incorrect account or password")

    with pytest.raises(HTTPException) as raised:
        call(decorator(endpoint(is_async, error)))

    assert raised.value is error
    assert create_log_record.await_count == logged


@pytest.mark.parametrize("is_async", [True, False])
def test_success_is_still_logged(is_async):
    create_log_record = AsyncMock()
    decorator = load_system_log(create_log_record)(LogConfig(save_on_success_only=True))

    assert call(decorator(endpoint(is_async))) == "ok"
    assert create_log_record.await_count == 1
