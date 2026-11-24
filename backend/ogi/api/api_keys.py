"""API key management endpoints.

Users can store per-service API keys (e.g. VirusTotal, Shodan) that are
automatically injected into transform configs at runtime.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ogi.api.dependencies import get_api_key_store
from ogi.store.api_key_store import ApiKeyStore, normalize_service_name
from ogi.local_user import LOCAL_USER_ID

router = APIRouter(prefix="/settings/api-keys", tags=["api-keys"])


class ApiKeyCreate(BaseModel):
    service_name: str
    key: str


class ApiKeyEntry(BaseModel):
    service_name: str


@router.get("", response_model=list[ApiKeyEntry])
async def list_api_keys(
    store: ApiKeyStore = Depends(get_api_key_store),
) -> list[ApiKeyEntry]:
    services = await store.list_services(LOCAL_USER_ID)
    return [ApiKeyEntry(service_name=s) for s in services]


@router.post("", status_code=201, response_model=ApiKeyEntry)
async def save_api_key(
    data: ApiKeyCreate,
    store: ApiKeyStore = Depends(get_api_key_store),
) -> ApiKeyEntry:
    service_name = normalize_service_name(data.service_name)
    key = data.key.strip()
    if not service_name:
        raise HTTPException(status_code=400, detail="Service name is required")
    if not key:
        raise HTTPException(status_code=400, detail="API key is required")
    await store.set_key(LOCAL_USER_ID, service_name, key)
    return ApiKeyEntry(service_name=service_name)


@router.delete("/{service_name}", status_code=204)
async def delete_api_key(
    service_name: str,
    store: ApiKeyStore = Depends(get_api_key_store),
) -> None:
    deleted = await store.delete_key(LOCAL_USER_ID, service_name)
    if not deleted:
        raise HTTPException(status_code=404, detail="API key not found")
