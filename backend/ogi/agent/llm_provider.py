from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from typing import Any, Sequence

import httpx
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ogi.agent.models import AgentRun
from ogi.agent.settings_models import AgentModelCatalog, AgentModelOption, AgentSettingsTestResult
from ogi.config import settings
from ogi.store.api_key_store import ApiKeyStore


class TokenUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LlmPlanItem(BaseModel):
    """One plan item as proposed by the LLM (validated before it is stored)."""

    title: str = ""
    tool_name: str = "run_transform"
    transform_name: str | None = None
    entity_id: str | None = None
    entity_value: str | None = None
    # Extra tool parameters (create_entity: type, value, link_to_entity_id, edge_label, reason...).
    params: dict[str, Any] = Field(default_factory=dict)


class LlmPlan(BaseModel):
    reasoning: str = ""
    items: list[LlmPlanItem] = Field(default_factory=list)
    token_usage: TokenUsage = Field(default_factory=TokenUsage)


class LlmSynthesis(BaseModel):
    summary: str
    token_usage: TokenUsage = Field(default_factory=TokenUsage)


PLAN_INSTRUCTION = (
    "You are the planning step of the Cave AI Investigator (an OSINT link-analysis tool). "
    "Return ONLY a JSON object: {\"reasoning\": str, \"items\": [{\"title\": str, \"tool_name\": "
    "\"run_transform\"|\"create_entity\", \"transform_name\": str|null, \"entity_id\": str|null, "
    "\"entity_value\": str|null, \"params\": object}]}. "
    "Items run in order. For run_transform, transform_name must be one of the transforms listed for "
    "that entity and entity_id must be an id from the entity list. For create_entity, put type and value "
    "in params (optionally link_to_entity_id, edge_label, reason). Keep the plan short (at most the "
    "requested number of items), focused on the goal, and never invent entity ids or transform names."
)

SYNTHESIS_INSTRUCTION = (
    "You are the synthesis step of the Cave AI Investigator. Given the goal, the executed plan and the "
    "entities it discovered, write a short factual summary for the analyst (what was found, what is "
    "uncertain, suggested next pivots). Do not invent facts. "
    "Return ONLY a JSON object: {\"summary\": str}."
)


