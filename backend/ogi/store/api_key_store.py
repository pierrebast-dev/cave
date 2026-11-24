"""Encrypted API key storage for per-user transform credentials."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ogi.config import settings
from ogi.models.api_key import ApiKey


logger = logging.getLogger(__name__)

SECRET_KEY_FILENAME = ".ogi_secret_key"


def normalize_service_name(service_name: str) -> str:
    return service_name.strip().lower()


def _secret_key_path() -> Path:
    """Location of the auto-generated Fernet key: next to the SQLite DB file.

    For in-memory SQLite or PostgreSQL there is no DB file, so the key lives in
    the working directory instead.
    """
    if settings.use_sqlite and settings.database_path != ":memory:":
        return settings.abs_database_path.parent / SECRET_KEY_FILENAME
    return Path.cwd() / SECRET_KEY_FILENAME


def load_or_create_encryption_key() -> str:
    """Return the Fernet key used to encrypt stored API keys.

    Zero-config behaviour: when ``OGI_API_KEY_ENCRYPTION_KEY`` is unset, a key
    is generated on first use and persisted to ``<db dir>/.ogi_secret_key``
    (permissions restricted to the owner where the OS supports it). Losing
    that file makes previously stored API keys unreadable, so back it up with
    the database.
    """
    if settings.api_key_encryption_key:
        return settings.api_key_encryption_key

    path = _secret_key_path()
    if path.exists():
        return path.read_text(encoding="utf-8").strip()

    key = Fernet.generate_key().decode()
    path.parent.mkdir(parents=True, exist_ok=True)
    # O_EXCL: if another process created it concurrently, use theirs.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_text(encoding="utf-8").strip()
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key)
    try:
        os.chmod(path, 0o600)  # best effort (no-op semantics on Windows)
    except OSError:
        pass
    logger.info("Generated API key encryption key at %s", path)
    return key


class ApiKeyStore:
    """CRUD for per-user API keys (service_name → encrypted_key)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self._fernet: Fernet | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def list_services(self, user_id: UUID) -> list[str]:
        """Return service names for which the user has stored keys."""
        stmt = select(ApiKey.service_name).where(ApiKey.user_id == user_id).order_by(ApiKey.service_name)
        result = await self.session.execute(stmt)
        return sorted({name for raw in result.scalars().all() if (name := normalize_service_name(raw))})

    async def get_key(self, user_id: UUID, service_name: str) -> str | None:
        """Return decrypted key or None."""
        normalized = normalize_service_name(service_name)
        if not normalized:
            return None
        stmt = select(ApiKey.encrypted_key).where(
            ApiKey.user_id == user_id,
            func.lower(func.trim(ApiKey.service_name)) == normalized,
        )
        result = await self.session.execute(stmt)
        encrypted = result.scalars().first()
        
        if not encrypted:
            return None
        return self._decrypt(encrypted)

    async def set_key(self, user_id: UUID, service_name: str, key: str) -> None:
        """Store or update an API key."""
        normalized = normalize_service_name(service_name)
        if not normalized:
            raise ValueError("Service name is required")

        stmt = select(ApiKey).where(
            ApiKey.user_id == user_id,
            func.lower(func.trim(ApiKey.service_name)) == normalized,
        )
        result = await self.session.execute(stmt)
        entries = list(result.scalars().all())
        
        encrypted = self._encrypt(key)
        
        if entries:
            entry = entries[0]
            entry.service_name = normalized
            entry.encrypted_key = encrypted
            for duplicate in entries[1:]:
                await self.session.delete(duplicate)
        else:
            entry = ApiKey(user_id=user_id, service_name=normalized, encrypted_key=encrypted)
            
        self.session.add(entry)
        await self.session.commit()

    async def delete_key(self, user_id: UUID, service_name: str) -> bool:
        """Remove an API key. Returns True if one was deleted."""
        normalized = normalize_service_name(service_name)
        if not normalized:
            return False
        stmt = select(ApiKey).where(
            ApiKey.user_id == user_id,
            func.lower(func.trim(ApiKey.service_name)) == normalized,
        )
        result = await self.session.execute(stmt)
        entries = list(result.scalars().all())
        
        if entries:
            for entry in entries:
                await self.session.delete(entry)
            await self.session.commit()
            return True
        return False

    # ------------------------------------------------------------------
    # Encryption helpers
    # ------------------------------------------------------------------

    def _get_fernet(self) -> Fernet:
        if self._fernet is not None:
            return self._fernet

        self._fernet = Fernet(load_or_create_encryption_key().encode())
        return self._fernet

    def _encrypt(self, plain: str) -> str:
        token = self._get_fernet().encrypt(plain.encode()).decode()
        return f"v1:{token}"

    def _decrypt(self, encrypted: str) -> str:
        # Only Fernet tokens ("v1:<token>") are accepted.
        if not encrypted.startswith("v1:"):
            raise ValueError("Stored API key has an unsupported format")
        token = encrypted.removeprefix("v1:")
        try:
            return self._get_fernet().decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise ValueError("Stored API key cannot be decrypted") from exc
