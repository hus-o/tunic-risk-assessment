"""OpenSanctions adapter — uses /match/default with `match: true` as the primary gate."""

from __future__ import annotations

from typing import Any

import httpx

from app.adapters.base import BaseAdapter, CompanyContext, register
from app.config import get_settings
from app.errors import SourceError
from app.http import request_json
from app.schema import SanctionsMatch, SanctionsScreening, SourceName

NEUTRAL_TOPICS = frozenset({"corp.public", "corp.private"})


class OpenSanctionsAdapter(BaseAdapter):
    name = SourceName.OPENSANCTIONS
    is_core = True
    cache_ttl = get_settings().ttl_opensanctions

    async def fetch_raw(
        self, client: httpx.AsyncClient, ctx: CompanyContext, *, deadline: float
    ) -> dict[str, Any]:
        settings = get_settings()
        name = ctx.best_name
        if not name:
            raise SourceError("no name available for OpenSanctions lookup")

        query_body = {
            "schema": "Company",
            "properties": {
                "name": [name],
                "jurisdiction": ["gb"],
                "registrationNumber": [ctx.registration_number],
            },
        }

        url = f"{settings.opensanctions_base_url}/match/default"
        response_json = await request_json(
            client,
            "POST",
            url,
            deadline=deadline,
            allow_404=True,
            headers={"Authorization": f"ApiKey {settings.opensanctions_api_key}"},
            params={"algorithm": "best"},
            json={"queries": {"q": query_body}},
        )
        if response_json is None:
            return {"results": []}

        responses = response_json.get("responses", {})
        query_response = responses.get("q", {})
        status = query_response.get("status")

        if status and status not in ("ok", 200):
            raise SourceError(f"OpenSanctions status: {status}")

        return query_response

    async def parse(
        self, raw: dict[str, Any], ctx: CompanyContext
    ) -> tuple[SanctionsScreening, str | None]:
        settings = get_settings()
        threshold = settings.sanctions_match_threshold
        results = raw.get("results", [])

        matches: list[SanctionsMatch] = []
        for item in results:
            if not item.get("match", False):
                continue
            score = item.get("score", 0.0)
            if score < threshold:
                continue
            topics = item.get("properties", {}).get("topics", [])
            topics_filtered = [t for t in topics if t not in NEUTRAL_TOPICS]
            matches.append(
                SanctionsMatch(
                    entity_id=item.get("id", ""),
                    caption=item.get("caption", ""),
                    score=score,
                    topics=topics_filtered,
                    datasets=item.get("datasets", []),
                )
            )

        return SanctionsScreening(
            match_found=len(matches) > 0,
            threshold=threshold,
            matches=matches,
        ), None


register("GB", OpenSanctionsAdapter)
