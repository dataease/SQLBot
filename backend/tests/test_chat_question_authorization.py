"""Offline authorization checks with real question routes and SQLite storage."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import sqlbot_xpack  # noqa: F401 -- initialize the released wheel before app routers
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Integer, MetaData
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine, select
from starlette.exceptions import HTTPException

from apps.chat.api import chat as chat_api
from apps.chat.models.chat_model import Chat, ChatRecord
from apps.mcp import mcp
from apps.system.models.system_model import UserWsModel, WorkspaceModel
from apps.system.schemas.permission import RequestContextMiddleware
from common.core.db import get_session
from common.core.response_middleware import exception_handler

OWNER = 10
MEMBER = 11
WORKSPACE_ADMIN = 12
SYSTEM_ADMIN = 1
WORKSPACE = 100
OTHER_WORKSPACE = 200
CHAT = 1000
OTHER_CHAT = 2000
ORIGINAL_RECORD = 3000
ACCESS_DENIED = "Access denied or resource not found!"


@pytest.fixture
def question_app(monkeypatch):
    database = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    for model in (Chat, WorkspaceModel, UserWsModel):
        model.__table__.create(database)
    # SQLite only auto-generates primary keys declared as INTEGER. Keep the
    # SQLModel mapping intact and adapt only the temporary table's DDL.
    record_table = ChatRecord.__table__.to_metadata(MetaData())
    record_table.c.id.type = Integer()
    record_table.create(database)
    with Session(database) as session:
        session.add_all(
            [
                WorkspaceModel(id=WORKSPACE, name="Primary"),
                WorkspaceModel(id=OTHER_WORKSPACE, name="Secondary"),
                UserWsModel(uid=OWNER, oid=WORKSPACE),
                UserWsModel(uid=OWNER, oid=OTHER_WORKSPACE),
                UserWsModel(uid=MEMBER, oid=WORKSPACE),
                UserWsModel(uid=WORKSPACE_ADMIN, oid=WORKSPACE, weight=1),
                Chat(id=CHAT, oid=WORKSPACE, create_by=OWNER, engine_type="test"),
                Chat(
                    id=OTHER_CHAT,
                    oid=OTHER_WORKSPACE,
                    create_by=OWNER,
                    engine_type="test",
                ),
                ChatRecord(
                    id=ORIGINAL_RECORD,
                    chat_id=CHAT,
                    create_by=OWNER,
                    first_chat=False,
                    question="original question",
                ),
            ]
        )
        session.commit()

    def identity(user_id):
        return SimpleNamespace(
            id=user_id,
            oid=WORKSPACE,
            language="en",
            isAdmin=user_id == SYSTEM_ADMIN,
            weight=int(user_id == WORKSPACE_ADMIN),
        )

    # Isolate credentials and the provider/task boundary. Keep real workspace
    # lookups, routing, command handling and LLMService.init_record persistence.
    monkeypatch.setattr(mcp, "get_user", lambda _session, token: identity(int(token)))
    monkeypatch.setattr("apps.system.schemas.permission.engine", database)

    async def create_service(_session, user, question, _assistant, **_kwargs):
        service = object.__new__(chat_api.LLMService)
        service.current_user = user
        service.chat_question = question
        return service

    def run_task(service, *, stream, **_kwargs):
        service.test_stream = stream

    def await_result(service):
        result = {"success": True}
        yield f"data:{json.dumps(result)}\n\n" if service.test_stream else result

    create = AsyncMock(side_effect=create_service)
    monkeypatch.setattr(chat_api.LLMService, "create", create)
    monkeypatch.setattr(chat_api.LLMService, "run_task_async", run_task)
    monkeypatch.setattr(chat_api.LLMService, "await_result", await_result)

    app = FastAPI()
    app.include_router(chat_api.router, prefix="/api/v1")
    app.include_router(mcp.router, prefix="/api/v1")
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(HTTPException, exception_handler.http_exception_handler)
    app.add_exception_handler(Exception, exception_handler.global_exception_handler)

    @app.middleware("http")
    async def identify(request, call_next):
        request.state.current_user = identity(int(request.headers["test-user"]))
        return await call_next(request)

    def sessions():
        with Session(database) as session:
            yield session
            session.commit()

    app.dependency_overrides[get_session] = sessions
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            yield client, database, create
    finally:
        database.dispose()


def ask(client, entrypoint, user_id, chat_id, question):
    payload = {"chat_id": chat_id, "question": question}
    if entrypoint == "mcp/mcp_question":
        payload.update(token=str(user_id), lang="en", stream=False, return_img=False)
    return client.post(
        f"/api/v1/{entrypoint}", json=payload, headers={"test-user": str(user_id)}
    )


def records(database):
    with Session(database) as session:
        return session.exec(select(ChatRecord).order_by(ChatRecord.id)).all()


@pytest.mark.parametrize("entrypoint", ["chat/question", "chat/generate_sql", "mcp/mcp_question"])
@pytest.mark.parametrize(
    ("user_id", "question"),
    [
        (MEMBER, "test question"),
        (MEMBER, "/regenerate"),
        (WORKSPACE_ADMIN, "test question"),
        (SYSTEM_ADMIN, "test question"),
    ],
)
def test_non_owner_is_denied_before_processing(
    question_app, monkeypatch, entrypoint, user_id, question
):
    client, database, create = question_app
    parse = Mock(side_effect=AssertionError("Unauthorized questions must stop here"))
    monkeypatch.setattr(chat_api, "parse_quick_command", parse)

    response = ask(client, entrypoint, user_id, CHAT, question)

    assert response.status_code == 403, response.text
    assert response.json() == ACCESS_DENIED
    parse.assert_not_called()
    create.assert_not_called()
    assert [(record.id, record.question) for record in records(database)] == [
        (ORIGINAL_RECORD, "original question")
    ]


@pytest.mark.parametrize(
    ("entrypoint", "user_id", "expected_error"),
    [
        ("chat/question", OWNER, ACCESS_DENIED),
        ("chat/generate_sql", OWNER, ACCESS_DENIED),
        (
            "mcp/mcp_question",
            MEMBER,
            "The current user is not in the selected workspace",
        ),
    ],
)
def test_existing_workspace_checks_still_reject(
    question_app, monkeypatch, entrypoint, user_id, expected_error
):
    client, database, create = question_app
    parse = Mock(side_effect=AssertionError("Unauthorized questions must stop here"))
    monkeypatch.setattr(chat_api, "parse_quick_command", parse)

    response = ask(client, entrypoint, user_id, OTHER_CHAT, "test question")

    assert response.is_error, response.text
    assert response.json() == expected_error
    parse.assert_not_called()
    create.assert_not_called()
    assert [record.id for record in records(database)] == [ORIGINAL_RECORD]


@pytest.mark.parametrize("question", ["sales by month", "/analysis", "/predict"])
def test_generate_sql_stops_at_sql_for_all_questions(question_app, monkeypatch, question):
    """Verify the SQL-only route with a test client, patched task and sample question."""
    client, _, create = question_app
    run = Mock()
    monkeypatch.setattr(chat_api.LLMService, "run_task_async", run)
    result = {"success": True, "record_id": 42, "sql": "SELECT id FROM sales"}
    monkeypatch.setattr(chat_api.LLMService, "await_result", lambda self: iter([result]))

    response = ask(client, "chat/generate_sql", OWNER, CHAT, question)

    assert response.status_code == 200, response.text
    assert response.json() == result
    assert create.call_args.kwargs["embedding"] is True
    run.assert_called_once_with(
        in_chat=False, stream=False, finish_step=chat_api.ChatFinishStep.GENERATE_SQL, return_img=True
    )


@pytest.mark.parametrize(
    ("entrypoint", "chat_id", "question", "expected_question", "regenerated_id"),
    [
        ("chat/question", CHAT, "follow-up", "follow-up", None),
        ("chat/question", CHAT, "/regenerate", "original question", ORIGINAL_RECORD),
        ("mcp/mcp_question", CHAT, "follow-up", "follow-up", None),
        ("mcp/mcp_question", OTHER_CHAT, "follow-up", "follow-up", None),
    ],
)
def test_owner_can_continue_question_flow(
    question_app, entrypoint, chat_id, question, expected_question, regenerated_id
):
    client, database, create = question_app

    response = ask(client, entrypoint, OWNER, chat_id, question)

    assert response.status_code == 200, response.text
    if entrypoint == "chat/question":
        assert json.loads(response.text.removeprefix("data:")) == {"success": True}
    else:
        assert response.json() == {"success": True}
    create.assert_awaited_once()
    assert create.call_args.args[1].oid == (
        OTHER_WORKSPACE if chat_id == OTHER_CHAT else WORKSPACE
    )
    _, record = records(database)
    assert (record.chat_id, record.create_by, record.question) == (
        chat_id,
        OWNER,
        expected_question,
    )
    assert record.regenerate_record_id == regenerated_id


@pytest.mark.parametrize("stream", [True, False])
def test_mcp_markdown_download(question_app, monkeypatch, stream):
    from apps.mcp import download

    client, database, create = question_app
    client.app.include_router(mcp.download_router)
    user = mcp.UserModel(id=OWNER, oid=WORKSPACE, status=1)
    monkeypatch.setattr(mcp, "get_db_user", lambda **kwargs: user)
    monkeypatch.setattr(download.settings, "SERVER_IMAGE_HOST", "https://example.invalid/images/")
    rows = [{"id": 1, "value": "中|<tag>\n" + "x" * download.MAX_BYTES},
            {"id": 2, "value": "last"}]
    with Session(database) as session:
        record = session.get(ChatRecord, ORIGINAL_RECORD)
        record.data = json.dumps({"data": rows})
        record.finish = True
        session.commit()

    image = "https://example.invalid/images/plot.png"
    payload = {"success": True, "record_id": ORIGINAL_RECORD, "data": {"data": rows}, "image_url": image}
    chunks = [rows[0]["value"], f"![bar]({image})"] if stream else [payload]
    result = download.tool_result(chunks, stream, OWNER, ORIGINAL_RECORD, len(rows))
    text = result if stream else json.dumps(result, indent=2, ensure_ascii=False)
    assert download.fits(text)
    if stream:
        assert download.oversized_table([list(rows[0].values())])
        assert download.tool_result([None, chunks[-1]], True, OWNER, ORIGINAL_RECORD, 2).startswith("Record ID:")
    assert image in text
    url = result.split("](")[1].split(")")[0] if stream else result["download_url"]
    assert url.startswith("https://example.invalid/results/")
    assert "x" * 100 not in text
    headers = {"test-user": str(OWNER)}
    response = client.get(url, headers=headers)
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert response.text.startswith("| id | value |\n| --- | --- |\n| 1 | 中\\|&lt;tag&gt;<br>")
    assert response.text.count("x") == download.MAX_BYTES
    assert response.text.endswith("| 2 | last |\n")
    assert client.get(url.replace(f"uid={OWNER}", f"uid={MEMBER}"), headers=headers).status_code == 403
    assert client.get(url.replace(f"/{ORIGINAL_RECORD}.md", "/999.md"), headers=headers).status_code == 403
    user.status = 0
    assert client.get(url, headers=headers).status_code == 403
    user.status = 1
    assert client.get(url, headers={**headers, "Authorization": f"Bearer {MEMBER}"}).status_code == 403
    assert client.get(url + "0", headers=headers).status_code == 403
    with Session(database) as session:
        session.get(Chat, CHAT).oid = 999
        session.commit()
    assert client.get(url, headers=headers).status_code == 404
    monkeypatch.setattr(download, "LINK_SECONDS", -1)
    assert client.get(download.download_url(OWNER, ORIGINAL_RECORD), headers=headers).status_code == 403
    create.assert_not_called()


@pytest.mark.parametrize("stream", [True, False])
def test_mcp_small_response_preserves_format(stream):
    from apps.mcp.download import tool_result

    payload = {"success": True, "data": {"data": [{"value": "小结果"}]}}
    chunks = ["header\n", "小结果"] if stream else [payload]
    assert tool_result(chunks, stream, OWNER, ORIGINAL_RECORD, 1) == ("header\n小结果" if stream else payload)


@pytest.mark.parametrize("suffix", ["images/", "images", ""])
def test_mcp_download_uses_service_base_url(monkeypatch, suffix):
    from apps.mcp import download

    monkeypatch.setattr(download.settings, "SERVER_IMAGE_HOST", f"https://example.invalid/proxy/{suffix}")
    url = download.download_url(OWNER, ORIGINAL_RECORD)
    assert url.startswith(f"https://example.invalid/proxy/results/{ORIGINAL_RECORD}.md?")
