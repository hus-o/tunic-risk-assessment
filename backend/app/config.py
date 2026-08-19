"""Application settings — all tunable values in one place."""

from __future__ import annotations

from datetime import timedelta
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env.local", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    companies_house_api_key: str = ""
    opensanctions_api_key: str = ""
    tavily_api_key: str = ""
    gemini_api_key: str = ""

    database_url: str = "sqlite+aiosqlite:///./data/app.db"
    cors_allow_origins: str = "http://localhost:5173"
    log_level: str = "INFO"

    assessment_deadline_seconds: float = 25.0  # one shared deadline from request start
    http_timeout_seconds: float = 8.0  # so one hung socket cannot eat the whole deadline
    transient_retry_backoff_seconds: float = 0.5  # one retry on 429/5xx if time remains
    officer_fetch_concurrency: int = 10  # CH rate limit is 600/5min
    officer_fetch_ceiling: int = 50  # above this, appointment counts are `partial`
    retry_cooldown_seconds: float = 5.0

    # Failures are never cached.
    ttl_companies_house: timedelta = timedelta(hours=24)
    ttl_opensanctions: timedelta = timedelta(hours=1)
    ttl_news: timedelta = timedelta(hours=6)

    # Pin a dated snapshot — floating aliases silently change output.
    model_extraction: str = "gemini-3.5-flash-lite"
    model_synthesis: str = "gemini-3.5-flash-lite"
    llm_temperature: float = 0.0
    max_tokens_extraction: int = 2000
    max_tokens_synthesis: int = 600
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"

    companies_house_base_url: str = "https://api.company-information.service.gov.uk"
    opensanctions_base_url: str = "https://api.opensanctions.org"
    tavily_base_url: str = "https://api.tavily.com"

    sanctions_match_threshold: float = 0.7  # OpenSanctions documented default
    new_company_months: int = 12  # under this, missing filings are lawful
    # No statutory cap; 5 is a plausible serial director, 15 was flagged in Economic Crime Bill debates.
    director_overlap_moderate: int = 5
    director_overlap_high: int = 15
    tier_medium_at: int = 2
    tier_high_at: int = 5
    news_snippet_limit: int = 8

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
