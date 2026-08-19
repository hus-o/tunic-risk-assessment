"""Tests for the assessment orchestrator (Phase G9).

The orchestrator's only dependency points are `adapters_for` (source fan-out) and the LLM
functions, so each test injects fakes at exactly those seams. Everything else — merge, scoring,
SSE event shape, deadline — runs for real.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.adapters.base import CompanyContext, SourceFetch
from app.orchestrator import run_assessment
from app.schema import (
    CompanyProfile,
    FailureReason,
    FilingSignals,
    SourceName,
    SourceResult,
    SourceStatus,
)


def _ctx(**overrides) -> CompanyContext:
    defaults = {
        "registration_number": "00502851",
        "request_id": "test-req",
        "supplied_name": "GREGGS PLC",
    }
    defaults.update(overrides)
    return CompanyContext(**defaults)


def _result(
    name: SourceName,
    status: SourceStatus,
    *,
    reason: FailureReason | None = None,
    from_cache: bool = False,
) -> SourceResult:
    return SourceResult(
        source=name,
        status=status,
        reason=reason,
        fetched_at=datetime.now(UTC),
        from_cache=from_cache,
    )


class _FakeAdapter:
    """A scripted adapter: returns whatever the test feeds it, records calls."""

    def __init__(self, name: SourceName, fetch: SourceFetch | None = None):
        self.name = name
        self._fetch = fetch
        self.calls: list[dict] = []

    async def fetch(self, client, ctx, *, deadline, refresh=False) -> SourceFetch:
        self.calls.append({"ctx": ctx, "refresh": refresh})
        if self._fetch is None:
            return SourceFetch(
                result=_result(
                    name=self.name, status=SourceStatus.FAILED, reason=FailureReason.NO_DATA
                )
            )
        return self._fetch


def _active_profile() -> CompanyProfile:
    return CompanyProfile(
        company_name="GREGS PLC",
        registration_number="00502851",
        company_status="active",
        company_type="ltd",
        registered_address="1 Main Street",
        filings=FilingSignals(incorporation_date=None, age_months=120),
        officers=[],
    )


def _run_events(monkeypatch, adapters: list[SourceFetch], *, refresh=False, **ctx_overrides):
    """Run the pipeline with scripted adapter outcomes and no real LLM calls."""
    import app.orchestrator as orch

    fakes = [f for f in adapters]
    counter = {"n": 0}

    async def _fake_extract(client, *, ctx, snippets, deadline):
        return {"coverage": "none", "findings": [], "unconfirmed_mentions": []}

    async def _fake_synthesize(client, *, tier, points, breakdown, context, deadline):
        return f"{tier} ({points} points)"

    monkeypatch.setattr(orch, "adapters_for", lambda jurisdiction: fakes)
    monkeypatch.setattr(orch, "extract_adverse_media", _fake_extract)
    monkeypatch.setattr(orch, "synthesize_narrative", _fake_synthesize)

    async def _collect():
        events = []
        async for event in run_assessment(_ctx(**ctx_overrides), refresh=refresh):
            events.append(event)
        return events

    return counter, _collect()


class TestAllSucceed:
    async def test_finalized_with_expected_shape(self, monkeypatch):
        profile = _active_profile()
        adapters = [
            _FakeAdapter(
                SourceName.COMPANIES_HOUSE,
                SourceFetch(
                    result=_result(SourceName.COMPANIES_HOUSE, SourceStatus.SUCCEEDED), data=profile
                ),
            ),
            _FakeAdapter(
                SourceName.OPENSANCTIONS,
                SourceFetch(
                    result=_result(SourceName.OPENSANCTIONS, SourceStatus.SUCCEEDED), data=None
                ),
            ),
            _FakeAdapter(
                SourceName.NEWS,
                SourceFetch(
                    result=_result(SourceName.NEWS, SourceStatus.SUCCEEDED),
                    data={"snippets": [], "coverage": "none"},
                ),
            ),
        ]
        _, collect = _run_events(monkeypatch, adapters)

        events = await collect
        names = [e["event"] for e in events]
        assert names == ["started", "source", "source", "source", "finalized"]

        final = events[-1]
        import json

        payload = json.loads(final["data"])
        assert payload["risk_tier"] == "low"
        assert payload["risk_points"] == 0
        assert len(payload["sources"]) == 3
        assert all(s["status"] == "succeeded" for s in payload["sources"])


class TestCoreFailure:
    async def test_ch_failure_is_insufficient_data(self, monkeypatch):
        adapters = [
            _FakeAdapter(
                SourceName.COMPANIES_HOUSE,
                SourceFetch(
                    result=_result(
                        SourceName.COMPANIES_HOUSE,
                        SourceStatus.FAILED,
                        reason=FailureReason.NO_DATA,
                    )
                ),
            ),
            _FakeAdapter(
                SourceName.OPENSANCTIONS,
                SourceFetch(result=_result(SourceName.OPENSANCTIONS, SourceStatus.SUCCEEDED)),
            ),
        ]
        _, collect = _run_events(monkeypatch, adapters)

        events = await collect
        import json

        payload = json.loads(events[-1]["data"])
        assert payload["risk_tier"] == "insufficient_data"

    async def test_opensanctions_failure_is_insufficient_data(self, monkeypatch):
        adapters = [
            _FakeAdapter(
                SourceName.COMPANIES_HOUSE,
                SourceFetch(result=_result(SourceName.COMPANIES_HOUSE, SourceStatus.SUCCEEDED)),
            ),
            _FakeAdapter(
                SourceName.OPENSANCTIONS,
                SourceFetch(
                    result=_result(
                        SourceName.OPENSANCTIONS, SourceStatus.FAILED, reason=FailureReason.NO_DATA
                    )
                ),
            ),
        ]
        _, collect = _run_events(monkeypatch, adapters)

        events = await collect
        import json

        payload = json.loads(events[-1]["data"])
        assert payload["risk_tier"] == "insufficient_data"


class TestDissolved:
    async def test_dissolved_high_with_notice(self, monkeypatch):
        profile = _active_profile()
        profile = profile.model_copy(update={"company_status": "dissolved"})
        adapters = [
            _FakeAdapter(
                SourceName.COMPANIES_HOUSE,
                SourceFetch(
                    result=_result(SourceName.COMPANIES_HOUSE, SourceStatus.SUCCEEDED), data=profile
                ),
            ),
            _FakeAdapter(
                SourceName.OPENSANCTIONS,
                SourceFetch(result=_result(SourceName.OPENSANCTIONS, SourceStatus.SUCCEEDED)),
            ),
            _FakeAdapter(
                SourceName.NEWS,
                SourceFetch(
                    result=_result(SourceName.NEWS, SourceStatus.SUCCEEDED),
                    data={"snippets": [], "coverage": "none"},
                ),
            ),
        ]
        _, collect = _run_events(monkeypatch, adapters)

        events = await collect
        import json

        payload = json.loads(events[-1]["data"])
        assert payload["risk_tier"] == "high"
        assert payload["blocking_notice"] is not None
        assert "dissolved" in payload["blocking_notice"].lower()


class TestRefresh:
    async def test_refresh_passed_through_to_adapters(self, monkeypatch):
        profile = _active_profile()
        adapters = [
            _FakeAdapter(
                SourceName.COMPANIES_HOUSE,
                SourceFetch(
                    result=_result(SourceName.COMPANIES_HOUSE, SourceStatus.SUCCEEDED), data=profile
                ),
            ),
            _FakeAdapter(
                SourceName.OPENSANCTIONS,
                SourceFetch(result=_result(SourceName.OPENSANCTIONS, SourceStatus.SUCCEEDED)),
            ),
            _FakeAdapter(
                SourceName.NEWS,
                SourceFetch(
                    result=_result(SourceName.NEWS, SourceStatus.SUCCEEDED),
                    data={"snippets": [], "coverage": "none"},
                ),
            ),
        ]
        _, collect = _run_events(monkeypatch, adapters, refresh=True)

        await collect
        for adapter in adapters:
            assert adapter.calls and all(c["refresh"] is True for c in adapter.calls)

    async def test_non_refresh_passes_false(self, monkeypatch):
        profile = _active_profile()
        adapters = [
            _FakeAdapter(
                SourceName.COMPANIES_HOUSE,
                SourceFetch(
                    result=_result(SourceName.COMPANIES_HOUSE, SourceStatus.SUCCEEDED), data=profile
                ),
            ),
            _FakeAdapter(
                SourceName.OPENSANCTIONS,
                SourceFetch(result=_result(SourceName.OPENSANCTIONS, SourceStatus.SUCCEEDED)),
            ),
        ]
        _, collect = _run_events(monkeypatch, adapters)

        await collect
        for adapter in adapters:
            assert adapter.calls and all(c["refresh"] is False for c in adapter.calls)


class TestDeadline:
    async def test_finalizes_even_when_adapter_ignores_deadline(self, monkeypatch):
        """A hung adapter must not prevent the finalized event — the orchestrator is not
        responsible for an adapter ignoring its deadline, but it must not crash doing so."""

        class _SlowAdapter(_FakeAdapter):
            async def fetch(self, client, ctx, *, deadline, refresh=False):
                import asyncio

                await asyncio.sleep(0.05)
                return SourceFetch(
                    result=_result(SourceName.COMPANIES_HOUSE, SourceStatus.SUCCEEDED),
                    data=_active_profile(),
                )

        adapters = [_SlowAdapter(SourceName.COMPANIES_HOUSE)]
        import app.orchestrator as orch

        async def _fake_extract(client, *, ctx, snippets, deadline):
            return {"coverage": "none", "findings": []}

        async def _fake_synthesize(client, *, tier, points, breakdown, context, deadline):
            return f"{tier}"

        monkeypatch.setattr(orch, "adapters_for", lambda jurisdiction: adapters)
        monkeypatch.setattr(orch, "extract_adverse_media", _fake_extract)
        monkeypatch.setattr(orch, "synthesize_narrative", _fake_synthesize)

        events = []
        async for event in run_assessment(_ctx(), refresh=False):
            events.append(event)

        assert events[-1]["event"] == "finalized"
