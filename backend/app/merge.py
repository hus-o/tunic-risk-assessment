"""Deterministic merge — maps per-source parsed payloads onto canonical schema objects."""

from __future__ import annotations

import json
from typing import Any

from app.schema import (
    AdverseFinding,
    AdverseMediaFindings,
    CompanyProfile,
    SanctionsScreening,
)


def merge_profile(data: CompanyProfile | None) -> CompanyProfile | None:
    return data


def merge_sanctions(data: SanctionsScreening | None) -> SanctionsScreening | None:
    return data


def merge_media(
    data: dict[str, Any] | None,
    validated: dict[str, Any],
) -> AdverseMediaFindings:
    """Combine the news payload with guard-validated extraction output."""
    findings = [
        _to_finding(f, confirmed=True) for f in validated.get("findings", [])
    ]
    unconfirmed = [
        _to_finding(f, confirmed=False)
        for f in validated.get("unconfirmed_mentions", [])
    ]

    preserved = validated.get("raw_snippets_preserved")
    return AdverseMediaFindings(
        coverage=validated.get("coverage", "none"),
        findings=findings,
        unconfirmed_mentions=unconfirmed,
        queries_used=validated.get("queries_used", []),
        raw_snippets_preserved=json.dumps(preserved, default=str) if preserved else None,
    )


def _to_finding(f: dict[str, Any], *, confirmed: bool) -> AdverseFinding:
    return AdverseFinding(
        summary=f.get("summary", ""),
        topics=f.get("topics", []),
        source_url=f.get("source_url", ""),
        source_title=f.get("source_title", ""),
        evidence_quote=f.get("evidence_quote", ""),
        matched_on=f.get("matched_on"),
        entity_confirmed=confirmed,
        found_via=f.get("found_via", "adverse_query"),
    )