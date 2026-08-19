"""Tavily news search + entity-relevance calibration probe.

Purpose:
  V6   What does Tavily actually return? Capture fixtures.
  V6b  How often would the entity guards wrongly promote a snippet to a scored finding, and how
       often would they wrongly reject a real one? Sets `matched_on` strictness.

The guard being calibrated: a snippet only counts if it names this company distinctively —
by registration number, by a director surname, or by the company's name tokens after generic
tokens are stripped. Anything else is shown to the reviewer but scores nothing.

Run:  uv run python -m scripts.probe_news
"""


from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx

from app.config import get_settings

OUT = Path(__file__).parent.parent / "probe_output"

# Tokens that carry no identifying power: a snippet containing only these has not identified
# anyone. Stripped before the name-token check.
GENERIC_TOKENS = {
    "limited", "ltd", "plc", "llp", "llc", "inc", "the", "and", "group", "holdings",
    "holding", "services", "service", "consulting", "consultants", "solutions", "company",
    "co", "uk", "international", "global", "partners", "trading", "enterprises", "capital",
    "management", "ventures", "systems",
}

ADVERSE_TERMS = "fraud OR scam OR investigation OR fined OR administration OR \"winding up\""

CASES = [
    # (label, legal name, registration number, director surnames)
    ("timpson", "TIMPSON LIMITED", "00675216", ("TIMPSON", "MAJITHIA")),
    ("greggs", "GREGGS PLC", "00502851", ("HUTTON", "WEEDALL")),
    ("evraz", "EVRAZ PLC", "07784342", ("BASKATOV", "NIKISHIN")),
    # Deliberately collision-prone: a generic name that exists in many jurisdictions.
    ("generic", "APEX SOLUTIONS LIMITED", "04264962", ()),
]


def distinctive_tokens(name: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    return {t for t in tokens if t not in GENERIC_TOKENS and len(t) > 2}


def check_entity(snippet: str, name: str, number: str, surnames: tuple[str, ...]):
    """Replicates the code-side guard. Returns (matched_on, matched_bool)."""
    text = snippet.lower()
    if number and number.lower() in text:
        return "registration_number", True
    for s in surnames:
        if s and s.lower() in text:
            return "director_name", True
    tokens = distinctive_tokens(name)
    if tokens and all(t in text for t in tokens):
        return "distinctive_name_tokens", True
    return None, False


async def search(client: httpx.AsyncClient, query: str, key: str) -> dict:
    r = await client.post(
        "https://api.tavily.com/search",
        json={
            "api_key": key,
            "query": query,
            "search_depth": "basic",
            "max_results": 6,
            "include_answer": False,
        },
        timeout=20.0,
    )
    r.raise_for_status()
    return r.json()


async def main() -> None:
    settings = get_settings()
    key = settings.tavily_api_key
    OUT.mkdir(exist_ok=True)

    async with httpx.AsyncClient() as client:
        for label, name, number, surnames in CASES:
            print(f"\n{'=' * 78}\n{name}  ({number})\n{'=' * 78}")
            print(f"  distinctive tokens: {sorted(distinctive_tokens(name))}")

            queries = {
                "neutral_query": f'"{name}"',
                "adverse_query": f'"{name}" ({ADVERSE_TERMS})',
            }
            all_results = {}
            for found_via, q in queries.items():
                try:
                    body = await search(client, q, key)
                except httpx.HTTPStatusError as exc:
                    print(f"\n  [{found_via}] HTTP {exc.response.status_code}: "
                          f"{exc.response.text[:160]}")
                    continue
                all_results[found_via] = body
                results = body.get("results", [])
                print(f"\n  [{found_via}] {q}")
                print(f"    top-level keys: {sorted(body.keys())}")
                print(f"    {len(results)} results")
                for res in results:
                    content = res.get("content", "") or ""
                    matched_on, ok = check_entity(content, name, number, surnames)
                    verdict = f"SCORED via {matched_on}" if ok else "unconfirmed (not scored)"
                    print(f"      - {res.get('title', '')[:62]!r}")
                    print(f"        {verdict}")
                    print(f"        {content[:150].replace(chr(10), ' ')}...")

            (OUT / f"tavily_{label}.json").write_text(json.dumps(all_results, indent=2))
            print(f"\n    saved probe_output/tavily_{label}.json")


if __name__ == "__main__":
    asyncio.run(main())