def _parse_json_text(text: str) -> dict[str, Any]:
    """Parse a JSON object, tolerating ```json fences some models add."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise RuntimeError("LLM response did not contain a JSON object")
    parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise RuntimeError("LLM response JSON is not an object")
    return parsed


class LLMProvider(ABC):
    """A provider only needs ``complete_json``; plan/synthesize are shared."""

    @abstractmethod
    async def complete_json(
        self,
        *,
        instruction: str,
        messages: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], TokenUsage]:
        raise NotImplementedError

    async def plan(self, *, messages: list[dict[str, Any]]) -> LlmPlan:
        data, usage = await self.complete_json(instruction=PLAN_INSTRUCTION, messages=messages)
        raw_items = data.get("items") or data.get("plan") or []
        items = [LlmPlanItem.model_validate(item) for item in raw_items if isinstance(item, dict)]
        return LlmPlan(reasoning=str(data.get("reasoning") or ""), items=items, token_usage=usage)

    async def synthesize(self, *, messages: list[dict[str, Any]]) -> LlmSynthesis:
        data, usage = await self.complete_json(instruction=SYNTHESIS_INSTRUCTION, messages=messages)
        return LlmSynthesis(summary=str(data.get("summary") or "").strip(), token_usage=usage)


def _provider_error_message(provider: str, response: httpx.Response) -> str:
    body = ""
    try:
        payload = response.json()
        if isinstance(payload, dict):
            if isinstance(payload.get("error"), dict):
                error = payload["error"]
                body = str(error.get("message") or error)
            else:
                body = json.dumps(payload)
        else:
            body = str(payload)
    except Exception:
        body = response.text.strip()

    body = body.strip()
    if len(body) > 500:
        body = f"{body[:500]}..."
    if body:
        return f"{provider} API error {response.status_code}: {body}"
    return f"{provider} API error {response.status_code}"


def _is_supported_openai_chat_model(model_id: str) -> bool:
    blocked_tokens = (
        "audio",
        "transcribe",
        "transcription",
        "tts",
        "realtime",
        "search",
        "image",
        "moderation",
        "embedding",
        "vision-preview",
        "instruct",
    )
    normalized = model_id.lower()
    if any(token in normalized for token in blocked_tokens):
        return False
    return (
        normalized.startswith("gpt-")
        or normalized.startswith("o1")
        or normalized.startswith("o3")
        or normalized.startswith("o4")
    )


class OpenAILLMProvider(LLMProvider):
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        retry_attempts: int = 3,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url
        self._retry_attempts = retry_attempts

    async def complete_json(
        self,
        *,
        instruction: str,
        messages: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], TokenUsage]:
        if not self._api_key or not self._model:
            raise RuntimeError("LLM provider is not configured")

        input_messages = [{"role": "system", "content": instruction}, *messages]
        client = AsyncOpenAI(
            api_key=self._api_key,
            base_url=self._base_url,
            max_retries=0,
            timeout=60.0,
        )
        for attempt in range(1, self._retry_attempts + 1):
            try:
                response = await client.responses.create(
                    model=self._model,
                    input=input_messages,
                    text={"format": {"type": "json_object"}},
                )
                usage = getattr(response, "usage", None)
                return _parse_json_text(response.output_text), TokenUsage(
                    prompt_tokens=int(getattr(usage, "input_tokens", 0) or 0),
                    completion_tokens=int(getattr(usage, "output_tokens", 0) or 0),
                )
            except Exception as exc:
                status_code = getattr(exc, "status_code", None)
                if status_code is not None and status_code < 500 and status_code != 429:
                    message = getattr(exc, "message", "") or str(exc)
                    raise RuntimeError(f"OpenAI API error {status_code}: {message}") from exc
                if attempt == self._retry_attempts:
                    raise
                await asyncio.sleep(min(2 ** (attempt - 1), 8))

        raise RuntimeError("LLM provider did not return a response")


class OpenAICompatibleLLMProvider(LLMProvider):
    """Chat-completions API: used for Gemini (OpenAI endpoint) and Ollama (keyless)."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        base_url: str = "https://api.openai.com/v1/chat/completions",
        retry_attempts: int = 3,
        require_api_key: bool = True,
        timeout: float = 60.0,
    ) -> None:
        self._api_key = api_key or ""
        self._model = model
        self._base_url = base_url
        self._retry_attempts = retry_attempts
        self._require_api_key = require_api_key
        self._timeout = timeout

    @property
    def base_url(self) -> str:
        return self._base_url

    async def complete_json(
        self,
        *,
        instruction: str,
        messages: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], TokenUsage]:
        if not self._model or (self._require_api_key and not self._api_key):
            raise RuntimeError("LLM provider is not configured")

        payload = {
            "model": self._model,
            "messages": [{"role": "system", "content": instruction}, *messages],
            "response_format": {"type": "json_object"},
            "temperature": 0.2,
        }
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for attempt in range(1, self._retry_attempts + 1):
                response = await client.post(self._base_url, headers=headers, json=payload)
                if response.status_code < 500 and response.status_code != 429:
                    if response.is_error:
                        raise RuntimeError(_provider_error_message("OpenAI-compatible", response))
                    data = response.json()
                    message = data["choices"][0]["message"]["content"]
                    usage = data.get("usage") or {}
                    return _parse_json_text(message), TokenUsage(
                        prompt_tokens=int(usage.get("prompt_tokens", 0)),
                        completion_tokens=int(usage.get("completion_tokens", 0)),
                    )
                if attempt == self._retry_attempts:
                    response.raise_for_status()
                await asyncio.sleep(min(2 ** (attempt - 1), 8))

        raise RuntimeError("LLM provider did not return a response")


class AnthropicLLMProvider(LLMProvider):
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        retry_attempts: int = 3,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._retry_attempts = retry_attempts

    async def complete_json(
        self,
        *,
        instruction: str,
        messages: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], TokenUsage]:
        # Anthropic takes one system string; fold our system messages into it.
        system_parts = [instruction] + [m["content"] for m in messages if m.get("role") == "system"]
        user_parts = [m["content"] for m in messages if m.get("role") != "system"]
        payload = {
            "model": self._model,
            "max_tokens": 2048,
            "system": "\n\n".join(system_parts),
            "messages": [{"role": "user", "content": "\n\n".join(user_parts) or "Proceed."}],
        }
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            for attempt in range(1, self._retry_attempts + 1):
                response = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers=headers,
                    json=payload,
                )
                if response.status_code < 500 and response.status_code != 429:
                    if response.is_error:
                        raise RuntimeError(_provider_error_message("Anthropic", response))
                    data = response.json()
                    text = "".join(
                        block.get("text", "")
                        for block in data.get("content", [])
                        if isinstance(block, dict) and block.get("type") == "text"
                    )
                    usage = data.get("usage") or {}
                    return _parse_json_text(text), TokenUsage(
                        prompt_tokens=int(usage.get("input_tokens", 0)),
                        completion_tokens=int(usage.get("output_tokens", 0)),
                    )
                if attempt == self._retry_attempts:
                    response.raise_for_status()
                await asyncio.sleep(min(2 ** (attempt - 1), 8))

        raise RuntimeError("LLM provider did not return a response")


