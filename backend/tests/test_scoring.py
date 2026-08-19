"""Tests for scoring module (Phase G4)."""

from __future__ import annotations

from app.schema import (
    AdverseFinding,
    AdverseMediaFindings,
    CompanyProfile,
    FailureReason,
    FilingSignals,
    Officer,
    SanctionsMatch,
    SanctionsScreening,
    SourceName,
    SourceResult,
    SourceStatus,
)
from app.scoring import _check_core_usable, completeness_score, compute_risk


def _profile(**overrides) -> CompanyProfile:
    defaults = {
        "company_name": "TEST CO",
        "registration_number": "00000001",
        "company_status": "active",
        "company_type": "ltd",
        "has_insolvency_history": False,
        "undeliverable_registered_office_address": False,
        "registered_office_is_in_dispute": False,
        "filings": FilingSignals(),
        "officers": [],
    }
    defaults.update(overrides)
    return CompanyProfile(**defaults)


def _source(name: str, status: SourceStatus) -> SourceResult:
    return SourceResult(
        source=SourceName(name),
        status=status,
        reason=FailureReason.NO_DATA if status == SourceStatus.FAILED else None,
    )


class TestCheckCoreUsable:
    def test_all_succeeded(self):
        sources = [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ]
        assert _check_core_usable(sources) is True

    def test_one_failed(self):
        sources = [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.FAILED),
        ]
        assert _check_core_usable(sources) is False

    def test_partial_is_usable(self):
        sources = [
            _source("companies_house", SourceStatus.PARTIAL),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ]
        assert _check_core_usable(sources) is True


class TestDissolved:
    def test_dissolved_overrides_high(self):
        profile = _profile(company_status="dissolved")
        tier, points, signals, notice = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert tier == "high"
        assert notice is not None
        assert "dissolved" in notice.lower()

    def test_liquidation_scores_five(self):
        profile = _profile(company_status="liquidation")
        tier, points, signals, notice = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 5
        assert any(s.signal == "status:liquidation" for s in signals)


class TestFilings:
    def test_accounts_overdue(self):
        filings = FilingSignals(accounts_overdue=True)
        profile = _profile(filings=filings)
        _, points, signals, _ = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 2
        assert any(s.signal == "accounts_overdue" for s in signals)

    def test_confirmation_overdue(self):
        filings = FilingSignals(confirmation_overdue=True)
        profile = _profile(filings=filings)
        _, points, signals, _ = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 2
        assert any(s.signal == "confirmation_overdue" for s in signals)

    def test_insolvency_history_active(self):
        profile = _profile(has_insolvency_history=True, company_status="active")
        _, points, signals, _ = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 2
        assert any(s.signal == "past_insolvency" for s in signals)


class TestDirectors:
    def test_moderate_overlap(self):
        officers = [
            Officer(name="A", officer_role="director", other_appointments=6),
        ]
        profile = _profile(officers=officers)
        _, points, signals, _ = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 1
        assert any(s.signal == "moderate_director_overlap" for s in signals)

    def test_high_overlap(self):
        officers = [
            Officer(name="B", officer_role="director", other_appointments=20),
        ]
        profile = _profile(officers=officers)
        _, points, signals, _ = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 3
        assert any(s.signal == "high_director_overlap" for s in signals)

    def test_corporate_excluded(self):
        officers = [
            Officer(
                name="Corp",
                officer_role="corporate-director",
                other_appointments=50,
                is_corporate=True,
            ),
        ]
        profile = _profile(officers=officers)
        _, points, signals, _ = compute_risk(profile, None, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert not any("director_overlap" in s.signal for s in signals)


class TestSanctions:
    def test_match_scores_three(self):
        sanctions = SanctionsScreening(
            match_found=True,
            matches=[
                SanctionsMatch(
                    entity_id="x", caption="EVRAZ PLC",
                    score=1.0, topics=["sanction"],
                )
            ],
        )
        _, points, signals, _ = compute_risk(None, sanctions, None, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 3
        assert any(s.signal == "sanctions_match" for s in signals)


class TestMedia:
    def test_confirmed_finding_scores_one(self):
        media = AdverseMediaFindings(
            coverage="found",
            findings=[
                AdverseFinding(
                    summary="Fined for fraud",
                    topics=["fraud"],
                    source_url="https://example.com",
                    source_title="Fraud Fine",
                    evidence_quote="Company was fined",
                    matched_on="registration_number",
                    entity_confirmed=True,
                )
            ],
        )
        _, points, signals, _ = compute_risk(None, None, media, [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ])

        assert points >= 1
        assert any(s.signal == "adverse_media" for s in signals)


class TestInsufficientData:
    def test_ch_failed(self):
        sources = [
            _source("companies_house", SourceStatus.FAILED),
            _source("opensanctions", SourceStatus.SUCCEEDED),
        ]
        tier, _, _, _ = compute_risk(None, None, None, sources)
        assert tier == "insufficient_data"

    def test_opensanctions_failed(self):
        sources = [
            _source("companies_house", SourceStatus.SUCCEEDED),
            _source("opensanctions", SourceStatus.FAILED),
        ]
        tier, _, _, _ = compute_risk(None, None, None, sources)
        assert tier == "insufficient_data"


class TestCompleteness:
    def test_all_populated(self):
        profile = _profile(
            company_status="active",
            company_type="ltd",
            registered_address="1 Street",
            has_insolvency_history=True,
            filings=FilingSignals(accounts_overdue=True),
            officers=[Officer(name="A", officer_role="director")],
        )
        sanctions = SanctionsScreening(
            match_found=True,
            matches=[SanctionsMatch(entity_id="x", caption="X", score=1.0)],
        )
        media = AdverseMediaFindings(
            coverage="found",
            findings=[AdverseFinding(
                summary="X", topics=[], source_url="", source_title="",
                evidence_quote="X", matched_on=None, entity_confirmed=True,
            )],
        )
        score = completeness_score(profile, sanctions, media, [])
        assert score >= 0.8

    def test_nothing_populated(self):
        score = completeness_score(None, None, None, [])
        assert score == 0.0
