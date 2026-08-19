"""Source failures become `SourceResult`s; these exceptions only carry a `FailureReason` that far."""

from __future__ import annotations

from app.schema import FailureReason


class SourceError(Exception):
    """A source could not produce usable data."""

    reason: FailureReason = FailureReason.HTTP_ERROR

    def __init__(self, detail: str, reason: FailureReason | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        if reason is not None:
            self.reason = reason


class TransientError(SourceError):
    """429 or 5xx — worth exactly one retry if the deadline allows."""

    reason = FailureReason.HTTP_ERROR


class RateLimited(TransientError):
    reason = FailureReason.RATE_LIMITED


class NotFound(SourceError):
    reason = FailureReason.NO_DATA


class DeadlineExceeded(SourceError):
    reason = FailureReason.TIMEOUT


class ValidationFailed(SourceError):
    reason = FailureReason.VALIDATION_FAILED


class UnsupportedJurisdiction(Exception):
    """Raised before any fetch happens; surfaced as a 422, not a source failure."""

    def __init__(self, jurisdiction: str) -> None:
        super().__init__(jurisdiction)
        self.jurisdiction = jurisdiction