class ScriptedLLMProvider(LLMProvider):
    """Deterministic provider for tests: returns queued plans / syntheses in order.

    ``calls`` records ``(kind, messages)`` so tests can inspect the prompts.
    """

    def __init__(self, responses: Sequence[LlmPlan | LlmSynthesis | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, list[dict[str, Any]]]] = []

    def _next(self, kind: str, expected: type) -> Any:
        if not self._responses:
            raise RuntimeError(f"No scripted LLM response remains for the {kind} phase")
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if not isinstance(response, expected):
            raise RuntimeError(f"Scripted response for the {kind} phase is a {type(response).__name__}")
        return response

    async def complete_json(
        self,
        *,
        instruction: str,
        messages: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], TokenUsage]:  # pragma: no cover - plan/synthesize are overridden
        raise RuntimeError("ScriptedLLMProvider only supports plan() and synthesize()")

    async def plan(self, *, messages: list[dict[str, Any]]) -> LlmPlan:
        self.calls.append(("plan", messages))
        return self._next("plan", LlmPlan)

    async def synthesize(self, *, messages: list[dict[str, Any]]) -> LlmSynthesis:
        self.calls.append(("synthesis", messages))
        return self._next("synthesis", LlmSynthesis)


PROVIDER_DEFAULT_MODELS: dict[str, str] = {
    "openai": "gpt-4.1-mini",
    "gemini": "gemini-2.5-flash",
    "anthropic": "claude-3-5-sonnet-latest",
    "ollama": "llama3.1",
}

# Providers selectable in the AI Investigator settings.
SUPPORTED_PROVIDERS: frozenset[str] = frozenset({"openai", "gemini", "anthropic", "ollama"})
# Providers that talk to a local server and need no stored API key.
KEYLESS_PROVIDERS: frozenset[str] = frozenset({"ollama"})

PROVIDER_RECOMMENDED_MODELS: dict[str, list[str]] = {
    "openai": ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"],
    "anthropic": ["claude-3-5-sonnet-latest", "claude-3-5-haiku-latest", "claude-3-opus-latest"],
    "ollama": ["llama3.1", "qwen2.5", "mistral"],
}


