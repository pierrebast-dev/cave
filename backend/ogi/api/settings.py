from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from ogi.api.security import api_token_required
from ogi.config import settings
from ogi.version import get_runtime_ogi_version

router = APIRouter(prefix="/settings", tags=["settings"])


class CapabilitiesResponse(BaseModel):
    version: str
    database: Literal["sqlite", "postgresql"]
    api_token_required: bool
    llm_configured: bool


@router.get("/capabilities", response_model=CapabilitiesResponse)
async def get_capabilities() -> CapabilitiesResponse:
    """Static facts about this local instance, used by the frontend at boot."""
    provider = settings.llm_provider.strip().lower()
    llm_configured = bool(provider and settings.llm_model.strip()) and (
        bool(settings.llm_api_key) or provider == "ollama"
    )
    return CapabilitiesResponse(
        version=get_runtime_ogi_version(),
        database="sqlite" if settings.use_sqlite else "postgresql",
        api_token_required=api_token_required(),
        llm_configured=llm_configured,
    )
