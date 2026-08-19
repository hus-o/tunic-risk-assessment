"""Assessment orchestrator — fan-out under one deadline, SSE streaming, scoring."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import httpx

from app.adapters.base import CompanyContext, adapters_for
from app.config import get_settings
from app.http import new_deadline
from app.llm.extraction import extract_adverse_media
from app.llm.guards import validate_findings
from app.llm.synthesis import synthesize_narrative
from app.merge import merge_media, merge_profile, merge_sanctions
from app.schema import (
    AdverseMediaFindings,
    CompanyRiskProfile,
    SourceName,
    SourceResult,
)
from app.scoring import completeness_score, compute_risk

LOG = logging.getLogger(__name__)


async def _fetch_all(
    client: httpx.AsyncClient,
    ctx: CompanyContext,
    deadline: float,
    refresh: bool = False,
) -> tuple[dict[SourceName, SourceResult], dict[SourceName, Any]]:
    """Fan-out to registered adapters. Returns per-source outcomes plus parsed fetches."""
    adapters = adapters_for(ctx.jurisdiction)
    if not adapters:
        return {}, {}

    async def _run_adapter(adapter):
        try:
            fetch = await adapter.fetch(client, ctx, deadline=deadline, refresh=refresh)
            return adapter.name, fetch
        except Exception:
            LOG.exception("adapter %s unexpectedly raised", adapter.name)
            return adapter.name, None

    results = await asyncio.gather(
        *[_run_adapter(a) for a in adapters], return_exceptions=True
    )

    out: dict[SourceName, SourceResult] = {}
    fetches: dict[SourceName, Any] = {}
    for result in results:
        if isinstance(result, Exception):
            continue
        name, fetch = result
        if fetch is not None:
            out[name] = fetch.result
            fetches[name] = fetch

    return out, fetches


def _build_synthesis_context(profile, sanctions, media) -> str:
    """Fact-only source summary for the synthesis prompt."""
    parts: list[str] = []

    if profile:
        parts.append(f"Company: {profile.company_name} ({profile.company_status})")
        parts.append(
            f"Type: {profile.company_type}, "
            f"incorporated: {profile.filings.incorporation_date}"
        )

    if sanctions and sanctions.matches:
        parts.append(f"Sanctions: {len(sanctions.matches)} match(es)")
        for m in sanctions.matches[:3]:
            parts.append(f"  - {m.caption} (score {m.score:.2f})")

    if media and media.findings:
        parts.append(f"Adverse media: {len(media.findings)} confirmed finding(s)")
        for f in media.findings[:3]:
            parts.append(f"  - {f.summary}")

    return "\n".join(parts)


async def run_assessment(
    ctx: CompanyContext,
    *,
    refresh: bool = False,
) -> AsyncIterator[dict]:
    """Yield SSE events for the full assessment."""
    settings = get_settings()
    deadline = new_deadline(settings.assessment_deadline_seconds)
    request_id = ctx.request_id

    yield _sse("started", {"request_id": request_id})

    async with httpx.AsyncClient() as client:
        source_results, fetches = await _fetch_all(client, ctx, deadline, refresh)

        for _name, fetch in fetches.items():
            result = fetch.result
            event_data = result.model_dump(mode="json")
            payload = fetch.data
            if hasattr(payload, "model_dump"):
                payload = payload.model_dump(mode="json")
            event_data["data"] = payload
            yield _sse("source", event_data)

        profile = None
        sanctions = None
        media_raw = None
        snippets: list[dict] = []

        for name, fetch in fetches.items():
            if name == SourceName.COMPANIES_HOUSE and fetch.data:
                profile = fetch.data
            elif name == SourceName.OPENSANCTIONS and fetch.data:
                sanctions = fetch.data
            elif name == SourceName.NEWS and fetch.data:
                media_raw = fetch.data
                snippets = fetch.data.get("snippets", [])

        if snippets:
            try:
                extraction = await extract_adverse_media(
                    client, ctx=ctx, snippets=snippets, deadline=deadline
                )
                validated = validate_findings(extraction, ctx, snippets)
                media = merge_media(media_raw or {}, validated)
            except Exception:
                LOG.exception("news extraction failed")
                media = AdverseMediaFindings(coverage="none")
        else:
            media = AdverseMediaFindings(
                coverage="none" if media_raw is None else "found"
            )

        tier, points, breakdown, blocking_notice = compute_risk(
            merge_profile(profile),
            merge_sanctions(sanctions),
            media,
            list(source_results.values()),
        )
        completeness = completeness_score(
            profile, sanctions, media, list(source_results.values())
        )

        context = _build_synthesis_context(profile, sanctions, media)
        narrative = await synthesize_narrative(
            client,
            tier=tier,
            points=points,
            breakdown=breakdown,
            context=context,
            deadline=deadline,
        )

    name_mismatch = None
    if profile and ctx.supplied_name:
        supplied = ctx.supplied_name.upper().strip()
        legal = profile.company_name.upper().strip()
        if supplied != legal:
            name_mismatch = (
                f"You searched for '{ctx.supplied_name}' "
                f"but the legal name is '{profile.company_name}'"
            )

    risk_profile = CompanyRiskProfile(
        request_id=request_id,
        generated_at=datetime.now(UTC),
        input_echo={
            "company_name": ctx.supplied_name,
            "registration_number": ctx.registration_number,
        },
        name_mismatch_warning=name_mismatch,
        profile=merge_profile(profile),
        sanctions=merge_sanctions(sanctions),
        adverse_media=media,
        sources=list(source_results.values()),
        risk_tier=tier,
        risk_points=points,
        risk_breakdown=breakdown,
        blocking_notice=blocking_notice,
        completeness_score=completeness,
        narrative=narrative,
        model_ids={
            "extraction": settings.model_extraction,
            "synthesis": settings.model_synthesis,
        },
        prompt_versions={
            "extraction": "extraction_v1",
            "synthesis": "synthesis_v1",
        },
    )

    yield _sse("finalized", risk_profile.model_dump(mode="json"))


def _sse(event: str, data: dict | str) -> dict:
    if isinstance(data, str):
        payload = data
    else:
        payload = json.dumps(data, default=str)
    return {"event": event, "data": payload}