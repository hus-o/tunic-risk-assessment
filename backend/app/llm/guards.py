"""Post-LLM checks: quotes must appear in the snippets; entity match is assigned in code."""

from __future__ import annotations

import re
from typing import Any

GENERIC_TOKENS = frozenset({
    "limited", "ltd", "plc", "llp", "llc", "inc", "the", "and", "group", "holdings",
    "holding", "services", "service", "consulting", "consultants", "solutions", "company",
    "co", "uk", "international", "global", "partners", "trading", "enterprises", "capital",
    "management", "ventures", "systems",
})


def distinctive_tokens(name: str) -> set[str]:
    """Strip generic tokens, return identifying tokens from a company name."""
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    return {t for t in tokens if t not in GENERIC_TOKENS and len(t) > 2}


def _verbatim_check(quote: str, snippets: list[dict]) -> bool:
    normalised = " ".join(quote.split())
    for s in snippets:
        text = s.get("content", "") + " " + s.get("title", "")
        if normalised in " ".join(text.split()):
            return True
    return False


def _entity_check(snippet: dict, ctx) -> tuple[str | None, bool]:
    text = (snippet.get("content", "") + " " + snippet.get("title", "")).lower()
    number = ctx.registration_number

    if number and number.lower() in text:
        return "registration_number", True

    for surname in ctx.director_surnames:
        if surname and surname.lower() in text:
            return "director_name", True

    name = ctx.best_name or ctx.supplied_name or ""
    tokens = distinctive_tokens(name)
    if tokens and all(t in text for t in tokens):
        return "distinctive_name_tokens", True

    return None, False


def validate_findings(extraction: dict, ctx, snippets: list[dict]) -> dict:
    """Split findings into confirmed (scored) and unconfirmed (shown only)."""
    raw_findings = extraction.get("findings", [])
    coverage = extraction.get("coverage", "none")

    confirmed: list[dict[str, Any]] = []
    unconfirmed: list[dict[str, Any]] = []

    for f in raw_findings:
        quote = f.get("evidence_quote", "")

        if not _verbatim_check(quote, snippets):
            continue

        source_snippet = None
        for s in snippets:
            text = s.get("content", "") + " " + s.get("title", "")
            if " ".join(quote.split()) in " ".join(text.split()):
                source_snippet = s
                break

        matched_on, is_confirmed = _entity_check(source_snippet or {}, ctx)

        finding_data = {
            "summary": f.get("summary", ""),
            "topics": f.get("topics", []),
            "source_url": (source_snippet or {}).get("url", ""),
            "source_title": (source_snippet or {}).get("title", ""),
            "evidence_quote": quote,
            "matched_on": matched_on,
            "entity_confirmed": is_confirmed,
            "found_via": (source_snippet or {}).get("found_via", "adverse_query"),
        }

        if is_confirmed:
            confirmed.append(finding_data)
        else:
            unconfirmed.append(finding_data)

    return {
        "coverage": coverage,
        "findings": confirmed,
        "unconfirmed_mentions": unconfirmed,
        "queries_used": extraction.get("queries_used", []),
        "raw_snippets_preserved": extraction.get("raw_snippets_preserved"),
        "degrade_reason": extraction.get("degrade_reason"),
    }