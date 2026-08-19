"""Tests for the OpenSanctions adapter (Phase E)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from app.adapters.base import CompanyContext
from app.adapters.opensanctions import NEUTRAL_TOPICS, OpenSanctionsAdapter
from app.config import get_settings
from app.http import new_deadline

FIXTURES = Path(__file__).parent / "fixtures"


def _ctx(**overrides) -> CompanyContext:
    defaults = {
        "registration_number": "07784342",
        "request_id": "test-req",
        "supplied_name": "EVRAZ PLC",
    }
    defaults.update(overrides)
    return CompanyContext(**defaults)


def _load_fixture(name: str) -> dict:
    raw = (FIXTURES / f"opensanctions_{name}.json").read_text()
    return json.loads(raw)["responses"][name]


@pytest.fixture
def adapter() -> OpenSanctionsAdapter:
    return OpenSanctionsAdapter()


# --- parse tests ---


class TestParseEvraz:
    async def test_match_found(self, adapter):
        raw = _load_fixture("evraz")
        screening, partial = await adapter.parse(raw, _ctx())

        assert partial is None
        assert screening.match_found is True
        assert len(screening.matches) >= 1

        evraz = next(m for m in screening.matches if m.entity_id == "NK-oGKmPxmTtKm8LBMvN4iuKi")
        assert evraz.score == 1.0
        assert evraz.caption == "Evraz Plc"
        assert "corp.public" not in evraz.topics
        assert "sanction" in evraz.topics

    async def test_neutral_topics_filtered(self, adapter):
        raw = _load_fixture("evraz")
        screening, _ = await adapter.parse(raw, _ctx())

        all_topics = set()
        for m in screening.matches:
            all_topics.update(m.topics)
        assert not all_topics.intersection(NEUTRAL_TOPICS)


class TestParseTimpson:
    async def test_no_matches(self, adapter):
        raw = _load_fixture("timpson")
        screening, partial = await adapter.parse(raw, _ctx())

        assert partial is None
        assert screening.match_found is False
        assert screening.matches == []


class TestParseThreshold:
    async def test_below_threshold_excluded(self, adapter):
        raw = {
            "results": [
                {
                    "id": "low-score",
                    "caption": "SOME OTHER PLC",
                    "score": 0.5,
                    "match": True,
                    "properties": {"topics": ["sanction"]},
                    "datasets": ["test"],
                }
            ]
        }
        screening, _ = await adapter.parse(raw, _ctx())
        assert screening.match_found is False

    async def test_match_false_excluded(self, adapter):
        raw = {
            "results": [
                {
                    "id": "no-match",
                    "caption": "SOME OTHER PLC",
                    "score": 1.0,
                    "match": False,
                    "properties": {"topics": ["sanction"]},
                    "datasets": ["test"],
                }
            ]
        }
        screening, _ = await adapter.parse(raw, _ctx())
        assert screening.match_found is False


# --- fetch_raw tests ---


class TestFetchRaw:
    @respx.mock
    async def test_success(self, adapter):
        fixture = _load_fixture("evraz")
        settings = get_settings()
        url = f"{settings.opensanctions_base_url}/match/default"

        respx.post(url).mock(
            return_value=httpx.Response(200, json={"responses": {"q": fixture}})
        )

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert "results" in raw

    @respx.mock
    async def test_empty_results(self, adapter):
        settings = get_settings()
        url = f"{settings.opensanctions_base_url}/match/default"

        respx.post(url).mock(
            return_value=httpx.Response(
                200, json={"responses": {"q": {"results": [], "status": "ok"}}}
            )
        )

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert raw["results"] == []

    @respx.mock
    async def test_429_raises_rate_limited(self, adapter):
        settings = get_settings()
        url = f"{settings.opensanctions_base_url}/match/default"

        respx.post(url).mock(return_value=httpx.Response(429, text="rate limited"))

        from app.errors import RateLimited

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            with pytest.raises(RateLimited):
                await adapter.fetch_raw(client, ctx, deadline=deadline)

    @respx.mock
    async def test_404_returns_empty_results(self, adapter):
        settings = get_settings()
        url = f"{settings.opensanctions_base_url}/match/default"

        respx.post(url).mock(return_value=httpx.Response(404))

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert raw["results"] == []
