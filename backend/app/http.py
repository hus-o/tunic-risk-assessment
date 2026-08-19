"""Shared HTTP: one absolute deadline from request start, one retry on 429/5xx if time remains."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from app.config import get_settings
from app.errors import DeadlineExceeded, NotFound, RateLimited, SourceError, TransientError


def new_deadline(seconds: float | None = None) -> float:
    """Absolute monotonic instant by which the whole assessment must finish."""
    budget = seconds if seconds is not None else get_settings().assessment_deadline_seconds
    return time.monotonic() + budget


def remaining(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def check_deadline(deadline: float) -> None:
    if remaining(deadline) <= 0:
        raise DeadlineExceeded("deadline exceeded before request")


async def request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    deadline: float,
    allow_404: bool = False,
    **kwargs: Any,
) -> dict[str, Any] | None:
    """Deadline-bounded request. `allow_404=True` returns None when absent is a valid answer."""
    settings = get_settings()
    attempts = 0

    while True:
        attempts += 1
        left = remaining(deadline)
        if left <= 0:
            raise DeadlineExceeded(f"deadline exceeded calling {url}")

        timeout = min(settings.http_timeout_seconds, left)
        try:
            response = await client.request(method, url, timeout=timeout, **kwargs)
        except httpx.TimeoutException as exc:
            raise DeadlineExceeded(f"timeout calling {url}") from exc
        except httpx.HTTPError as exc:
            raise SourceError(f"transport error calling {url}: {exc}") from exc

        if response.status_code == 404:
            if allow_404:
                return None
            raise NotFound(f"not found: {url}")

        if response.status_code == 429 or response.status_code >= 500:
            retryable = RateLimited if response.status_code == 429 else TransientError
            backoff = settings.transient_retry_backoff_seconds
            if attempts == 1 and remaining(deadline) > backoff + 0.5:
                await asyncio.sleep(backoff)
                continue
            raise retryable(f"HTTP {response.status_code} from {url}")

        if response.status_code >= 400:
            raise SourceError(f"HTTP {response.status_code} from {url}: {response.text[:200]}")

        try:
            return response.json()
        except ValueError as exc:
            raise SourceError(f"non-JSON response from {url}") from exc
