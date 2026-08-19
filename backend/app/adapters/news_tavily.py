"""News adapter. Two queries: exact name, then name plus adverse terms."""


from __future__ import annotations

from typing import Any

import httpx

from app.adapters.base import BaseAdapter, CompanyContext, register
from app.config import get_settings
from app.http import request_json
from app.schema import SourceName

ADVERSE_TERMS = (
    "fraud OR scam OR investigation OR fined OR administration OR "
    '"winding up" OR "struck off" OR "money laundering" OR "bribery"'
)


class NewsAdapter(BaseAdapter):
    name = SourceName.NEWS
    is_core = False
    cache_ttl = get_settings().ttl_news

    async def fetch_raw(
        self, client: httpx.AsyncClient, ctx: CompanyContext, *, deadline: float
    ) -> dict[str, Any]:
        settings = get_settings()
        name = ctx.best_name
        if not name:
            return {"results": [], "queries_used": []}

        queries = {
            "neutral_query": f'"{name}"',
            "adverse_query": f'"{name}" ({ADVERSE_TERMS})',
        }

        all_results: dict[str, list[dict]] = {}
        queries_used: list[str] = []

        for found_via, query in queries.items():
            response_json = await request_json(
                client,
                "POST",
                f"{settings.tavily_base_url}/search",
                deadline=deadline,
                json={
                    "api_key": settings.tavily_api_key,
                    "query": query,
                    "search_depth": "basic",
                    "max_results": 6,
                    "include_answer": False,
                },
            )
            if response_json is None:
                continue

            results = response_json.get("results", [])
            all_results[found_via] = results
            if results:
                queries_used.append(query)

        return {
            "all_results": all_results,
            "queries_used": queries_used,
        }

    async def parse(
        self, raw: dict[str, Any], ctx: CompanyContext
    ) -> tuple[dict[str, Any], str | None]:
        settings = get_settings()
        limit = settings.news_snippet_limit

        all_results = raw.get("all_results", {})
        queries_used = raw.get("queries_used", [])

        snippets: list[dict[str, Any]] = []
        seen_urls: set[str] = set()

        for found_via in ("neutral_query", "adverse_query"):
            for item in all_results.get(found_via, []):
                url = item.get("url", "")
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                snippets.append(
                    {
                        "title": item.get("title", ""),
                        "content": item.get("content", ""),
                        "url": url,
                        "found_via": found_via,
                    }
                )

        return {
            "snippets": snippets[:limit],
            "queries_used": queries_used,
            "coverage": "found" if snippets else "none",
        }, None


register("GB", NewsAdapter)
