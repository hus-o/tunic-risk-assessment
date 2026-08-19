"""Companies House probe.

Purpose: confirm assumptions before adapter code depends on them, and capture
fixtures so the test suite never needs the network.

Answers four questions:
  V1  Does /search/companies expose a relevance score? Do dissolved companies appear?
  V2  Does /company/{n}/officers expose active_count / resigned_count? Which roles appear?
  V2b Does filter=active change total_results on /officers/{id}/appointments, or only the page?
      Does the list include the company being assessed?
  V3  Which risk-relevant booleans exist on /company/{n}?

Run:  uv run python -m scripts.probe_companies_house
"""


from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx

from app.config import get_settings

FIXTURES = Path(__file__).parent.parent / "tests" / "fixtures"
OUT = Path(__file__).parent.parent / "probe_output"

CANDIDATES = ["Timpson", "Greggs", "Evraz"]


def save(name: str, payload: Any, *, fixture: bool = False) -> None:
    target = (FIXTURES if fixture else OUT) / f"{name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, sort_keys=True))
    print(f"    saved {target.relative_to(Path.cwd())}")


async def main() -> None:
    settings = get_settings()
    auth = (settings.companies_house_api_key, "")
    base = settings.companies_house_base_url

    async with httpx.AsyncClient(auth=auth, timeout=20.0) as client:
        # ---------------- V1: search ----------------
        print("\n=== V1  /search/companies ===")
        for q in CANDIDATES:
            r = await client.get(f"{base}/search/companies", params={"q": q, "items_per_page": 10})
            r.raise_for_status()
            body = r.json()
            items = body.get("items", [])
            print(f"\n  q={q!r}  total_results={body.get('total_results')}  returned={len(items)}")
            top_keys = sorted(items[0].keys()) if items else []
            print(f"    item keys: {top_keys}")
            score_fields = [k for k in top_keys if "score" in k.lower() or k.startswith("_")]
            print(f"    score-like fields: {score_fields or 'NONE'}")
            for it in items[:6]:
                print(
                    f"      - {it.get('title')!r:<52} "
                    f"{it.get('company_number')}  {it.get('company_status')}"
                )
            statuses = {it.get("company_status") for it in items}
            print(f"    statuses present: {sorted(s for s in statuses if s)}")
            save(f"ch_search_{q.lower()}", body)

        # ---------------- V3: profile ----------------
        print("\n\n=== V3  /company/{number} ===")
        # Resolve numbers from the searches above (first exact-ish match per candidate).
        numbers: dict[str, str] = {}
        for q in CANDIDATES:
            body = json.loads((OUT / f"ch_search_{q.lower()}.json").read_text())
            for it in body.get("items", []):
                if it.get("company_status") == "active":
                    numbers[q] = it["company_number"]
                    break
            else:
                if body.get("items"):
                    numbers[q] = body["items"][0]["company_number"]

        RISK_FIELDS = [
            "company_status",
            "company_status_detail",
            "date_of_creation",
            "type",
            "has_insolvency_history",
            "has_charges",
            "undeliverable_registered_office_address",
            "registered_office_is_in_dispute",
            "accounts",
            "confirmation_statement",
        ]
        profiles: dict[str, dict] = {}
        for q, number in numbers.items():
            r = await client.get(f"{base}/company/{number}")
            if r.status_code != 200:
                print(f"  {q} ({number}): HTTP {r.status_code}")
                continue
            body = r.json()
            profiles[q] = body
            print(f"\n  {q} — {body.get('company_name')} ({number})")
            for f in RISK_FIELDS:
                present = f in body
                val = body.get(f)
                if isinstance(val, dict):
                    val = {
                        k: v for k, v in val.items() if k in ("overdue", "next_due", "last_accounts")
                    }
                mark = "OK  " if present else "MISS"
                print(f"    [{mark}] {f:<42} {val if present else ''}")
            save(f"ch_profile_{q.lower()}", body)

        # ---------------- V2: officers ----------------
        print("\n\n=== V2  /company/{number}/officers ===")
        officers_body: dict | None = None
        probe_company = numbers.get("Timpson") or next(iter(numbers.values()))
        r = await client.get(
            f"{base}/company/{probe_company}/officers", params={"items_per_page": 100}
        )
        r.raise_for_status()
        officers_body = r.json()
        print(f"  company {probe_company}")
        print(f"    top-level keys: {sorted(officers_body.keys())}")
        for f in ("active_count", "resigned_count", "total_results", "items_per_page"):
            print(f"    [{'OK  ' if f in officers_body else 'MISS'}] {f} = {officers_body.get(f)}")
        items = officers_body.get("items", [])
        roles = sorted({i.get("officer_role") for i in items if i.get("officer_role")})
        print(f"    roles present: {roles}")
        print(f"    item keys: {sorted(items[0].keys()) if items else []}")
        has_link = [i for i in items if i.get("links", {}).get("officer", {}).get("appointments")]
        print(f"    items with officer appointments link: {len(has_link)}/{len(items)}")
        save(f"ch_officers_{probe_company}", officers_body, fixture=False)

        # ---------------- V2b: appointment count semantics ----------------
        print("\n\n=== V2b /officers/{id}/appointments — COUNT SEMANTICS (design-critical) ===")
        # Prefer an officer that has resigned appointments somewhere, so filtered and unfiltered
        # totals can actually differ. Try several officers until we find one.
        probed = 0
        for officer in has_link:
            if probed >= 3:
                break
            link = officer["links"]["officer"]["appointments"]
            name = officer.get("name")

            r_all = await client.get(f"{base}{link}", params={"items_per_page": 1})
            if r_all.status_code != 200:
                continue
            all_body = r_all.json()

            r_act = await client.get(
                f"{base}{link}", params={"items_per_page": 1, "filter": "active"}
            )
            act_body = r_act.json() if r_act.status_code == 200 else {}

            # Ground truth: page through everything and count resigned_on is None.
            true_active = 0
            true_total = 0
            start = 0
            while True:
                rp = await client.get(
                    f"{base}{link}", params={"items_per_page": 50, "start_index": start}
                )
                if rp.status_code != 200:
                    break
                pb = rp.json()
                page = pb.get("items", [])
                if not page:
                    break
                true_total += len(page)
                true_active += sum(1 for a in page if not a.get("resigned_on"))
                start += len(page)
                if start >= (pb.get("total_results") or 0):
                    break

            print(f"\n  officer: {name!r}")
            print(f"    top-level keys           : {sorted(all_body.keys())}")
            for f in ("active_count", "resigned_count", "total_results", "is_corporate_officer"):
                print(f"    [{'OK  ' if f in all_body else 'MISS'}] {f} = {all_body.get(f)}")
            print(f"    unfiltered total_results : {all_body.get('total_results')}")
            print(f"    filter=active            : HTTP {r_act.status_code}, "
                  f"total_results={act_body.get('total_results')}")
            print(f"    HAND COUNT active        : {true_active}  (of {true_total} total)")

            verdict_filter = (
                "filter CHANGES total (trustworthy)"
                if act_body.get("total_results") == true_active
                and true_active != all_body.get("total_results")
                else "filter does NOT change total"
                if act_body.get("total_results") == all_body.get("total_results")
                else "inconclusive (no resignations to distinguish)"
            )
            print(f"    >> VERDICT: {verdict_filter}")

            # Does the list include the company under assessment?
            rp = await client.get(f"{base}{link}", params={"items_per_page": 50})
            includes_self = any(
                a.get("appointed_to", {}).get("company_number") == probe_company
                for a in rp.json().get("items", [])
            )
            print(f"    includes assessed company: {includes_self}")

            save(f"ch_appointments_{probed}", all_body)
            probed += 1


if __name__ == "__main__":
    asyncio.run(main())
