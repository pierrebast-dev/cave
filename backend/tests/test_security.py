"""Optional API token protection and API key encryption."""
import os

os.environ["OGI_DB_PATH"] = ":memory:"
os.environ["OGI_USE_SQLITE"] = "true"

import base64

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.websockets import WebSocketDisconnect

from ogi.api.security import token_matches
from ogi.config import settings
from ogi.main import app
from ogi.store import api_key_store as api_key_store_module
from ogi.store.api_key_store import ApiKeyStore

TOKEN = "test-token-123"


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


# ---------------------------------------------------------------------------
# API token
# ---------------------------------------------------------------------------


async def test_no_token_configured_allows_requests(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_token", "")
    resp = await client.get("/api/v1/projects")
    assert resp.status_code == 200
    caps = await client.get("/api/v1/settings/capabilities")
    assert caps.json()["api_token_required"] is False


async def test_token_required_rejects_missing_and_wrong_token(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "api_token", TOKEN)

    missing = await client.get("/api/v1/projects")
    assert missing.status_code == 401
    assert missing.json()["error"]["code"] == "HTTP_401"

    wrong = await client.get("/api/v1/projects", headers={"Authorization": "Bearer nope"})
    assert wrong.status_code == 401

    wrong_header = await client.get("/api/v1/projects", headers={"X-API-Token": "nope"})
    assert wrong_header.status_code == 401


async def test_token_required_accepts_bearer_and_x_api_token(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(settings, "api_token", TOKEN)

    bearer = await client.get("/api/v1/projects", headers={"Authorization": f"Bearer {TOKEN}"})
    assert bearer.status_code == 200

    header = await client.post(
        "/api/v1/projects", json={"name": "tok"}, headers={"X-API-Token": TOKEN}
    )
    assert header.status_code == 201

    caps = await client.get("/api/v1/settings/capabilities", headers={"X-API-Token": TOKEN})
    assert caps.json()["api_token_required"] is True


async def test_health_is_never_token_protected(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_token", TOKEN)
    resp = await client.get("/health")
    assert resp.status_code == 200


def test_token_matches_constant_time_helper(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_token", "")
    assert token_matches(None) is True
    monkeypatch.setattr(settings, "api_token", TOKEN)
    assert token_matches(TOKEN) is True
    assert token_matches(TOKEN + "x") is False
    assert token_matches("") is False
    assert token_matches(None) is False


def test_websocket_requires_token_query_param_when_configured(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_token", TOKEN)
    with TestClient(app) as sync_client:
        project = sync_client.post(
            "/api/v1/projects", json={"name": "ws-token"}, headers={"X-API-Token": TOKEN}
        ).json()

        with pytest.raises(WebSocketDisconnect) as exc:
            with sync_client.websocket_connect(f"/api/v1/ws/transforms/{project['id']}") as ws:
                ws.receive_text()
        assert exc.value.code == 4001

        with sync_client.websocket_connect(
            f"/api/v1/ws/transforms/{project['id']}?token={TOKEN}"
        ) as ws:
            ws.send_text('{"type": "ping"}')
            assert ws.receive_json() == {"type": "pong"}


def test_websocket_open_without_token_when_unset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_token", "")
    with TestClient(app) as sync_client:
        project = sync_client.post("/api/v1/projects", json={"name": "ws-open"}).json()
        with sync_client.websocket_connect(f"/api/v1/ws/transforms/{project['id']}") as ws:
            ws.send_text('{"type": "ping"}')
            assert ws.receive_json() == {"type": "pong"}


# ---------------------------------------------------------------------------
# API key encryption
# ---------------------------------------------------------------------------


def test_api_key_store_encrypts_and_decrypts_v1(monkeypatch: pytest.MonkeyPatch):
    key = "k0f97udxEhQ4duzTQESsQNmjUG74U7SMiFd7LrD0WBE="
    monkeypatch.setattr(settings, "api_key_encryption_key", key)

    store = ApiKeyStore(session=None)  # type: ignore[arg-type]
    encrypted = store._encrypt("secret-value")
    assert encrypted.startswith("v1:")
    assert encrypted != "secret-value"
    assert store._decrypt(encrypted) == "secret-value"


def test_api_key_store_rejects_legacy_base64(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_key_encryption_key", "k0f97udxEhQ4duzTQESsQNmjUG74U7SMiFd7LrD0WBE=")
    store = ApiKeyStore(session=None)  # type: ignore[arg-type]
    legacy = base64.b64encode(b"legacy-secret").decode()
    with pytest.raises(ValueError):
        store._decrypt(legacy)


def test_encryption_key_is_generated_once_and_persisted(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "api_key_encryption_key", None)
    monkeypatch.setattr(settings, "use_sqlite", True)
    monkeypatch.setattr(settings, "database_path", str(tmp_path / "ogi.db"))

    first = api_key_store_module.load_or_create_encryption_key()
    key_file = tmp_path / api_key_store_module.SECRET_KEY_FILENAME
    assert key_file.exists()
    assert key_file.read_text(encoding="utf-8").strip() == first
    assert api_key_store_module.load_or_create_encryption_key() == first

    store = ApiKeyStore(session=None)  # type: ignore[arg-type]
    assert store._decrypt(store._encrypt("abc")) == "abc"
