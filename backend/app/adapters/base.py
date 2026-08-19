"""Adapter contract: subclass `BaseAdapter`, implement `fetch_raw` and `parse`, register it.

Cache, timing, and failure translation live here. Adapters never raise into the orchestrator
and never cache a failure.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app import cache
from app.errors import SourceError
from app.schema import FailureReason, SourceName, SourceResult, SourceStatus


@dataclass(frozen=True)
class CompanyContext:
    """The resolved company an assessment runs against."""

    registration_number: str
    request_id: str
    jurisdiction: str = "GB"
    supplied_name: str | None = None  # may differ from the legal name
    legal_name: str | None = None  # set after Companies House; preferred for search queries
    director_surnames: tuple[str, ...] = ()

    @property
    def best_name(self) -> str | None:
        return self.legal_name or self.supplied_name


@dataclass
class SourceFetch:
    """What an adapter hands back: parsed data plus the outcome record."""

    result: SourceResult
    data: Any | None = None
    partial_detail: str | None = None


class BaseAdapter(ABC):
    name: SourceName
    is_core: bool
    cache_ttl: timedelta

    @abstractmethod
    async def fetch_raw(
        self, client: httpx.AsyncClient, ctx: CompanyContext, *, deadline: float
    ) -> Any:
        """Return the raw upstream payload. May raise any `SourceError`."""

    @abstractmethod
    async def parse(self, raw: Any, ctx: CompanyContext) -> tuple[Any, str | None]:
        """Map a raw payload. Non-None `partial_detail` marks the result `partial`."""

    def cache_key(self, ctx: CompanyContext) -> str:
        return cache.source_key(self.name.value, ctx.registration_number)

    async def fetch(
        self,
        client: httpx.AsyncClient,
        ctx: CompanyContext,
        *,
        deadline: float,
        refresh: bool = False,
    ) -> SourceFetch:
        started = time.monotonic()
        key = self.cache_key(ctx)

        if not refresh:
            hit = await cache.get(key)
            if hit is not None:
                try:
                    data, partial_detail = await self.parse(hit.value, ctx)
                except Exception:  # cached payload we can no longer parse is unused
                    data, partial_detail = None, "cached payload could not be parsed"
                if data is not None:
                    return SourceFetch(
                        data=data,
                        partial_detail=partial_detail,
                        result=SourceResult(
                            source=self.name,
                            status=(
                                SourceStatus.PARTIAL if partial_detail else SourceStatus.SUCCEEDED
                            ),
                            detail=partial_detail,
                            fetched_at=hit.fetched_at,
                            from_cache=True,
                            latency_ms=int((time.monotonic() - started) * 1000),
                        ),
                    )

        try:
            raw = await self.fetch_raw(client, ctx, deadline=deadline)
        except SourceError as exc:
            return SourceFetch(
                result=SourceResult(
                    source=self.name,
                    status=SourceStatus.FAILED,
                    reason=exc.reason,
                    detail=exc.detail,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            )
        except Exception as exc:  # never leak unexpected errors into the orchestrator
            return SourceFetch(
                result=SourceResult(
                    source=self.name,
                    status=SourceStatus.FAILED,
                    reason=FailureReason.HTTP_ERROR,
                    detail=f"unexpected error: {exc}",
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            )

        try:
            data, partial_detail = await self.parse(raw, ctx)
        except Exception as exc:
            return SourceFetch(
                result=SourceResult(
                    source=self.name,
                    status=SourceStatus.FAILED,
                    reason=FailureReason.VALIDATION_FAILED,
                    detail=f"could not parse payload: {exc}",
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            )

        if data is None:
            return SourceFetch(
                result=SourceResult(
                    source=self.name,
                    status=SourceStatus.FAILED,
                    reason=FailureReason.NO_DATA,
                    detail="source returned no usable data",
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
            )

        fetched_at = await cache.put(key, raw, self.cache_ttl)
        return SourceFetch(
            data=data,
            partial_detail=partial_detail,
            result=SourceResult(
                source=self.name,
                status=SourceStatus.PARTIAL if partial_detail else SourceStatus.SUCCEEDED,
                detail=partial_detail,
                fetched_at=fetched_at or datetime.now(UTC),
                from_cache=False,
                latency_ms=int((time.monotonic() - started) * 1000),
            ),
        )


# New jurisdiction = new registry entries, not orchestrator changes.
_REGISTRY: dict[str, list[type[BaseAdapter]]] = {}


def register(jurisdiction: str, adapter: type[BaseAdapter]) -> type[BaseAdapter]:
    _REGISTRY.setdefault(jurisdiction.upper(), []).append(adapter)
    return adapter


def adapters_for(jurisdiction: str) -> list[BaseAdapter]:
    return [cls() for cls in _REGISTRY.get(jurisdiction.upper(), [])]


def supported_jurisdictions() -> list[str]:
    return sorted(_REGISTRY)
