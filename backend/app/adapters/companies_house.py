"""Companies House adapter: profile, officers, and per-director appointment counts."""

from __future__ import annotations

import asyncio
import datetime
from typing import Any

import httpx

from app.adapters.base import BaseAdapter, CompanyContext, register
from app.config import get_settings
from app.errors import DeadlineExceeded, NotFound, SourceError
from app.http import check_deadline, request_json
from app.schema import (
    CompanyProfile,
    FilingSignals,
    Officer,
    SourceName,
)

# Director-family roles scored for overlap; secretaries are excluded.
DIRECTOR_FAMILY_ROLES = frozenset({
    "director",
    "director-resigned",
    "nominee-director",
    "nominee-director-resigned",
    "corporate-director",
    "corporate-director-resigned",
})

EXCLUDED_ROLES = frozenset({
    "secretary",
    "secretary-resigned",
    "corporate-secretary",
    "corporate-secretary-resigned",
})


def _extract_officer_id(officer: dict) -> str | None:
    link = officer.get("links", {}).get("officer", {}).get("appointments", "")
    if not link:
        link = officer.get("links", {}).get("officer_appointments", "")
    parts = link.strip("/").split("/")
    # Path is /officers/{oid}/appointments — oid is second-to-last.
    return parts[-2] if len(parts) >= 2 and parts[-1] == "appointments" else None


def _format_address(addr: dict) -> str:
    parts = [
        addr.get("premises", ""),
        addr.get("address_line_1", ""),
        addr.get("address_line_2", ""),
        addr.get("locality", ""),
        addr.get("region", ""),
        addr.get("postal_code", ""),
    ]
    return ", ".join(p for p in parts if p).strip(", ")


def _is_active_officer(officer: dict) -> bool:
    return not officer.get("resigned_on")


def _is_director_family(officer: dict) -> bool:
    return officer.get("officer_role", "") in DIRECTOR_FAMILY_ROLES


def _parse_filing_signals(profile: dict) -> FilingSignals:
    incorporation = profile.get("date_of_creation")
    inc_date = (
        datetime.date.fromisoformat(incorporation) if incorporation else None
    )
    age_months = None
    too_new = False
    if inc_date:
        delta = datetime.date.today() - inc_date
        age_months = delta.days // 30
        too_new = age_months < get_settings().new_company_months

    accounts = profile.get("accounts", {})
    confirmation = profile.get("confirmation_statement", {})

    return FilingSignals(
        incorporation_date=inc_date,
        age_months=age_months,
        accounts_overdue=accounts.get("overdue", False),
        confirmation_overdue=confirmation.get("overdue", False),
        too_new_to_have_filed=too_new,
    )


class CompaniesHouseAdapter(BaseAdapter):
    name = SourceName.COMPANIES_HOUSE
    is_core = True
    cache_ttl = get_settings().ttl_companies_house

    async def fetch_raw(
        self,
        client: httpx.AsyncClient,
        ctx: CompanyContext,
        *,
        deadline: float,
    ) -> dict[str, Any]:
        """Fetch profile, officers, and appointment counts."""
        settings = get_settings()
        base = settings.companies_house_base_url
        auth = (settings.companies_house_api_key, "")
        num = ctx.registration_number

        check_deadline(deadline)
        profile_task = asyncio.create_task(
            request_json(client, "GET", f"{base}/company/{num}", deadline=deadline, auth=auth)
        )
        officers_task = asyncio.create_task(
            request_json(
                client,
                "GET",
                f"{base}/company/{num}/officers",
                deadline=deadline,
                auth=auth,
                params={"items_per_page": 100},
            )
        )

        profile_raw, officers_raw = await asyncio.gather(profile_task, officers_task)

        if profile_raw is None:
            raise NotFound(f"company {num} not found")

        all_officers = officers_raw.get("items", []) if officers_raw else []
        active_directors = [
            o for o in all_officers if _is_active_officer(o) and _is_director_family(o)
        ]

        ceiling = settings.officer_fetch_ceiling
        truncated = len(active_directors) > ceiling
        directors_to_count = active_directors[:ceiling]

        semaphore = asyncio.Semaphore(settings.officer_fetch_concurrency)
        appointment_results: dict[str, dict] = {}

        async def _fetch_appointment(oid: str) -> None:
            async with semaphore:
                check_deadline(deadline)
                try:
                    data = await request_json(
                        client,
                        "GET",
                        f"{base}/officers/{oid}/appointments",
                        deadline=deadline,
                        auth=auth,
                        params={"items_per_page": 50},
                    )
                    if data is not None:
                        appointment_results[oid] = data
                except (SourceError, DeadlineExceeded):
                    pass  # one officer failing must not fail the whole adapter

        officer_ids = []
        for officer in directors_to_count:
            oid = _extract_officer_id(officer)
            if oid:
                officer_ids.append((oid, officer))

        tasks = [_fetch_appointment(oid) for oid, _ in officer_ids]
        if tasks:
            await asyncio.gather(*tasks)

        return {
            "profile": profile_raw,
            "officers": officers_raw,
            "appointments": appointment_results,
            "officer_ids": [(oid, off) for oid, off in officer_ids],
            "truncated": truncated,
        }

    async def parse(
        self, raw: Any, ctx: CompanyContext
    ) -> tuple[CompanyProfile, str | None]:
        profile_raw = raw["profile"]
        appointments = raw.get("appointments", {})
        officer_ids = raw.get("officer_ids", [])
        truncated = raw.get("truncated", False)

        addr = _format_address(profile_raw.get("registered_office_address", {}))
        filings = _parse_filing_signals(profile_raw)

        officers = []
        for oid, officer in officer_ids:
            apps = appointments.get(oid)
            active_count = None
            count_basis = "unavailable"
            if apps is not None:
                raw_ac = apps.get("active_count", 0)
                active_count = max(0, raw_ac - 1)  # active_count includes this company
                count_basis = "active"

            officers.append(
                Officer(
                    name=officer.get("name", ""),
                    officer_role=officer.get("officer_role", ""),
                    appointed_on=(
                        datetime.date.fromisoformat(officer["appointed_on"])
                        if officer.get("appointed_on")
                        else None
                    ),
                    is_corporate=officer.get("is_corporate_officer", False),
                    other_appointments=active_count,
                    count_basis=count_basis,
                )
            )

        partial_detail = None
        if truncated:
            partial_detail = (
                f"officer count exceeded ceiling of {get_settings().officer_fetch_ceiling}; "
                f"counts are incomplete"
            )

        company = CompanyProfile(
            company_name=profile_raw.get("company_name", ""),
            registration_number=ctx.registration_number,
            company_status=profile_raw.get("company_status"),
            company_type=profile_raw.get("type"),
            registered_address=addr or None,
            has_insolvency_history=profile_raw.get("has_insolvency_history", False),
            undeliverable_registered_office_address=profile_raw.get(
                "undeliverable_registered_office_address", False
            ),
            registered_office_is_in_dispute=profile_raw.get(
                "registered_office_is_in_dispute", False
            ),
            filings=filings,
            officers=officers,
            officers_truncated=truncated,
        )

        return company, partial_detail


register("GB", CompaniesHouseAdapter)
