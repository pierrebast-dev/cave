import os
import json
from pathlib import Path
from typing import Any
from typing_extensions import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration (env prefix ``OGI_``).

    OGI runs as a single-user local application: there is no login. The only
    optional protection is ``OGI_API_TOKEN`` (see ``ogi.api.security``).
    """

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), env_prefix="OGI_", extra="ignore")

    app_name: str = "Cave"

    # Optional PostgreSQL (asyncpg). Only used when use_sqlite is false.
    database_url: str = os.environ.get("OGI_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/ogi")

    # SQLite (default; set OGI_USE_SQLITE=false for PostgreSQL)
    database_path: str = os.environ.get("OGI_DB_PATH", "ogi.db")
    use_sqlite: bool = os.environ.get("OGI_USE_SQLITE", True)

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://localhost:3000"]
    # Host headers the API answers to. Blocks DNS-rebinding attacks, where a web page
    # re-points its own domain to 127.0.0.1 to reach this API from the browser.
    # Add your hostname when you expose Cave behind a reverse proxy; "*" disables the check.
    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1", "[::1]", "backend"]
    host: str = os.environ.get("OGI_HOST", "127.0.0.1")
    port: int = os.environ.get("OGI_PORT", 8000)

    # Optional shared secret. When non-empty every /api/v1 route requires
    # ``Authorization: Bearer <token>`` (or ``X-API-Token``); empty = no check.
    api_token: str = ""

    transform_setting_max_overrides: Annotated[dict[str, float | None], NoDecode] = {}
    # Fernet key for stored API keys. When unset, a key is generated once and
    # persisted next to the database (see ogi.store.api_key_store).
    api_key_encryption_key: str | None = os.environ.get("OGI_API_KEY_ENCRYPTION_KEY", None)
    expose_error_details: bool = False
    media_dir: str = os.environ.get("OGI_MEDIA_DIR", "media")
    # Largest accepted import file (JSON, CSV, GraphML, MTGX), and the largest
    # GraphML file unpacked from an MTGX archive (zip-bomb guard).
    import_max_bytes: int = 50 * 1024 * 1024
    media_upload_max_bytes: int = int(
        os.environ.get("OGI_MEDIA_UPLOAD_MAX_BYTES", str(5 * 1024 * 1024))
    )

    @field_validator("cors_origins", "allowed_hosts", mode="before")
    @classmethod
    def _parse_list_or_csv(cls, v: object) -> object:
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("Expected a JSON array")
                return parsed
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return v

    @field_validator("transform_setting_max_overrides", mode="before")
    @classmethod
    def _parse_transform_setting_max_overrides(cls, v: object) -> dict[str, float | None]:
        if v in (None, "", {}):
            return {}
        if isinstance(v, dict):
            return {
                str(key).strip(): cls._parse_transform_cap_value(value)
                for key, value in v.items()
                if str(key).strip()
            }
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return {}
            if stripped.startswith("{"):
                parsed = json.loads(stripped)
                if not isinstance(parsed, dict):
                    raise ValueError("transform_setting_max_overrides JSON must be an object")
                return {
                    str(key).strip(): cls._parse_transform_cap_value(value)
                    for key, value in parsed.items()
                    if str(key).strip()
                }

            result: dict[str, float | None] = {}
            for part in stripped.split(","):
                item = part.strip()
                if not item:
                    continue
                if "=" not in item:
                    raise ValueError(
                        "transform_setting_max_overrides must use key=value pairs"
                    )
                key, raw = item.split("=", 1)
                key = key.strip()
                if not key:
                    continue
                result[key] = cls._parse_transform_cap_value(raw.strip())
            return result

        raise ValueError("Unsupported transform_setting_max_overrides value")

    @staticmethod
    def _parse_transform_cap_value(value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"", "none", "null", "off", "unlimited", "inf", "infinite"}:
                return None
            return float(normalized)
        return float(value)

    # In-process transform job runner (ogi.engine.job_runner)
    transform_timeout: int = 300  # seconds per transform job
    max_concurrent_transforms: int = 4
    auto_run_migrations: bool = True

    # AI Investigator / Agent
    agent_default_max_steps: int = 50
    agent_max_max_steps: int = 200
    agent_default_max_transforms: int = 20
    agent_max_max_transforms: int = 100
    agent_default_max_runtime_sec: int = 600
    agent_max_max_runtime_sec: int = 3600
    agent_claim_timeout_sec: int = 300
    agent_worker_poll_interval_sec: float = 1.0
    # Upper bound on the number of executable items in a run's plan.
    agent_max_plan_items: int = 8
    # Run the investigator poll loop as a background task in the API process.
    agent_worker_enabled: bool = True
    llm_provider: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_retry_max_attempts: int = 3
    # Local Ollama server (OpenAI-compatible API); no API key required.
    ollama_base_url: str = "http://localhost:11434/v1"

    @property
    def abs_database_path(self) -> Path:
        return Path(self.database_path).resolve()

    @property
    def abs_media_path(self) -> Path:
        return Path(self.media_dir).resolve()


settings = Settings()
