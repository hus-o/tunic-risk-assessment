"""Cache: successes only, with `fetched_at` on every hit. Failures are never stored.

`refresh=True` is the caller skipping the read, not a flag here.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.db import cache_entry, get_engine


@dataclass(frozen=True)
class CacheHit:
    value: Any
    fetched_at: datetime


def source_key(source: str, company_number: str) -> str:
    return f"source:{source}:{company_number.upper()}"


def llm_key(model_id: str, prompt_version: str, payload: Any) -> str:
    """Key by model, prompt version, and input hash. No TTL: a changed input is a new key."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return f"llm:{model_id}:{prompt_version}:{digest}"


def input_hash(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


async def get(key: str) -> CacheHit | None:
    engine = get_engine()
    now = datetime.now(UTC)
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                select(cache_entry.c.value, cache_entry.c.fetched_at, cache_entry.c.expires_at)
                .where(cache_entry.c.key == key)
            )
        ).first()
    if row is None:
        return None
    value, fetched_at, expires_at = row
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=UTC)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= now:
            return None
    return CacheHit(value=value, fetched_at=fetched_at)


async def put(key: str, value: Any, ttl: timedelta | None) -> datetime:
    """Store a successful result. Returns the `fetched_at` stamp written."""
    now = datetime.now(UTC)
    expires_at = now + ttl if ttl is not None else None
    stmt = sqlite_insert(cache_entry).values(
        key=key, value=value, fetched_at=now, expires_at=expires_at
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[cache_entry.c.key],
        set_={"value": value, "fetched_at": now, "expires_at": expires_at},
    )
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(stmt)
    return now


async def purge_expired() -> int:
    engine = get_engine()
    async with engine.begin() as conn:
        result = await conn.execute(
            delete(cache_entry).where(cache_entry.c.expires_at.is_not(None))
            .where(cache_entry.c.expires_at <= datetime.now(UTC))
        )
    return result.rowcount or 0
