"""Canonical schema shared by adapters, LLM calls, the SSE stream, and the HTTP API."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class SourceStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class FailureReason(StrEnum):
    TIMEOUT = "timeout"
    HTTP_ERROR = "http_error"
    RATE_LIMITED = "rate_limited"
    VALIDATION_FAILED = "validation_failed"
    NO_DATA = "no_data"


class SourceName(StrEnum):
    COMPANIES_HOUSE = "companies_house"
    OPENSANCTIONS = "opensanctions"
    NEWS = "news"


class SourceResult(BaseModel):
    """Per-source outcome, streamed as each source settles."""

    source: SourceName
    status: SourceStatus
    reason: FailureReason | None = None
    detail: str | None = None
    fetched_at: datetime | None = None
    from_cache: bool = False
    latency_ms: int | None = None

    @model_validator(mode="after")
    def _reason_consistency(self) -> SourceResult:
        if self.status in (SourceStatus.PENDING, SourceStatus.SUCCEEDED) and self.reason:
            raise ValueError(f"status={self.status.value} must not carry a reason")
        if self.status == SourceStatus.FAILED and not self.reason:
            raise ValueError("status=failed requires a reason")
        return self


CountBasis = Literal["active", "total_incl_resigned", "unavailable"]


class Officer(BaseModel):
    name: str
    officer_role: str
    appointed_on: date | None = None
    is_corporate: bool = False
    other_appointments: int | None = None  # None if the count could not be established
    count_basis: CountBasis = "unavailable"


class FilingSignals(BaseModel):
    incorporation_date: date | None = None
    age_months: int | None = None
    accounts_overdue: bool = False
    confirmation_overdue: bool = False
    too_new_to_have_filed: bool = False  # under 12 months — no filing due yet


class CompanyProfile(BaseModel):
    company_name: str
    registration_number: str
    jurisdiction: Literal["GB"] = "GB"
    company_status: str | None = None
    company_type: str | None = None
    registered_address: str | None = None
    has_insolvency_history: bool = False
    undeliverable_registered_office_address: bool = False
    registered_office_is_in_dispute: bool = False
    filings: FilingSignals = Field(default_factory=FilingSignals)
    officers: list[Officer] = Field(default_factory=list)
    officers_truncated: bool = False  # fan-out hit the ceiling or the deadline


class SanctionsMatch(BaseModel):
    entity_id: str
    caption: str
    score: float
    topics: list[str] = Field(default_factory=list)
    datasets: list[str] = Field(default_factory=list)


class SanctionsScreening(BaseModel):
    match_found: bool = False
    threshold: float = 0.7
    matches: list[SanctionsMatch] = Field(default_factory=list)


MatchedOn = Literal["registration_number", "director_name", "distinctive_name_tokens"]


class AdverseFinding(BaseModel):
    summary: str
    topics: list[str] = Field(default_factory=list)
    source_url: str
    source_title: str
    evidence_quote: str  # must appear verbatim in the snippet; checked in code
    matched_on: MatchedOn | None = None  # set in code, never by the model
    entity_confirmed: bool = False
    found_via: Literal["neutral_query", "adverse_query"] = "adverse_query"


class AdverseMediaFindings(BaseModel):
    coverage: Literal["none", "found"] = "none"  # "none" is missing coverage, not a clean bill
    findings: list[AdverseFinding] = Field(default_factory=list)
    unconfirmed_mentions: list[AdverseFinding] = Field(default_factory=list)  # shown, never scored
    queries_used: list[str] = Field(default_factory=list)
    raw_snippets_preserved: str | None = None  # kept when LLM validation fails


RiskTier = Literal["low", "medium", "high", "insufficient_data"]


class RiskSignal(BaseModel):
    """One scored signal — every awarded point is auditable."""

    signal: str
    points: int
    evidence: str


class CompanyIdentifier(BaseModel):
    company_name: str | None = None
    registration_number: str | None = None
    jurisdiction: str = "GB"


class CompanyCandidate(BaseModel):
    company_name: str
    registration_number: str
    company_status: str | None = None
    registered_address: str | None = None
    incorporation_date: date | None = None


class ResolutionResponse(BaseModel):
    resolution: Literal["exact", "ambiguous", "none"]
    candidates: list[CompanyCandidate] = Field(default_factory=list)
    query_echo: CompanyIdentifier


class CompanyRiskProfile(BaseModel):
    request_id: str
    generated_at: datetime
    input_echo: CompanyIdentifier
    name_mismatch_warning: str | None = None  # supplied name differs from the legal name

    profile: CompanyProfile | None = None
    sanctions: SanctionsScreening | None = None
    adverse_media: AdverseMediaFindings | None = None

    sources: list[SourceResult] = Field(default_factory=list)

    risk_tier: RiskTier = "insufficient_data"
    risk_points: int = 0
    risk_breakdown: list[RiskSignal] = Field(default_factory=list)
    blocking_notice: str | None = None  # e.g. dissolved — payment should not proceed
    completeness_score: float = 0.0

    narrative: str | None = None
    model_ids: dict[str, str] = Field(default_factory=dict)
    prompt_versions: dict[str, str] = Field(default_factory=dict)
