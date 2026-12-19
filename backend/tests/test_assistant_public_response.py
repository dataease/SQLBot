"""Exercise both public handshake responses without a live database or signing keys."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, create_engine


@pytest.fixture
def public_app(monkeypatch, tmp_path):
    from common.core.config import settings

    monkeypatch.setattr(settings, "LOG_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "LOG_FORMAT", "%(message)s")
    from apps.system.api import assistant
    from common.core.deps import get_i18n, get_session
    from common.core.response_middleware import ResponseMiddleware

    model = assistant.AssistantModel
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    model.__table__.create(engine)
    with Session(engine) as session:
        session.add(model(id=17, type=4, name="fixture", domain="https://host.invalid",
                          configuration="{}", app_id="fixture", app_secret="test-only"))
        session.commit()

    def session_override():
        with Session(engine) as session:
            yield session

    async def lookup(session, assistant_id):
        return session.get(model, assistant_id)

    monkeypatch.setattr(assistant, "get_assistant_info", lookup)
    monkeypatch.setattr(assistant, "decrypt_embedded_sign", AsyncMock(return_value={
        "assistant_id": 17, "target": "https://host.invalid", "user_agent": "testclient",
        "sign_time": datetime.now(timezone.utc).isoformat(), "timezone": "UTC",
    }))
    monkeypatch.setattr(assistant, "create_access_token", lambda *args, **kwargs: "fixture-token")
    app = FastAPI()
    app.include_router(assistant.router)
    app.add_middleware(ResponseMiddleware)
    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_i18n] = lambda: lambda key, **kwargs: key
    try:
        yield app
    finally:
        engine.dispose()


@pytest.mark.parametrize("path", ["app/fixture", "info/17"])
def test_public_handshake_omits_secret(public_app, path):
    with TestClient(public_app) as client:
        response = client.get(f"/system/assistant/{path}", headers={
            "Origin": "https://host.invalid", "SQLBOT-EMBEDDED-SIGN": "fixture",
        })
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://host.invalid"
    data = response.json()["data"]
    assert (str(data["id"]), data["type"], data["configuration"]) == ("17", 4, "{}")
    if path.startswith("info/"):
        assert data["token"] == "fixture-token"
    fields = set(data)
    assert "app_secret" not in fields


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://other.invalid"}])
def test_public_app_rejects_invalid_origin(public_app, headers):
    with TestClient(public_app) as client, pytest.raises(RuntimeError, match="invalid_origin"):
        client.get("/system/assistant/app/fixture", headers=headers)
