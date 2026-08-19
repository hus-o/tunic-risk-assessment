"""Adverse-media extraction. On LLM failure, keep raw snippets instead of dropping evidence."""

from __future__ import annotations

from pathlib import Path

import httpx

from app.adapters.base import CompanyContext
from app.config import get_settings
from app.llm.client import LLMError, call_llm

PROMPT_VERSION = "extraction_v1"
SYSTEM = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.txt").read_text().strip()


def build_user_message(ctx: CompanyContext, snippets: list[dict]) -> str:
    name = ctx.best_name or ctx.supplied_name or "UNKNOWN"
    number = ctx.registration_number

    parts = [f"Company: {name} (registration {number})\n"]
    for i, s in enumerate(snippets, 1):
        parts.append(f"SNIPPET {i}")
        parts.append(f"Title: {s.get('title', '')}")
        parts.append(f"Content: {s.get('content', '')}")
        parts.append("")

    return "\n".join(parts)


def _validate_extraction(parsed: dict) -> bool:
    return isinstance(parsed.get("findings"), list) and parsed.get("coverage") in (
        "none",
        "found",
    )


async def extract_adverse_media(
    client: httpx.AsyncClient,
    *,
    ctx: CompanyContext,
    snippets: list[dict],
    deadline: float,
) -> dict:
    """Run extraction with one corrective retry. On failure, return raw snippets."""
    settings = get_settings()
    user = build_user_message(ctx, snippets)

    try:
        return await call_llm(
            client,
            model=settings.model_extraction,
            system=SYSTEM,
            user=user,
            schema=EXTRACTION_SCHEMA,
            deadline=deadline,
            max_tokens=settings.max_tokens_extraction,
            prompt_version=PROMPT_VERSION,
            validate=_validate_extraction,
        )
    except LLMError as exc:
        return {
            "coverage": "found" if snippets else "none",
            "findings": [],
            "raw_snippets_preserved": snippets,
            "degrade_reason": str(exc),
        }


EXTRACTION_SCHEMA = {
    "name": "adverse_media_extraction",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["coverage", "findings"],
        "properties": {
            "coverage": {"type": "string", "enum": ["none", "found"]},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["summary", "topics", "evidence_quote", "subject_role"],
                    "properties": {
                        "summary": {"type": "string"},
                        "topics": {"type": "array", "items": {"type": "string"}},
                        "evidence_quote": {"type": "string"},
                        "subject_role": {
                            "type": "string",
                            "enum": ["accused", "victim", "mentioned", "unrelated"],
                        },
                    },
                },
            },
        },
    },
}