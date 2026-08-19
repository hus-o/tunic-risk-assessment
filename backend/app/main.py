"""FastAPI app. The pipeline runs when the client opens the SSE stream, not at POST."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from app.adapters.base import CompanyContext
from app.config import get_settings
from app.db import dispose_db, init_db
from app.errors import SourceError, UnsupportedJurisdiction
from app.http import new_deadline
from app.orchestrator import run_assessment
from app.resolve import ch_search, classify_results, normalise_name
from app.schema import CompanyCandidate, CompanyIdentifier, ResolutionResponse

# Request params held in memory between POST and stream-open; cleaned up when the stream closes.
_PENDING: dict[str, CompanyContext] = {}
# Completed profiles, captured from the `finalized` event so the non-streamed read works.
_COMPLETED: dict[str, dict] = {}
# Per-company last-submission timestamps for the retry/refresh cooldown.
_LAST_SUBMISSION: dict[str, float] = {}


class AssessmentRequest(BaseModel):
    registration_number: str
    company_name: str | None = None
    jurisdiction: str = "GB"
    refresh: bool = False


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    await init_db()
    yield
    await dispose_db()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Company Risk Assessment",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.exception_handler(UnsupportedJurisdiction)
    async def _unsupported_jurisdiction(_request, exc: UnsupportedJurisdiction) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": "unsupported_jurisdiction",
                "message": (
                    f"Jurisdiction '{exc.jurisdiction}' is not supported. "
                    "This prototype covers GB only."
                ),
                "supported": ["GB"],
            },
        )

    @app.post("/api/resolve")
    async def resolve(body: CompanyIdentifier) -> ResolutionResponse:
        query_echo = CompanyIdentifier(
            company_name=body.company_name,
            registration_number=body.registration_number,
            jurisdiction=body.jurisdiction,
        )

        if body.registration_number:
            return ResolutionResponse(
                resolution="exact",
                candidates=[
                    CompanyCandidate(
                        company_name=body.company_name or "",
                        registration_number=body.registration_number,
                    )
                ],
                query_echo=query_echo,
            )

        if not body.company_name:
            raise HTTPException(
                status_code=422,
                detail="Either company_name or registration_number is required",
            )

        if body.jurisdiction.upper() != "GB":
            raise UnsupportedJurisdiction(body.jurisdiction)

        try:
            async with httpx.AsyncClient() as client:
                results = await ch_search(client, body.company_name, deadline=new_deadline(10))
        except SourceError as exc:
            raise HTTPException(
                status_code=502,
                detail="Companies House unavailable. Please try again.",
            ) from exc

        resolution, candidates = classify_results(
            results, normalise_name(body.company_name)
        )
        return ResolutionResponse(
            resolution=resolution,
            candidates=candidates,
            query_echo=query_echo,
        )

    @app.post("/api/assessments")
    async def create_assessment(body: AssessmentRequest) -> dict[str, str]:
        """Persist params and mint a request_id. The pipeline runs at stream-open."""
        if body.jurisdiction.upper() != "GB":
            raise UnsupportedJurisdiction(body.jurisdiction)

        now = time.monotonic()
        last = _LAST_SUBMISSION.get(body.registration_number)
        if last is not None and (now - last) < settings.retry_cooldown_seconds:
            remaining = settings.retry_cooldown_seconds - (now - last)
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {remaining:.0f}s before requesting this company again.",
            )
        _LAST_SUBMISSION[body.registration_number] = now

        request_id = str(uuid.uuid4())
        _PENDING[request_id] = CompanyContext(
            registration_number=body.registration_number,
            request_id=request_id,
            jurisdiction=body.jurisdiction,
            supplied_name=body.company_name,
        )
        return {
            "request_id": request_id,
            "stream_url": f"/api/assessments/{request_id}/stream",
        }

    @app.get("/api/assessments/{request_id}/stream")
    async def stream_assessment(request_id: str, refresh: bool = False):
        """Run the pipeline against the params persisted at POST time."""
        ctx = _PENDING.get(request_id)
        if ctx is None:
            raise HTTPException(status_code=404, detail="Assessment not found")

        async def event_generator():
            try:
                async for event in run_assessment(ctx, refresh=refresh):
                    event_name = event.get("event", "message")
                    data = event.get("data", "")
                    if event_name == "finalized":
                        import json

                        _COMPLETED[request_id] = json.loads(data)
                    yield f"event: {event_name}\ndata: {data}\n\n"
            finally:
                _PENDING.pop(request_id, None)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/assessments/{request_id}")
    async def get_assessment(request_id: str):
        """Non-streamed final read of a completed assessment."""
        profile = _COMPLETED.get(request_id)
        if not profile:
            raise HTTPException(status_code=404, detail="Assessment not found")
        return profile

    return app


app = create_app()