"""OpenSanctions /match probe.

Purpose: capture one hit and one clean response as fixtures, so the adapter
and its tests never touch the metered quota again.

BUDGET: this script makes exactly 2 logical queries. Do not re-run it casually — the trial key
allows 50. Fixtures are written to tests/fixtures/ and are the only thing development should use
from here on.

Run:  uv run python -m scripts.probe_opensanctions
"""


from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from app.config import get_settings

FIXTURES = Path(__file__).parent.parent / "tests" / "fixtures"

# One expected hit, one expected clean. Both real, UK-incorporated, verified in Companies House
# during the earlier probes.
QUERIES = {
    "evraz": {
        "schema": "Company",
        "properties": {
            "name": ["EVRAZ PLC"],
            "jurisdiction": ["gb"],
            "registrationNumber": ["07784342"],
        },
    },
    "timpson": {
        "schema": "Company",
        "properties": {
            "name": ["TIMPSON LIMITED"],
            "jurisdiction": ["gb"],
            "registrationNumber": ["00675216"],
        },
    },
}


async def main() -> None:
    settings = get_settings()
    if not settings.opensanctions_api_key:
        raise SystemExit("OPENSANCTIONS_API_KEY missing")

    url = f"{settings.opensanctions_base_url}/match/default"
    print(f"POST {url}  ({len(QUERIES)} queries — this consumes {len(QUERIES)} of 50)\n")

    async with httpx.AsyncClient(timeout=45.0) as client:
        r = await client.post(
            url,
            headers={"Authorization": f"ApiKey {settings.opensanctions_api_key}"},
            params={"algorithm": "best"},
            json={"queries": QUERIES},
        )
        print(f"HTTP {r.status_code}")
        if r.status_code != 200:
            print(r.text[:600])
            return
        body = r.json()

    print(f"top-level keys: {sorted(body.keys())}")
    responses = body.get("responses", {})
    FIXTURES.mkdir(parents=True, exist_ok=True)

    for label, resp in responses.items():
        results = resp.get("results", [])
        print(f"\n{'=' * 74}\n{label}: {len(results)} result(s)")
        print(f"  response keys: {sorted(resp.keys())}")
        if resp.get("status"):
            print(f"  status: {resp.get('status')}")
        for res in results:
            print(f"\n  - id       : {res.get('id')}")
            print(f"    caption  : {res.get('caption')}")
            print(f"    score    : {res.get('score')}")
            print(f"    match    : {res.get('match')}")
            print(f"    schema   : {res.get('schema')}")
            print(f"    topics   : {res.get('properties', {}).get('topics')}")
            print(f"    datasets : {res.get('datasets')}")
            print(f"    result keys: {sorted(res.keys())}")

        threshold = settings.sanctions_match_threshold
        above = [x for x in results if (x.get("score") or 0) >= threshold]
        print(f"\n  >> at threshold {threshold}: {len(above)} match(es) would score")

        target = FIXTURES / f"opensanctions_{label}.json"
        target.write_text(json.dumps({"responses": {label: resp}}, indent=2, sort_keys=True))
        print(f"     saved {target.relative_to(Path.cwd())}")


if __name__ == "__main__":
    asyncio.run(main())
