"""Tests for the News/Tavily adapter (Phase F1)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.adapters.base import CompanyContext
from app.adapters.news_tavily import NewsAdapter
from app.config import get_settings
from app.http import new_deadline

TAVILY_BASE = "https://api.tavily.com"


def _ctx(**overrides) -> CompanyContext:
    defaults = {
        "registration_number": "00502851",
        "request_id": "test-req",
        "supplied_name": "GREGGS PLC",
    }
    defaults.update(overrides)
    return CompanyContext(**defaults)


@pytest.fixture
def adapter() -> NewsAdapter:
    return NewsAdapter()


# --- parse tests ---


class TestParse:
    async def test_deduplicates_by_url(self, adapter):
        raw = {
            "all_results": {
                "neutral_query": [
                    {"title": "T1", "content": "C1", "url": "https://a.com"},
                    {"title": "T2", "content": "C2", "url": "https://b.com"},
                ],
                "adverse_query": [
                    {"title": "T3", "content": "C3", "url": "https://a.com"},  # duplicate
                    {"title": "T4", "content": "C4", "url": "https://c.com"},
                ],
            },
            "queries_used": ['"GREGGS PLC"', '"GREGGS PLC" (fraud)'],
        }
        result, partial = await adapter.parse(raw, _ctx())

        assert partial is None
        assert len(result["snippets"]) == 3
        assert result["coverage"] == "found"

    async def test_empty_results(self, adapter):
        raw = {"all_results": {}, "queries_used": []}
        result, partial = await adapter.parse(raw, _ctx())

        assert result["coverage"] == "none"
        assert result["snippets"] == []

    async def test_caps_at_limit(self, adapter):
        items = [
            {"title": f"T{i}", "content": f"C{i}", "url": f"https://{i}.com"}
            for i in range(12)
        ]
        raw = {"all_results": {"neutral_query": items}, "queries_used": []}
        result, _ = await adapter.parse(raw, _ctx())

        assert len(result["snippets"]) == 8  # default news_snippet_limit


# --- fetch_raw tests ---


class TestFetchRaw:
    @respx.mock
    async def test_success(self, adapter):
        settings = get_settings()
        url = f"{settings.tavily_base_url}/search"

        respx.post(url).mock(
            return_value=httpx.Response(
                200,
                json={
                    "results": [
                        {"title": "T1", "content": "C1", "url": "https://a.com"}
                    ]
                },
            )
        )

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert "all_results" in raw
        assert "neutral_query" in raw["all_results"]

    @respx.mock
    async def test_no_name_returns_empty(self, adapter):
        ctx = CompanyContext(
            registration_number="00502851",
            request_id="test-req",
        )
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert raw["results"] == []

    @respx.mock
    async def test_429_raises_rate_limited(self, adapter):
        settings = get_settings()
        url = f"{settings.tavily_base_url}/search"

        respx.post(url).mock(return_value=httpx.Response(429, text="rate limited"))

        from app.errors import RateLimited

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            with pytest.raises(RateLimited):
                await adapter.fetch_raw(client, ctx, deadline=deadline)
