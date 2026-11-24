"""Optional shared-token protection for the local API.

OGI has no user accounts. If ``settings.api_token`` (env ``OGI_API_TOKEN``) is
non-empty, every ``/api/v1`` HTTP route requires either::

    Authorization: Bearer <token>
    X-API-Token: <token>

and the WebSocket endpoint requires ``?token=<token>``. When the setting is
empty no check is performed (trusted local machine).

Tokens are compared with :func:`hmac.compare_digest` to avoid timing leaks.
"""
from __future__ import annotations

import hmac

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from ogi.config import settings


def api_token_required() -> bool:
    return bool(settings.api_token)


def token_matches(candidate: str | None) -> bool:
    """Constant-time comparison against the configured token.

    Returns True when no token is configured.
    """
    expected = settings.api_token
    if not expected:
        return True
    if not candidate:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _extract_token(request: HTTPConnection) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header[:7].lower() == "bearer ":
        token = auth_header[7:].strip()
        if token:
            return token
    header_token = request.headers.get("X-API-Token", "").strip()
    return header_token or None


async def require_api_token(request: HTTPConnection) -> None:
    """Router-level dependency applied to every /api/v1 HTTP route.

    The WebSocket router is mounted without this dependency; it validates the
    ``token`` query parameter itself via :func:`token_matches`.
    """
    if not api_token_required():
        return
    if request.scope.get("type") != "http":
        return
    if not token_matches(_extract_token(request)):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid API token",
            headers={"WWW-Authenticate": "Bearer"},
        )
