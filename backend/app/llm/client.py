"""Gemini API client with structured output and one corrective retry on schema failure."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

from app import cache
from app.config import get_settings
from app.http import remaining

# One corrective retry. A second schema failure is permanent.
CORRECTIVE_RETRY = (
    "Your previous response failed validation. Return only valid JSON matching the "
    "required schema exactly. Do not add commentary."
)


class LLMError(Exception):
    """The LLM call failed after its single corrective retry."""


def _unwrap_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Unwrap `{name, strict, schema}` and strip `additionalProperties` (Gemini rejects it)."""
    inner = schema.get("schema") if isinstance(schema, dict) else None
    base = inner if isinstance(inner, dict) else schema

    def _clean(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: _clean(v) for k, v in node.items() if k != "additionalProperties"}
        if isinstance(node, list):
            return [_clean(i) for i in node]
        return node

    return _clean(base)


async def call_llm(
    client: httpx.AsyncClient,
    *,
    model: str,
    system: str,
    user: str,
    schema: dict[str, Any],
    deadline: float,
    max_tokens: int,
    prompt_version: str,
    validate: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Call Gemini with response_schema and one corrective retry. Raises `LLMError` on failure."""
    settings = get_settings()
    key = cache.llm_key(model, prompt_version, user)

    hit = await cache.get(key)
    if hit is not None:
        try:
            return json.loads(hit.value)
        except (json.JSONDecodeError, ValueError):
            pass

    base_contents = [{"role": "user", "parts": [{"text": user}]}]
    contents = list(base_contents)

    for attempt in range(2):
        left = remaining(deadline)
        if left <= 1.0:
            raise LLMError("deadline too tight for LLM call")

        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {
                "temperature": settings.llm_temperature,
                "max_output_tokens": max_tokens,
                "response_mime_type": "application/json",
                "response_schema": _unwrap_schema(schema),
            },
        }

        try:
            response = await client.post(
                f"{settings.gemini_base_url}/models/{model}:generateContent",
                headers={"X-Goog-Api-Key": settings.gemini_api_key},
                json=payload,
                timeout=min(settings.http_timeout_seconds, left),
            )
        except httpx.TimeoutException as exc:
            raise LLMError(f"LLM timeout: {exc}") from exc
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM transport error: {exc}") from exc

        if response.status_code == 429:
            raise LLMError("LLM rate limited")
        if response.status_code >= 500:
            raise LLMError(f"LLM server error: {response.status_code}")
        if response.status_code >= 400:
            raise LLMError(
                f"LLM client error: {response.status_code}: {response.text[:300]}"
            )

        try:
            parts = response.json()["candidates"][0]["content"]["parts"]
            content = "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError, json.JSONDecodeError):
            content = ""

        if not content:
            if attempt == 0:
                contents = base_contents + [
                    {"role": "model", "parts": [{"text": ""}]},
                    {"role": "user", "parts": [{"text": CORRECTIVE_RETRY}]},
                ]
                continue
            raise LLMError("LLM returned no content")

        try:
            parsed = json.loads(content)
        except (json.JSONDecodeError, ValueError) as exc:
            if attempt == 0:
                contents = base_contents + [
                    {"role": "model", "parts": [{"text": content}]},
                    {"role": "user", "parts": [{"text": CORRECTIVE_RETRY}]},
                ]
                continue
            raise LLMError(f"LLM returned invalid JSON twice: {exc}") from exc

        if not isinstance(parsed, dict):
            if attempt == 0:
                contents = base_contents + [
                    {"role": "model", "parts": [{"text": content}]},
                    {"role": "user", "parts": [{"text": CORRECTIVE_RETRY}]},
                ]
                continue
            raise LLMError("LLM returned a non-object response")

        if validate is not None and not validate(parsed):
            if attempt == 0:
                contents = base_contents + [
                    {"role": "model", "parts": [{"text": content}]},
                    {"role": "user", "parts": [{"text": CORRECTIVE_RETRY}]},
                ]
                continue
            raise LLMError("LLM response failed schema validation after corrective retry")

        await cache.put(key, json.dumps(parsed, separators=(",", ":")), ttl=None)  # no TTL; key is an input hash
        return parsed

    raise LLMError("unreachable")