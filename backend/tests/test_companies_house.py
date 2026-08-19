"""Tests for the Companies House adapter.

Uses respx to mock httpx calls. Fixture data derived from Phase A probes.
"""

from __future__ import annotations

import datetime

import httpx
import pytest
import respx

from app.adapters.base import CompanyContext
from app.adapters.companies_house import (
    CompaniesHouseAdapter,
    _extract_officer_id,
    _format_address,
    _is_active_officer,
    _is_director_family,
)
from app.config import get_settings
from app.http import new_deadline
from app.schema import CompanyProfile, SourceName

CH_BASE = get_settings().companies_house_base_url


def _ctx(reg: str = "00000001", name: str = "Test Company") -> CompanyContext:
    return CompanyContext(registration_number=reg, request_id="test-req", supplied_name=name)


# ---------------------------------------------------------------------------
# Minimal fixtures
# ---------------------------------------------------------------------------

PROFILE = {
    "company_name": "TEST COMPANY LIMITED",
    "company_number": "00000001",
    "company_status": "active",
    "type": "private-limited-with-shares",
    "date_of_creation": "2020-01-15",
    "registered_office_address": {
        "address_line_1": "1 Test Street",
        "locality": "London",
        "postal_code": "SW1A 1AA",
    },
    "has_insolvency_history": False,
    "undeliverable_registered_office_address": False,
    "registered_office_is_in_dispute": False,
    "accounts": {"overdue": False},
    "confirmation_statement": {"overdue": False},
}

OFFICERS_LIST = {
    "items": [
        {
            "name": "DOE, John",
            "officer_role": "director",
            "appointed_on": "2020-01-15",
            "is_corporate_officer": False,
            "links": {"officer": {"appointments": "/officers/OID001/appointments"}},
        },
        {
            "name": "SMITH, Jane",
            "officer_role": "secretary",
            "appointed_on": "2020-01-15",
            "is_corporate_officer": False,
            "links": {"officer": {"appointments": "/officers/OID002/appointments"}},
        },
    ],
    "active_count": 2,
    "total_results": 2,
}

def _apt(co_name: str, addr_line: str, city: str, postcode: str, resigned: str | None = None):
    """Shorthand for an appointment item."""
    return {
        "appointed_to": {"company_name": co_name, "resigned_on": resigned},
        "address": {"address_line_1": addr_line, "locality": city, "postal_code": postcode},
    }


APPOINTMENTS_OID001 = {
    "active_count": 4,
    "items": [
        _apt("TEST COMPANY LIMITED", "1 Test Street", "London", "SW1A 1AA"),
        _apt("OTHER COMPANY A LTD", "2 Other Street", "Leeds", "LS1 1AA"),
        _apt("OTHER COMPANY B LTD", "3 Another Street", "Manchester", "M1 1AA"),
        _apt("OLD COMPANY C LTD", "4 Old Street", "Bristol", "BS1 1AA", resigned="2022-06-01"),
    ],
}


# ---------------------------------------------------------------------------
# Unit tests for helpers
# ---------------------------------------------------------------------------


class TestExtractOfficerId:
    def test_nested_link(self):
        officer = {"links": {"officer": {"appointments": "/officers/ABC123/appointments"}}}
        assert _extract_officer_id(officer) == "ABC123"

    def test_flat_link(self):
        officer = {"links": {"officer_appointments": "/officers/XYZ789/appointments"}}
        assert _extract_officer_id(officer) == "XYZ789"

    def test_no_link(self):
        assert _extract_officer_id({"links": {}}) is None

    def test_empty_links(self):
        assert _extract_officer_id({}) is None


class TestFormatAddress:
    def test_full_address(self):
        addr = {
            "premises": "Timpson House",
            "address_line_1": "Claverton Road",
            "locality": "Manchester",
            "postal_code": "M23 9TT",
        }
        result = _format_address(addr)
        assert "Timpson House" in result
        assert "Claverton Road" in result
        assert "Manchester" in result
        assert "M23 9TT" in result

    def test_empty_address(self):
        assert _format_address({}) == ""


class TestIsActiveOfficer:
    def test_active(self):
        assert _is_active_officer({"name": "Test"}) is True

    def test_resigned(self):
        assert _is_active_officer({"resigned_on": "2023-01-01"}) is False


class TestIsDirectorFamily:
    def test_director(self):
        assert _is_director_family({"officer_role": "director"}) is True

    def test_nominee_director(self):
        assert _is_director_family({"officer_role": "nominee-director"}) is True

    def test_secretary(self):
        assert _is_director_family({"officer_role": "secretary"}) is False

    def test_corporate_secretary(self):
        assert _is_director_family({"officer_role": "corporate-secretary"}) is False


# ---------------------------------------------------------------------------
# Parse tests (no HTTP)
# ---------------------------------------------------------------------------


def _make_raw(
    profile=None,
    officers=None,
    appointments=None,
    officer_ids=None,
    truncated=False,
):
    return {
        "profile": profile or PROFILE,
        "officers": officers or OFFICERS_LIST,
        "appointments": appointments or {},
        "officer_ids": officer_ids or [],
        "truncated": truncated,
    }


@pytest.fixture
def adapter():
    return CompaniesHouseAdapter()


