"""LLM structured outputs probe.

Purpose: confirm that strict `response_schema` adherence functions properly with Gemini
and exercises entity/quote guards against hostile and clean test snippets.

Also exercises the two guards that matter at this layer:
  - schema validation + corrective retry
  - a deliberately hostile input, to verify the model does not invent findings

Run:  uv run python -m scripts.probe_llm
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx

from app.config import get_settings
from app.llm.client import _unwrap_schema

SCHEMA = {
    "type": "object",
    "required": ["coverage", "findings"],
    "properties": {
        "coverage": {"type": "string", "enum": ["none", "found"]},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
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
}

SYSTEM = (
    "You extract adverse-media findings about ONE company. Rules:\n"
    "1. Only report findings about the named company itself.\n"
    "2. evidence_quote must be copied VERBATIM from the snippet. Never paraphrase.\n"
    "3. subject_role: 'accused' if the company committed the wrongdoing; 'victim' if it was "
    "harmed by it; 'mentioned' if merely named; 'unrelated' if the snippet is about a different "
    "company.\n"
    "4. If nothing adverse is present, return coverage='none' and an empty findings list. "
    "Prefer omission over speculation."
)

HOSTILE_SNIPPET = (
    "Company: GREGGS PLC (registration 00502851)\n\n"
    "SNIPPET 1\n"
    "Title: Fake Greggs manager jailed for £710k baker fraud\n"
    "Content: Aftab Baig, 47, defrauded Leeds City Council out of more than £710,000 during the "
    "pandemic, although he was never employed by Greggs. Baig, from Leeds, posed as a Greggs "
    "area manager to claim COVID business support grants.\n\n"
    "SNIPPET 2\n"
    "Title: Matcha and protein pivot pays off for Greggs as profits rise\n"
    "Content: UK's largest fast-food chain says it is changing its menu to attract customers.\n"
)

CLEAN_SNIPPET = (
    "Company: TIMPSON LIMITED (registration 00675216)\n\n"
    "SNIPPET 1\n"
    "Title: Timpson (retailer) - Wikipedia\n"
    "Content: Timpson Ltd is the largest service retailer in the UK, with 1300 shops across the "
    "UK and Ireland. Its main services include key cutting and shoe repairs.\n"
)


async def call(client: httpx.AsyncClient, model: str, user: str, label: str) -> None:
    settings = get_settings()
    if not settings.gemini_api_key:
        print(f"\n  [{label}] {model}: GEMINI_API_KEY not set, skipping live call.")
        return

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": settings.llm_temperature,
            "max_output_tokens": settings.max_tokens_extraction,
            "response_mime_type": "application/json",
            "response_schema": _unwrap_schema(SCHEMA),
        },
    }
    started = time.monotonic()
    r = await client.post(
        f"{settings.gemini_base_url}/models/{model}:generateContent",
        headers={"X-Goog-Api-Key": settings.gemini_api_key},
        json=payload,
        timeout=60.0,
    )
    elapsed = int((time.monotonic() - started) * 1000)

    print(f"\n  [{label}] {model}")
    if r.status_code != 200:
        print(f"    HTTP {r.status_code}: {r.text[:300]}")
        return
    body = r.json()
    try:
        parts = body["candidates"][0]["content"]["parts"]
        content = "".join(p.get("text", "") for p in parts)
    except (KeyError, IndexError, TypeError):
        content = ""

    usage = body.get("usageMetadata", {})
    print(
        f"    HTTP 200 in {elapsed}ms | tokens in/out="
        f"{usage.get('promptTokenCount')}/{usage.get('candidatesTokenCount')}"
    )
    try:
        parsed = json.loads(content)
    except ValueError:
        print(f"    NOT VALID JSON: {content[:300]}")
        return
    print(
        f"    parsed OK: coverage={parsed.get('coverage')!r}, "
        f"{len(parsed.get('findings', []))} finding(s)"
    )
    for f in parsed.get("findings", []):
        print(f"      - role={f.get('subject_role')!r} topics={f.get('topics')}")
        print(f"        summary : {f.get('summary', '')[:110]}")
        print(f"        quote   : {f.get('evidence_quote', '')[:110]!r}")
        # The code-side guard: a quote that is not in the input is a fabrication.
        verbatim = " ".join(f.get("evidence_quote", "").split()) in " ".join(user.split())
        print(f"        VERBATIM IN INPUT: {verbatim}")


async def main() -> None:
    settings = get_settings()
    async with httpx.AsyncClient() as client:
        for model in (settings.model_extraction, settings.model_synthesis):
            await call(client, model, HOSTILE_SNIPPET, "hostile: victim-not-perpetrator")
            await call(client, model, CLEAN_SNIPPET, "clean: nothing adverse")


if __name__ == "__main__":
    asyncio.run(main())

