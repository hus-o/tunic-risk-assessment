"""Query and LLM call logs: company/tier/latency, plus model, prompt version, and input hash."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.db import get_engine, llm_call_log, query_log
from app.schema import SourceResult

logger = logging.getLogger("app")


@dataclass
class LLMCallRecord:
    purpose: str
    model_id: str
    prompt_version: str
    input_hash: str
    request_id: str | None = None
    latency_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    schema_valid: bool | None = None
    retry_count: int = 0
    cache_hit: bool = False
    error: str | None = None


@dataclass
class QueryRecord:
    request_id: str
    registration_number: str | None = None
    company_name: str | None = None
    risk_tier: str | None = None
    risk_points: int | None = None
    completeness_score: float | None = None
    total_latency_ms: int | None = None
    refresh: bool = False
    sources: list[SourceResult] = field(default_factory=list)


async def record_llm_call(record: LLMCallRecord) -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(
            llm_call_log.insert().values(
                request_id=record.request_id,
                created_at=datetime.now(UTC),
                purpose=record.purpose,
                model_id=record.model_id,
                prompt_version=record.prompt_version,
                input_hash=record.input_hash,
                latency_ms=record.latency_ms,
                prompt_tokens=record.prompt_tokens,
                completion_tokens=record.completion_tokens,
                schema_valid=record.schema_valid,
                retry_count=record.retry_count,
                cache_hit=record.cache_hit,
                error=record.error,
            )
        )
    logger.info(
        "llm_call purpose=%s model=%s prompt=%s valid=%s retries=%d cache_hit=%s latency_ms=%s",
        record.purpose,
        record.model_id,
        record.prompt_version,
        record.schema_valid,
        record.retry_count,
        record.cache_hit,
        record.latency_ms,
    )


async def record_query(record: QueryRecord) -> None:
    engine = get_engine()
    sources_payload = [
        {
            "source": s.source.value,
            "status": s.status.value,
            "reason": s.reason.value if s.reason else None,
            "from_cache": s.from_cache,
            "latency_ms": s.latency_ms,
        }
        for s in record.sources
    ]
    async with engine.begin() as conn:
        await conn.execute(
            query_log.insert().values(
                request_id=record.request_id,
                created_at=datetime.now(UTC),
                registration_number=record.registration_number,
                company_name=record.company_name,
                risk_tier=record.risk_tier,
                risk_points=record.risk_points,
                completeness_score=record.completeness_score,
                total_latency_ms=record.total_latency_ms,
                sources=sources_payload,
                refresh=record.refresh,
            )
        )
    logger.info(
        "assessment request_id=%s company=%s tier=%s points=%s completeness=%.2f latency_ms=%s",
        record.request_id,
        record.registration_number,
        record.risk_tier,
        record.risk_points,
        record.completeness_score or 0.0,
        record.total_latency_ms,
    )