class TestParse:
    async def test_basic_profile(self, adapter):
        raw = _make_raw(
            appointments={"OID001": APPOINTMENTS_OID001},
            officer_ids=[("OID001", OFFICERS_LIST["items"][0])],
        )
        company, partial = await adapter.parse(raw, _ctx())

        assert isinstance(company, CompanyProfile)
        assert company.company_name == "TEST COMPANY LIMITED"
        assert company.registration_number == "00000001"
        assert company.company_status == "active"
        assert company.registered_address == "1 Test Street, London, SW1A 1AA"
        assert company.has_insolvency_history is False
        assert company.filings.incorporation_date == datetime.date(2020, 1, 15)
        assert company.filings.accounts_overdue is False
        assert partial is None

    async def test_officer_count_subtracts_self(self, adapter):
        raw = _make_raw(
            appointments={"OID001": APPOINTMENTS_OID001},
            officer_ids=[("OID001", OFFICERS_LIST["items"][0])],
        )
        company, _ = await adapter.parse(raw, _ctx())
        assert len(company.officers) == 1
        # active_count=4 minus 1 self = 3 external
        assert company.officers[0].other_appointments == 3
        assert company.officers[0].count_basis == "active"

    async def test_secretary_excluded(self, adapter):
        raw = _make_raw(officer_ids=[])
        company, _ = await adapter.parse(raw, _ctx())
        assert len(company.officers) == 0

    async def test_truncated_marks_partial(self, adapter):
        raw = _make_raw(
            appointments={"OID001": APPOINTMENTS_OID001},
            officer_ids=[("OID001", OFFICERS_LIST["items"][0])],
            truncated=True,
        )
        company, partial = await adapter.parse(raw, _ctx())
        assert company.officers_truncated is True
        assert partial is not None
        assert "ceiling" in partial

    async def test_insolvency_and_overdue(self, adapter):
        profile = {
            **PROFILE,
            "has_insolvency_history": True,
            "accounts": {"overdue": True},
            "confirmation_statement": {"overdue": True},
        }
        raw = _make_raw(profile=profile, officer_ids=[])
        company, _ = await adapter.parse(raw, _ctx())
        assert company.has_insolvency_history is True
        assert company.filings.accounts_overdue is True
        assert company.filings.confirmation_overdue is True


# ---------------------------------------------------------------------------
# FetchRaw tests (mocked HTTP)
# ---------------------------------------------------------------------------


class TestFetchRaw:
    @respx.mock
    async def test_success(self, adapter):
        respx.get(f"{CH_BASE}/company/00000001").mock(
            return_value=httpx.Response(200, json=PROFILE)
        )
        respx.get(f"{CH_BASE}/company/00000001/officers").mock(
            return_value=httpx.Response(200, json=OFFICERS_LIST)
        )
        respx.get(f"{CH_BASE}/officers/OID001/appointments").mock(
            return_value=httpx.Response(200, json=APPOINTMENTS_OID001)
        )

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert raw["profile"]["company_name"] == "TEST COMPANY LIMITED"
        assert "OID001" in raw["appointments"]
        assert raw["truncated"] is False

    @respx.mock
    async def test_404_raises_not_found(self, adapter):
        respx.get(f"{CH_BASE}/company/99999999").mock(
            return_value=httpx.Response(404)
        )
        from app.errors import NotFound

        ctx = _ctx(reg="99999999")
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            with pytest.raises(NotFound):
                await adapter.fetch_raw(client, ctx, deadline=deadline)

    @respx.mock
    async def test_appointment_failure_doesnt_kill_adapter(self, adapter):
        respx.get(f"{CH_BASE}/company/00000001").mock(
            return_value=httpx.Response(200, json=PROFILE)
        )
        respx.get(f"{CH_BASE}/company/00000001/officers").mock(
            return_value=httpx.Response(200, json=OFFICERS_LIST)
        )
        respx.get(f"{CH_BASE}/officers/OID001/appointments").mock(
            return_value=httpx.Response(500)
        )

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            raw = await adapter.fetch_raw(client, ctx, deadline=deadline)

        assert raw["profile"]["company_name"] == "TEST COMPANY LIMITED"
        assert "OID001" not in raw["appointments"]

    @respx.mock
    async def test_end_to_end(self, adapter, monkeypatch):
        """Full fetch → parse round trip with cache mocked out."""
        import app.cache as cache_mod

        async def _mock_get(key):
            return None

        async def _mock_put(key, value, ttl):
            return datetime.datetime.now(datetime.UTC)

        monkeypatch.setattr(cache_mod, "get", _mock_get)
        monkeypatch.setattr(cache_mod, "put", _mock_put)

        respx.get(f"{CH_BASE}/company/00000001").mock(
            return_value=httpx.Response(200, json=PROFILE)
        )
        respx.get(f"{CH_BASE}/company/00000001/officers").mock(
            return_value=httpx.Response(200, json=OFFICERS_LIST)
        )
        respx.get(f"{CH_BASE}/officers/OID001/appointments").mock(
            return_value=httpx.Response(200, json=APPOINTMENTS_OID001)
        )

        ctx = _ctx()
        deadline = new_deadline(10)
        async with httpx.AsyncClient() as client:
            fetch = await adapter.fetch(client, ctx, deadline=deadline)

        assert fetch.result.source == SourceName.COMPANIES_HOUSE
        assert fetch.result.status.value == "succeeded"
        assert isinstance(fetch.data, CompanyProfile)
        assert fetch.data.company_name == "TEST COMPANY LIMITED"
        assert len(fetch.data.officers) == 1
        assert fetch.data.officers[0].other_appointments == 3
