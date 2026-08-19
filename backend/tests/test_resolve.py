"""Tests for the Resolution endpoint (Phase C)."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.resolve import ch_search, classify_results, normalise_name

CH_BASE = "https://api.company-information.service.gov.uk"

SINGLE_RESULT = {
    "items": [
        {
            "title": "EVRAZ PLC",
            "company_number": "07784342",
            "company_status": "active",
            "address_snippet": "2 Portman Street, London, W1H 6DU",
        }
    ]
}

MULTI_RESULT = {
    "items": [
        {
            "title": "TIMPSON LIMITED",
            "company_number": "00675216",
            "company_status": "active",
            "address_snippet": "1 Baker Street, London",
        },
        {
            "title": "TIMPSON GROUP LIMITED",
            "company_number": "05059720",
            "company_status": "active",
            "address_snippet": "1 Baker Street, London",
        },
    ]
}

EMPTY_RESULT = {"items": []}


# --- normalise_name ---


class TestNormaliseName:
    def test_lowercases(self):
        assert normalise_name("EVRAZ PLC") == "evraz"

    def test_strips_limited(self):
        assert normalise_name("Timson Limited") == "timson"

    def test_strips_ltd(self):
        assert normalise_name("Foo Ltd") == "foo"

    def test_strips_plc(self):
        assert normalise_name("Bar PLC") == "bar"

    def test_strips_llp(self):
        assert normalise_name("Baz LLP") == "baz"

    def test_strips_the(self):
        assert normalise_name("The Foo Bar") == "foo bar"

    def test_collapse_whitespace(self):
        assert normalise_name("  Foo   Bar  ") == "foo bar"

    def test_strip_punctuation(self):
        assert normalise_name("Foo & Co. Ltd") == "foo"

    def test_exact_match(self):
        assert normalise_name("Evraz Plc") == normalise_name("EVRAZ PLC")


# --- classify_results ---


class TestClassifyResults:
    def test_single_exact_match(self):
        results = [{"title": "EVRAZ PLC", "company_number": "07784342"}]
        resolution, candidates = classify_results(results, "evraz")
        assert resolution == "exact"
        assert len(candidates) == 1

    def test_single_near_miss_is_ambiguous(self):
        results = [{"title": "EVRAZ NORTH AMERICA PLC", "company_number": "08311287"}]
        resolution, _ = classify_results(results, "evraz")
        assert resolution == "ambiguous"

    def test_multiple_results_ambiguous(self):
        results = [
            {"title": "TIMPSON LIMITED", "company_number": "00675216"},
            {"title": "TIMPSON GROUP LIMITED", "company_number": "05059720"},
        ]
        resolution, candidates = classify_results(results, "timpson")
        assert resolution == "ambiguous"
        assert len(candidates) == 2

    def test_no_results_none(self):
        resolution, candidates = classify_results([], "nonexistent")
        assert resolution == "none"
        assert candidates == []


# --- fetch_raw ---


class TestChSearch:
    @respx.mock
    async def test_success(self):
        url = f"{CH_BASE}/search/companies"

        respx.get(url).mock(return_value=httpx.Response(200, json=SINGLE_RESULT))

        deadline = _deadline()
        async with httpx.AsyncClient() as client:
            results = await ch_search(client, "Evraz PLC", deadline=deadline)

        assert len(results) == 1
        assert results[0]["company_number"] == "07784342"

    @respx.mock
    async def test_404_raises_source_error(self):
        url = f"{CH_BASE}/search/companies"

        respx.get(url).mock(return_value=httpx.Response(404))

        from app.errors import SourceError

        deadline = _deadline()
        async with httpx.AsyncClient() as client:
            with pytest.raises(SourceError):
                await ch_search(client, "Evraz PLC", deadline=deadline)


def _deadline():
    from app.http import new_deadline

    return new_deadline(10)