def normalize_provider(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    if normalized in {"anthropic", "claude"}:
        return "anthropic"
    return normalized


def provider_service_name(provider: str) -> str:
    """API-key service name for a provider ("" when no key is needed)."""
    normalized = normalize_provider(provider)
    if normalized in KEYLESS_PROVIDERS:
        return ""
    return normalized


def provider_requires_api_key(provider: str) -> bool:
    return normalize_provider(provider) not in KEYLESS_PROVIDERS


def ollama_chat_completions_url() -> str:
    return f"{settings.ollama_base_url.rstrip('/')}/chat/completions"


def build_ollama_provider(model: str) -> "OpenAICompatibleLLMProvider":
    """Ollama exposes an OpenAI-compatible API; no API key is required."""
    return OpenAICompatibleLLMProvider(
        api_key=None,
        model=model,
        base_url=ollama_chat_completions_url(),
        retry_attempts=settings.llm_retry_max_attempts,
        require_api_key=False,
    )


async def _ollama_list_models() -> list[AgentModelOption]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(f"{settings.ollama_base_url.rstrip('/')}/models")
        response.raise_for_status()
        data = response.json().get("data", [])
    models = [
        AgentModelOption(id=item["id"], label=item["id"], source="provider")
        for item in data
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    ]
    return sorted(models, key=lambda item: item.id)


def _dedupe_model_options(items: Sequence[AgentModelOption]) -> list[AgentModelOption]:
    seen: set[str] = set()
    deduped: list[AgentModelOption] = []
    for item in items:
        if item.id in seen:
            continue
        seen.add(item.id)
        deduped.append(item)
    return deduped


async def _openai_list_models(api_key: str) -> list[AgentModelOption]:
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get("https://api.openai.com/v1/models", headers=headers)
        response.raise_for_status()
        data = response.json().get("data", [])
    models = [
        AgentModelOption(id=item["id"], label=item["id"], source="provider")
        for item in data
        if (
            isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"]
            and _is_supported_openai_chat_model(item["id"])
        )
    ]
    return sorted(models, key=lambda item: item.id)


async def _openai_test_model(api_key: str, model: str) -> bool:
    headers = {"Authorization": f"Bearer {api_key}"}
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(f"https://api.openai.com/v1/models/{model}", headers=headers)
        if response.status_code == 404:
            return False
        response.raise_for_status()
        return True


async def _gemini_list_models(api_key: str) -> list[AgentModelOption]:
    headers = {"x-goog-api-key": api_key}
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get("https://generativelanguage.googleapis.com/v1beta/models", headers=headers)
        response.raise_for_status()
        data = response.json().get("models", [])

    models: list[AgentModelOption] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        supported = item.get("supportedGenerationMethods") or []
        if "generateContent" not in supported:
            continue
        raw_name = item.get("name") or ""
        model_id = item.get("baseModelId") or raw_name.removeprefix("models/")
        display_name = item.get("displayName") or model_id
        if isinstance(model_id, str) and model_id:
            models.append(AgentModelOption(id=model_id, label=display_name, source="provider"))
    return sorted(_dedupe_model_options(models), key=lambda item: item.id)


async def _gemini_test_model(api_key: str, model: str) -> bool:
    headers = {"x-goog-api-key": api_key}
    normalized_model = model if model.startswith("models/") else f"models/{model}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(
            f"https://generativelanguage.googleapis.com/v1beta/{normalized_model}",
            headers=headers,
        )
        if response.status_code == 404:
            return False
        response.raise_for_status()
        return True


async def _anthropic_list_models(api_key: str) -> list[AgentModelOption]:
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get("https://api.anthropic.com/v1/models", headers=headers)
        response.raise_for_status()
        data = response.json().get("data", [])
    models = [
        AgentModelOption(
            id=item["id"],
            label=item.get("display_name") or item["id"],
            source="provider",
        )
        for item in data
        if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"]
    ]
    return sorted(models, key=lambda item: item.id)


async def _anthropic_test_model(api_key: str, model: str) -> bool:
    models = await _anthropic_list_models(api_key)
    return any(item.id == model for item in models)


async def list_provider_models(provider: str, api_key: str | None) -> AgentModelCatalog:
    normalized = normalize_provider(provider)
    default_model = PROVIDER_DEFAULT_MODELS.get(normalized, "")
    recommended = [
        AgentModelOption(id=model_id, label=model_id, source="recommended")
        for model_id in PROVIDER_RECOMMENDED_MODELS.get(normalized, [])
    ]
    if normalized in KEYLESS_PROVIDERS:
        try:
            available_local = await _ollama_list_models()
        except Exception:
            available_local = []
        return AgentModelCatalog(
            provider=normalized,
            default_model=default_model,
            recommended_models=recommended,
            available_models=_dedupe_model_options([*available_local, *recommended]),
            has_api_key=True,
        )

    if not api_key:
        return AgentModelCatalog(
            provider=normalized,
            default_model=default_model,
            recommended_models=recommended,
            available_models=recommended,
            has_api_key=False,
        )

    available: list[AgentModelOption]
    if normalized == "openai":
        available = await _openai_list_models(api_key)
    elif normalized == "gemini":
        available = await _gemini_list_models(api_key)
    elif normalized == "anthropic":
        available = await _anthropic_list_models(api_key)
    else:
        raise RuntimeError(f"Unsupported LLM provider '{provider}'")

    return AgentModelCatalog(
        provider=normalized,
        default_model=default_model,
        recommended_models=recommended,
        available_models=_dedupe_model_options([*available, *recommended]),
        has_api_key=True,
    )


