"""Deterministic risk scoring."""

from __future__ import annotations

from app.config import get_settings
from app.schema import (
    AdverseMediaFindings,
    CompanyProfile,
    RiskSignal,
    RiskTier,
    SanctionsScreening,
    SourceResult,
    SourceStatus,
)

_DISSOLVED_STATUSES = frozenset({"dissolved", "closed", "converted-closed"})
_INSOLVENCY_STATUSES = frozenset({
    "liquidation", "receivership", "administration",
    "insolvency-proceedings", "voluntary-arrangement",
})

_STATUS_POINTS = {
    "liquidation": 5,
    "receivership": 5,
    "administration": 5,
    "insolvency-proceedings": 5,
    "voluntary-arrangement": 3,
}


def _check_core_usable(sources: list[SourceResult]) -> bool:
    core_names = {"companies_house", "opensanctions"}
    for s in sources:
        if s.source.value in core_names:
            if s.status not in (SourceStatus.SUCCEEDED, SourceStatus.PARTIAL):
                return False
    return True


def _score_status(profile: CompanyProfile | None) -> tuple[int, list[RiskSignal], str | None]:
    if not profile or not profile.company_status:
        return 0, [], None

    status = profile.company_status.lower()
    signals: list[RiskSignal] = []

    if status in _DISSOLVED_STATUSES:
        notice = f"This company is {status} — a payment to this entity should not proceed."
        return 0, [RiskSignal(signal="dissolved", points=0, evidence=status)], notice

    pts = _STATUS_POINTS.get(status, 0)
    if pts:
        signals.append(RiskSignal(signal=f"status:{status}", points=pts, evidence=status))

    return pts, signals, None


def _score_filings(profile: CompanyProfile | None) -> tuple[int, list[RiskSignal]]:
    if not profile:
        return 0, []

    signals: list[RiskSignal] = []
    pts = 0

    if profile.filings.accounts_overdue:
        p = 2
        pts += p
        signals.append(RiskSignal(signal="accounts_overdue", points=p, evidence="accounts overdue"))
    if profile.filings.confirmation_overdue:
        p = 2
        pts += p
        signals.append(
            RiskSignal(
                signal="confirmation_overdue",
                points=p,
                evidence="confirmation statement overdue",
            )
        )
    if (
        profile.has_insolvency_history
        and profile.company_status
        and profile.company_status.lower() == "active"
    ):
        p = 2
        pts += p
        signals.append(
            RiskSignal(signal="past_insolvency", points=p, evidence="insolvency history, currently active")
        )
    if profile.undeliverable_registered_office_address:
        p = 2
        pts += p
        signals.append(
            RiskSignal(signal="undeliverable_address", points=p, evidence="registered office undeliverable")
        )
    if profile.registered_office_is_in_dispute:
        p = 1
        pts += p
        signals.append(
            RiskSignal(signal="address_in_dispute", points=p, evidence="registered office in dispute")
        )

    return pts, signals


def _score_directors(profile: CompanyProfile | None) -> tuple[int, list[RiskSignal]]:
    if not profile:
        return 0, []

    settings = get_settings()
    signals: list[RiskSignal] = []
    pts = 0

    max_overlap = 0
    for officer in profile.officers:
        if officer.is_corporate:
            continue
        if officer.other_appointments is None:
            continue
        if officer.other_appointments > max_overlap:
            max_overlap = officer.other_appointments

    if max_overlap >= settings.director_overlap_high:
        p = 3
        pts += p
        signals.append(
            RiskSignal(
                signal="high_director_overlap",
                points=p,
                evidence=f"director with {max_overlap} active appointments elsewhere",
            )
        )
    elif max_overlap >= settings.director_overlap_moderate:
        p = 1
        pts += p
        signals.append(
            RiskSignal(
                signal="moderate_director_overlap",
                points=p,
                evidence=f"director with {max_overlap} active appointments elsewhere",
            )
        )

    return pts, signals


def _score_sanctions(sanctions: SanctionsScreening | None) -> tuple[int, list[RiskSignal]]:
    if not sanctions or not sanctions.match_found:
        return 0, []

    top_match = max(sanctions.matches, key=lambda m: m.score)
    pts = 3
    signals = [
        RiskSignal(
            signal="sanctions_match",
            points=pts,
            evidence=(
                f"{top_match.caption} (score {top_match.score:.2f}, "
                f"topics: {', '.join(top_match.topics[:3])})"
            ),
        )
    ]
    return pts, signals


def _score_media(media: AdverseMediaFindings | None) -> tuple[int, list[RiskSignal]]:
    if not media or not media.findings:
        return 0, []

    pts = 1
    finding = media.findings[0]
    signals = [
        RiskSignal(
            signal="adverse_media",
            points=pts,
            evidence=f"{finding.summary} (matched via {finding.matched_on})",
        )
    ]
    return pts, signals


def compute_risk(
    profile: CompanyProfile | None,
    sanctions: SanctionsScreening | None,
    media: AdverseMediaFindings | None,
    sources: list[SourceResult],
) -> tuple[RiskTier, int, list[RiskSignal], str | None]:
    """Return (tier, total_points, breakdown, blocking_notice)."""
    if not _check_core_usable(sources):
        return "insufficient_data", 0, [], None

    all_signals: list[RiskSignal] = []
    total = 0

    status_pts, status_signals, blocking_notice = _score_status(profile)
    all_signals.extend(status_signals)

    if blocking_notice:
        return "high", total, all_signals, blocking_notice

    total += status_pts

    pts, signals = _score_filings(profile)
    total += pts
    all_signals.extend(signals)

    pts, signals = _score_directors(profile)
    total += pts
    all_signals.extend(signals)

    pts, signals = _score_sanctions(sanctions)
    total += pts
    all_signals.extend(signals)

    pts, signals = _score_media(media)
    total += pts
    all_signals.extend(signals)

    settings = get_settings()
    if total >= settings.tier_high_at:
        tier: RiskTier = "high"
    elif total >= settings.tier_medium_at:
        tier = "medium"
    else:
        tier = "low"

    return tier, total, all_signals, None


def completeness_score(
    profile: CompanyProfile | None,
    sanctions: SanctionsScreening | None,
    media: AdverseMediaFindings | None,
    sources: list[SourceResult],
) -> float:
    """Weighted share of populated fields: registry+officers 0.5, sanctions 0.3, news 0.2."""
    registry_fields = 0
    registry_total = 6  # status, type, address, insolvency, filings, officers
    if profile:
        if profile.company_status:
            registry_fields += 1
        if profile.company_type:
            registry_fields += 1
        if profile.registered_address:
            registry_fields += 1
        if profile.has_insolvency_history:
            registry_fields += 1
        if profile.filings.accounts_overdue or profile.filings.confirmation_overdue:
            registry_fields += 1
        if profile.officers:
            registry_fields += 1
    registry_score = registry_fields / registry_total

    sanctions_score = 1.0 if sanctions and sanctions.matches else 0.0
    news_score = 1.0 if media and media.coverage == "found" else 0.0

    return round(registry_score * 0.5 + sanctions_score * 0.3 + news_score * 0.2, 3)
