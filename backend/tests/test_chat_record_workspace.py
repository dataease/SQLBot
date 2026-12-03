"""Offline workspace authorization checks on the real chat read routes."""

import json
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zipfile import ZipFile

import pytest
import sqlbot_xpack  # noqa: F401 -- initialize the released wheel before app routers
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import JSON, MetaData
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine
from starlette.exceptions import HTTPException

from apps.chat.api.chat import router
from apps.chat.curd import chat as chat_service
from apps.chat.models.chat_model import (
    Chat,
    ChatLog,
    ChatRecord,
    OperationEnum,
    TypeEnum,
)
from common.audit.schemas.logger_decorator import SystemLogger
from common.audit.schemas.request_context import RequestContextMiddlewareCommon
from common.core.db import get_session
from common.core.response_middleware import exception_handler

OWNER, OTHER_USER = 10, 11
WORKSPACE, OTHER_WORKSPACE = 100, 200
CHAT, OTHER_CHAT, MISSING_CHAT = 1000, 1001, 1002
RECORD, OTHER_RECORD, ORPHAN_RECORD, MISSING_RECORD = 2000, 2001, 2002, 2003
ROUTES = ("data", "data_live", "predict_data", "log", "usage", "export")
CREATED = datetime(2026, 1, 1)
RESULT = {"fields": ["value"], "data": [{"value": "saved-result"}]}
PREDICTION = [{"value": "prediction-result"}]
LOG_MESSAGE = "record-log-message"
LIVE_RESULT = {"data": [{"value": "live-result"}]}
ACCESS_DENIED = "Access denied or resource not found!"


@pytest.fixture
def chat_app(monkeypatch):
    database = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    meta = MetaData()
    for model in (Chat, ChatRecord, ChatLog):
        # Adapt PostgreSQL JSONB only in the temporary database schema.
        table = model.__table__.to_metadata(meta)
        if model is ChatLog:
            table.c.messages.type = JSON()
            table.c.token_usage.type = JSON()
        table.create(database)
    with Session(database) as session:
        for chat_id, workspace_id in ((CHAT, WORKSPACE), (OTHER_CHAT, OTHER_WORKSPACE)):
            session.add(
                Chat(
                    id=chat_id,
                    oid=workspace_id,
                    create_by=OWNER,
                    create_time=CREATED,
                    brief="test-chat",
                    engine_type="test",
                )
            )
        for record_id, chat_id in (
            (RECORD, CHAT),
            (OTHER_RECORD, OTHER_CHAT),
            (ORPHAN_RECORD, MISSING_CHAT),
        ):
            session.add(
                ChatRecord(
                    id=record_id,
                    chat_id=chat_id,
                    create_by=OWNER,
                    create_time=CREATED,
                    question="test-question",
                    data=json.dumps(RESULT),
                    predict_data=json.dumps(PREDICTION),
                    chart=json.dumps(
                        {"columns": [{"name": "value", "value": "value"}]}
                    ),
                )
            )
            session.add(
                ChatLog(
                    id=record_id,
                    pid=record_id,
                    type=TypeEnum.CHAT,
                    operate=OperationEnum.GENERATE_SQL,
                    start_time=CREATED,
                    finish_time=CREATED,
                    messages=[{"content": LOG_MESSAGE}],
                    token_usage={"total_tokens": 3},
                )
            )
        session.commit()

    live_query = Mock(return_value=LIVE_RESULT)
    monkeypatch.setattr(chat_service, "get_chart_data_ds", live_query)
    monkeypatch.setattr(SystemLogger, "create_log_record", AsyncMock())

    app = FastAPI()
    app.include_router(router)
    app.add_middleware(RequestContextMiddlewareCommon)
    app.add_exception_handler(HTTPException, exception_handler.http_exception_handler)
    app.add_exception_handler(Exception, exception_handler.global_exception_handler)

    @app.middleware("http")
    async def identify(request, call_next):
        request.state.current_user = SimpleNamespace(
            id=int(request.headers.get("test-user", OWNER)),
            oid=int(request.headers.get("test-workspace", WORKSPACE)),
            language="en",
        )
        return await call_next(request)

    def sessions():
        with Session(database) as session:
            yield session

    app.dependency_overrides[get_session] = sessions
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, live_query
    finally:
        database.dispose()


def record_path(route, record_id):
    suffix = "excel/export/0" if route == "export" else route
    return f"/chat/record/{record_id}/{suffix}"


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    ("record_id", "user"),
    [
        (OTHER_RECORD, OWNER),
        (RECORD, OTHER_USER),
        (MISSING_RECORD, OWNER),
        (ORPHAN_RECORD, OWNER),
    ],
    ids=["other-workspace", "other-user", "missing-record", "missing-parent"],
)
def test_record_read_denies_outside_access_scope(chat_app, route, record_id, user):
    client, live_query = chat_app
    response = client.get(
        record_path(route, record_id), headers={"test-user": str(user)}
    )

    if route == "data":
        assert response.status_code == 200
        assert response.json() == {"fields": [], "fields_info": None, "data": []}
    elif route == "predict_data":
        assert response.status_code == 200
        assert response.json() == []
    else:
        assert response.status_code == 500, response.text
        assert response.json() == ACCESS_DENIED
    live_query.assert_not_called()


@pytest.mark.parametrize("route", ROUTES)
def test_owner_can_read_record_in_active_workspace(chat_app, route):
    client, live_query = chat_app
    response = client.get(
        record_path(route, OTHER_RECORD),
        headers={"test-workspace": str(OTHER_WORKSPACE)},
    )

    assert response.status_code == 200, response.text
    if route == "export":
        assert response.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        with ZipFile(BytesIO(response.content)) as workbook:
            assert b"saved-result" in workbook.read("xl/sharedStrings.xml")
    elif route == "data":
        assert response.json() == {**RESULT, "fields_info": None}
    elif route == "data_live":
        assert response.json()["data"] == LIVE_RESULT["data"]
    elif route == "predict_data":
        assert response.json() == PREDICTION
    elif route == "log":
        assert response.json()["steps"][0]["message"] == [{"content": LOG_MESSAGE}]
    else:
        assert response.json()["total_tokens"] == 3
        assert response.json()["steps"] == []
    assert live_query.call_count == int(route == "data_live")


@pytest.mark.parametrize("suffix", ["", "/with_data"])
def test_chat_details_use_active_workspace(chat_app, suffix):
    client, _live_query = chat_app
    path = f"/chat/{OTHER_CHAT}{suffix}"

    response = client.get(path)
    assert response.status_code == 500, response.text
    assert response.json() == f"Chat with id {OTHER_CHAT} not found"

    headers = {"test-workspace": str(OTHER_WORKSPACE)}
    response = client.get(path, headers={**headers, "test-user": str(OTHER_USER)})
    assert response.status_code == 500, response.text
    assert response.json() == f"Chat with id {OTHER_CHAT} not Owned by the current user"

    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["records"][0]["id"] == OTHER_RECORD
    if suffix:
        assert response.json()["records"][0]["data"]["data"] == RESULT["data"]
