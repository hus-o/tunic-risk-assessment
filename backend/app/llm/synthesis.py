"""Plain-English summary of a tier the code already computed. The prompt forbids contradicting it."""

from __future__ import annotations

from pathlib import Path

import httpx

from app.config import get_settings
from app.llm.client import LLMError, call_llm

PROMPT_VERSION = "synthesis_v1"
SYSTEM = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.txt").read_text().strip()


def build_user_message(tier: str, points: int, breakdown: list, context: str) -> str:
    parts = [f"Risk tier: {tier} (score: {points} points)\n"]
    if breakdown:
        parts.append("Signals:")
        for s in breakdown:
            parts.append(f"  +{s.points} {s.signal}: {s.evidence}")
    if context:
        parts.append(context)
    return "\n".join(parts)


SYNTHESIS_SCHEMA = {
    "name": "risk_narrative",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["narrative"],
        "properties": {
            "narrative": {"type": "string"},
        },
    },
}


async def synthesize_narrative(
    client: httpx.AsyncClient,
    *,
    tier: str,
    points: int,
    breakdown: list,
    context: str,
    deadline: float,
) -> str | None:
    """Generate the narrative. Returns None on failure."""
    settings = get_settings()
    user = build_user_message(tier, points, breakdown, context)

    try:
        parsed = await call_llm(
            client,
            model=settings.model_synthesis,
            system=SYSTEM,
            user=user,
            schema=SYNTHESIS_SCHEMA,
            deadline=deadline,
            max_tokens=settings.max_tokens_synthesis,
            prompt_version=PROMPT_VERSION,
            validate=lambda p: isinstance(p.get("narrative"), str),
        )
        return parsed.get("narrative")
    except LLMError:
        return None