async def test_provider_settings(provider: str, model: str, api_key: str | None) -> AgentSettingsTestResult:
    normalized = normalize_provider(provider)
    model_name = model.strip()
    if normalized in KEYLESS_PROVIDERS:
        if not model_name:
            return AgentSettingsTestResult(
                provider=normalized,
                model=model_name,
                success=False,
                has_api_key=True,
                model_found=False,
                message="Model is required.",
            )
        try:
            local_models = await _ollama_list_models()
        except Exception as exc:
            return AgentSettingsTestResult(
                provider=normalized,
                model=model_name,
                success=False,
                has_api_key=True,
                model_found=False,
                message=f"Could not reach Ollama at {settings.ollama_base_url}: {exc}",
            )
        ids = {item.id for item in local_models}
        found = model_name in ids or f"{model_name}:latest" in ids
        return AgentSettingsTestResult(
            provider=normalized,
            model=model_name,
            success=found,
            has_api_key=True,
            model_found=found,
            message=(
                f"Ollama model '{model_name}' is available."
                if found
                else f"Ollama is reachable, but model '{model_name}' is not pulled."
            ),
            available_models=local_models,
        )
    if not api_key:
        return AgentSettingsTestResult(
            provider=normalized,
            model=model_name,
            success=False,
            has_api_key=False,
            model_found=False,
            message="No stored API key found for this provider.",
        )
    if not model_name:
        return AgentSettingsTestResult(
            provider=normalized,
            model=model_name,
            success=False,
            has_api_key=True,
            model_found=False,
            message="Model is required.",
        )

    try:
        catalog = await list_provider_models(normalized, api_key)
        if normalized == "openai":
            model_found = await _openai_test_model(api_key, model_name)
        elif normalized == "gemini":
            model_found = await _gemini_test_model(api_key, model_name)
        elif normalized == "anthropic":
            model_found = await _anthropic_test_model(api_key, model_name)
        else:
            raise RuntimeError(f"Unsupported LLM provider '{provider}'")
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        message = "Provider rejected the credentials or model test request."
        if status_code == 401:
            message = "Authentication failed for this provider API key."
        elif status_code == 403:
            message = "Provider access denied for this API key."
        elif status_code == 404:
            message = f"Model '{model_name}' was not found for this provider."
        return AgentSettingsTestResult(
            provider=normalized,
            model=model_name,
            success=False,
            has_api_key=True,
            model_found=False,
            message=message,
            available_models=catalog.available_models if "catalog" in locals() else [],
        )

    return AgentSettingsTestResult(
        provider=normalized,
        model=model_name,
        success=model_found,
        has_api_key=True,
        model_found=model_found,
        message=(
            f"Validated API key and model '{model_name}'."
            if model_found
            else f"API key is valid, but model '{model_name}' was not found."
        ),
        available_models=catalog.available_models,
    )


def build_llm_provider() -> LLMProvider:
    provider = settings.llm_provider.strip().lower()
    if provider == "ollama":
        return build_ollama_provider(settings.llm_model)
    if provider in {"openai", "openai-compatible"}:
        return OpenAILLMProvider(
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            retry_attempts=settings.llm_retry_max_attempts,
        )
    raise RuntimeError(f"Unsupported LLM provider '{settings.llm_provider}'")


async def build_llm_provider_for_run(
    *,
    session: AsyncSession,
    run: AgentRun,
) -> LLMProvider:
    provider = run.provider.strip().lower()
    model = run.model.strip()
    if not provider or not model:
        raise RuntimeError("AI Investigator run is missing provider or model")

    if provider == "ollama":
        return build_ollama_provider(model)

    service_name = str((run.config or {}).get("provider_service") or provider).strip().lower()
    api_key = await ApiKeyStore(session).get_key(run.user_id, service_name)
    if not api_key:
        raise RuntimeError(f"Missing API key for AI provider '{service_name}'")

    if provider in {"openai", "openai-compatible"}:
        return OpenAILLMProvider(
            api_key=api_key,
            model=model,
            retry_attempts=settings.llm_retry_max_attempts,
        )

    if provider == "gemini":
        return OpenAICompatibleLLMProvider(
            api_key=api_key,
            model=model,
            base_url="https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            retry_attempts=settings.llm_retry_max_attempts,
        )

    if provider in {"anthropic", "claude"}:
        return AnthropicLLMProvider(
            api_key=api_key,
            model=model,
            retry_attempts=settings.llm_retry_max_attempts,
        )

    raise RuntimeError(f"Unsupported LLM provider '{provider}'")
