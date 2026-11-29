"""Hardening checks added before the public release: Host allowlist, CSV export, import caps."""

import csv
import io
import zipfile

import pytest
from httpx import ASGITransport, AsyncClient

from ogi.api.export import _csv_safe
from ogi.config import settings
from ogi.main import app


@pytest.fixture
async def client():
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        async with app.router.lifespan_context(app):
            yield c


async def test_unknown_host_header_is_rejected(client: AsyncClient):
    # A DNS-rebinding page reaches 127.0.0.1 with its own domain in the Host header.
    resp = await client.get("/health", headers={"Host": "attacker.example"})
    assert resp.status_code == 400
    ok = await client.get("/health", headers={"Host": "localhost:8000"})
    assert ok.status_code == 200


@pytest.mark.parametrize("value", ["=HYPERLINK(\"http://x\")", "+1", "-2+3", "@SUM(A1)", "\tx", "\rx"])
def test_csv_safe_neutralises_formulas(value: str):
    assert _csv_safe(value) == "'" + value


@pytest.mark.parametrize("value", ["plain", "jane@example.org", 3, None, ""])
def test_csv_safe_keeps_normal_values(value):
    assert _csv_safe(value) == value


async def test_csv_export_escapes_formula_values(client: AsyncClient):
    pid = (await client.post("/api/v1/projects", json={"name": "CsvInjection"})).json()["id"]
    await client.post(
        f"/api/v1/projects/{pid}/entities",
        json={"type": "Person", "value": "=cmd|' /C calc'!A0"},
    )
    resp = await client.get(f"/api/v1/projects/{pid}/export/csv")
    assert resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        rows = list(csv.DictReader(io.StringIO(zf.read("entities.csv").decode())))
    assert rows[0]["value"] == "'=cmd|' /C calc'!A0"


async def test_import_rejects_oversized_file(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "import_max_bytes", 100)
    pid = (await client.post("/api/v1/projects", json={"name": "BigImport"})).json()["id"]
    resp = await client.post(
        f"/api/v1/projects/{pid}/import/json",
        files={"file": ("big.json", b"{" + b" " * 200 + b"}", "application/json")},
    )
    assert resp.status_code == 413


async def test_mtgx_import_rejects_zip_bomb(client: AsyncClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "import_max_bytes", 10_000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Graphs/Graph1.graphml", b"<" + b"a" * 1_000_000)
    assert len(buf.getvalue()) < 10_000  # compressed archive fits under the cap
    pid = (await client.post("/api/v1/projects", json={"name": "ZipBomb"})).json()["id"]
    resp = await client.post(
        f"/api/v1/projects/{pid}/import/maltego",
        files={"file": ("bomb.mtgx", buf.getvalue(), "application/octet-stream")},
    )
    assert resp.status_code == 413
