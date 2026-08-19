"""Database engine and table definitions (SQLite via SQLAlchemy Core)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import get_settings

metadata = MetaData()

# `expires_at IS NULL` never expires — used for LLM responses keyed by input hash.
cache_entry = Table(
    "cache_entry",
    metadata,
    Column("key", String, primary_key=True),
    Column("value", JSON, nullable=False),
    Column("fetched_at", DateTime(timezone=True), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=True),
)

query_log = Table(
    "query_log",
    metadata,
    Column("request_id", String, primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("registration_number", String, nullable=True),
    Column("company_name", String, nullable=True),
    Column("risk_tier", String, nullable=True),
    Column("risk_points", Integer, nullable=True),
    Column("completeness_score", Float, nullable=True),
    Column("total_latency_ms", Integer, nullable=True),
    Column("sources", JSON, nullable=True),
    Column("refresh", Boolean, nullable=False, default=False),
)

llm_call_log = Table(
    "llm_call_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("request_id", String, nullable=True, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("purpose", String, nullable=False),  # "extraction" | "synthesis"
    Column("model_id", String, nullable=False),
    Column("prompt_version", String, nullable=False),
    Column("input_hash", String, nullable=False),
    Column("latency_ms", Integer, nullable=True),
    Column("prompt_tokens", Integer, nullable=True),
    Column("completion_tokens", Integer, nullable=True),
    Column("schema_valid", Boolean, nullable=True),
    Column("retry_count", Integer, nullable=False, default=0),
    Column("cache_hit", Boolean, nullable=False, default=False),
    Column("error", Text, nullable=True),
)

_engine: AsyncEngine | None = None


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        url = get_settings().database_url
        if url.startswith("sqlite") and ":///" in url:
            db_path = Path(url.split(":///", 1)[1])
            db_path.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_async_engine(url, future=True)
    return _engine


async def init_db() -> None:
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)


async def dispose_db() -> None:
    global _engine
    if _engine is not None:
        await _engine.dispose()
        _engine = None
