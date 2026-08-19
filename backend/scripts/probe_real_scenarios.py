"""
Phase A2: Real-world scenario probes for scoring validation.

Scenarios:
  A2-1: Director with many appointments at DIFFERENT addresses (true positive for director overlap)
  A2-2: Company genuinely accused in adverse media
  A2-3: Young company (<12mo) with an overlapping director
  A2-4: Company in liquidation/administration
  A2-5: Dissolved company (from existing fixtures)
  A2-6: Company with 20+ officers
"""

from __future__ import annotations

import asyncio
import datetime
import json
import time
from pathlib import Path

import httpx

from app.config import get_settings

OUTPUT = Path(__file__).parent.parent / "probe_output" / "scenarios"
OUTPUT.mkdir(parents=True, exist_ok=True)

settings = get_settings()
CH_BASE = settings.companies_house_base_url
CH_AUTH = (settings.companies_house_api_key, "")
TAVILY_BASE = settings.tavily_base_url
TAVILY_KEY = settings.tavily_api_key


async def ch_search(client, name, count=10):
    r = await client.get(f"{CH_BASE}/search/companies", params={"q": name, "items_per_page": count}, auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code, "body": r.text[:200]}


async def ch_profile(client, num):
    r = await client.get(f"{CH_BASE}/company/{num}", auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def ch_officers(client, num, page=1):
    r = await client.get(f"{CH_BASE}/company/{num}/officers", params={"items_per_page": 50, "page": page}, auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def ch_appointments(client, officer_id, page=1):
    r = await client.get(f"{CH_BASE}/officers/{officer_id}/appointments", params={"items_per_page": 50, "page": page}, auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def tavily_search(client, query, num_results=5):
    r = await client.post(f"{TAVILY_BASE}/search", json={"api_key": TAVILY_KEY, "query": query, "max_results": num_results, "search_depth": "advanced"})
    return r.json() if r.status_code == 200 else {"error": r.status_code, "body": r.text[:200]}


def addr_str(addr):
    parts = [addr.get("address_line_1", ""), addr.get("locality", ""), addr.get("postal_code", "")]
    return " ".join(p for p in parts if p).strip()


def officer_id_from_link(link):
    if not link:
        return None
    return link.rstrip("/").split("/")[-1]


async def main():
    t0 = time.monotonic()
    results = {}
    async with httpx.AsyncClient(timeout=30.0) as client:

        # ================================================================
        # A2-4: Company in liquidation/administration
        # CH search doesn't filter by status. Use known liquidated companies.
        # ================================================================
        print("\n=== A2-4: Company in liquidation/administration ===")
        # Known UK companies that went into liquidation/administration
        liquidation_candidates = [
            ("03958045", "BHS LIMITED"),        # BHS — went into liquidation 2016
            ("04190206", "CARILLON PLC"),         # Carillion — liquidation 2018
            ("00194789", "THOMAS COOK GROUP PLC"), # Thomas Cook — liquidation 2019
            ("02613646", "DEBENHAMS PLC"),         # Debenhams — administration 2020
        ]
        for co_num, co_name in liquidation_candidates:
            profile = await ch_profile(client, co_num)
            if "error" not in profile:
                status = profile.get("company_status", "")
                if status in ("liquidation", "administration"):
                    results["a2_4"] = {"name": co_name, "number": co_num, "status": status, "profile": profile}
                    (OUTPUT / "a2_4_liquidation.json").write_text(json.dumps(results["a2_4"], indent=2))
                    print(f"  {co_name} ({co_num}) status={status}")
                    print(f"     insolvency: {profile.get('has_insolvency_history')}, charges: {profile.get('has_charges')}")
                    print(f"     address_dispute: {profile.get('registered_office_is_in_dispute')}")
                    print(f"     undeliverable: {profile.get('undeliverable_registered_office_address')}")
                    break
                else:
                    print(f"  {co_name} ({co_num}): status={status} (not liquidation/admin)")
            else:
                print(f"  {co_name} ({co_num}): lookup failed")

        # ================================================================
        # A2-5: Dissolved company
        # ================================================================
        print("\n=== A2-5: Dissolved company ===")
        r = await client.get(f"{CH_BASE}/company/14613650", auth=CH_AUTH)
        if r.status_code == 200:
            profile = r.json()
            results["a2_5"] = {"name": "TIMPSON CONSTRUCTION LTD", "number": "14613650", "status": profile.get("company_status"), "profile": profile}
            (OUTPUT / "a2_5_dissolved.json").write_text(json.dumps(results["a2_5"], indent=2))
            print(f"  Timpson Construction Ltd — status={profile.get('company_status')}")
            print(f"     insolvency: {profile.get('has_insolvency_history')}, charges: {profile.get('has_charges')}")
            print(f"     date_of_dissolution: {profile.get('date_of_dissolution')}")
        else:
            print(f"  Failed: HTTP {r.status_code}")

        # ================================================================
        # A2-1: Director with many appointments at DIFFERENT addresses
        # Strategy: search specific sectors known for multi-appointment directors
        # (investment firms, property companies, professional services)
        # ================================================================
        print("\n=== A2-1: Director with many appointments at different addresses ===")
        target_director = None
        # These are companies where directors are likely to have external appointments
        search_candidates = [
            "investments limited", "capital limited", "ventures limited",
            "property limited", "holdings limited", "ventures plc",
        ]
        for search_term in search_candidates:
            if target_director:
                break
            data = await ch_search(client, search_term, 10)
            if "error" in data:
                continue
            for item in data.get("items", []):
                if target_director:
                    break
                if item.get("company_status") != "active":
                    continue
                co_num = item.get("company_number")
                co_name = item.get("title")
                officers = await ch_officers(client, co_num)
                if "error" in officers:
                    continue
                active_officers = [o for o in officers.get("items", []) if not o.get("resigned_on")]
                if len(active_officers) < 3:
                    continue
                print(f"  Checking {co_name} ({co_num}): {len(active_officers)} active officers")
                for officer in active_officers[:5]:
                    link = officer.get("links", {}).get("officer_appointments", "")
                    oid = officer_id_from_link(link)
                    if not oid:
                        continue
                    # Fetch ALL pages to get full address picture
                    all_addrs = set()
                    all_companies = []
                    page = 1
                    while page <= 5:
                        apps = await ch_appointments(client, oid, page=page)
                        if "error" in apps:
                            break
                        for app in apps.get("items", []):
                            a = addr_str(app.get("address", {}))
                            at = app.get("appointed_to", {})
                            co_n = at.get("company_name") if isinstance(at, dict) else "?"
                            all_addrs.add(a)
                            all_companies.append({"name": co_n, "addr": a, "active": not (isinstance(at, dict) and at.get("resigned_on"))})
                        next_page = apps.get("next_page")
                        if not next_page:
                            break
                        page += 1
                    active_count = apps.get("active_count", 0)
                    if active_count >= 3 and len(all_addrs) >= 2:
                        officer_name = officer.get("name", "?")
                        print(f"    >> SELECTED: {officer_name}: {active_count} active, {len(all_addrs)} unique addresses")
                        target_director = {
                            "director": officer_name,
                            "director_id": oid,
                            "from_company": co_name,
                            "from_company_number": co_num,
                            "active_count": active_count,
                            "unique_addresses": sorted(all_addrs),
                            "sample_appointments": all_companies[:10],
                        }

        if target_director:
            results["a2_1"] = target_director
            (OUTPUT / "a2_1_director.json").write_text(json.dumps(results["a2_1"], indent=2))
        else:
            print("  No candidate found — need more officer lookups")

        # ================================================================
        # A2-2: Company genuinely accused in adverse media
        # ================================================================
        print("\n=== A2-2: Company genuinely accused in adverse media ===")
        queries = [
            "FCA fine UK company limited payment processing",
            "HMRC tax fraud UK company limited conviction",
            "data breach fine UK company limited ICO",
        ]
        for q in queries:
            if "a2_2" in results:
                break
            data = await tavily_search(client, q, 5)
            if "error" in data:
                print(f"  Tavily error: {data.get('error')}")
                continue
            for result in data.get("results", []):
                title = result.get("title", "")
                content = result.get("content", "")
                url = result.get("url", "")
                # Check for UK company legal suffixes in title
                has_suffix = any(s in title for s in ["Ltd", "Limited", "plc", "PLC", "LLP", "Plc"])
                if not has_suffix:
                    continue
                print(f"  [{title[:80]}]")
                # Also check content for conviction/fine language
                conviction_words = ["fine", "penalty", "convicted", "guilty", "breach", "violation", "sanctioned"]
                if any(w in content.lower() for w in conviction_words):
                    results["a2_2"] = {
                        "query": q,
                        "title": title,
                        "content": content[:3000],
                        "url": url,
                    }
                    (OUTPUT / "a2_2_adverse.json").write_text(json.dumps(results["a2_2"], indent=2))
                    print(f"  >> FOUND: {title}")
                    break

        # ================================================================
        # A2-3: Young company (<12mo) with overlapping director
        # Search for very recently incorporated companies with common names
        # that suggest directors may have other appointments.
        # ================================================================
        print("\n=== A2-3: Young company with overlapping director ===")
        one_year_ago = datetime.date.today() - datetime.timedelta(days=365)
        young_searches = ["solutions limited", "consulting limited", "ventures limited", "capital limited"]
        for search_term in young_searches:
            if "a2_3" in results:
                break
            r = await client.get(
                f"{CH_BASE}/search/companies",
                params={"q": search_term, "items_per_page": 15},
                auth=CH_AUTH,
            )
            if r.status_code != 200:
                continue
            for item in r.json().get("items", []):
                if "a2_3" in results:
                    break
                creation = item.get("date_of_creation", "")
                if not creation:
                    continue
                d = datetime.date.fromisoformat(creation)
                if d <= one_year_ago:
                    continue
                co_num = item.get("company_number")
                co_name = item.get("title")
                officers = await ch_officers(client, co_num)
                if "error" in officers:
                    continue
                active = [o for o in officers.get("items", []) if not o.get("resigned_on")]
                print(f"  Young: {co_name} ({co_num}) created={creation} officers={len(active)}")
                for officer in active[:5]:
                    link = officer.get("links", {}).get("officer_appointments", "")
                    oid = officer_id_from_link(link)
                    if not oid:
                        continue
                    apps = await ch_appointments(client, oid)
                    if "error" in apps:
                        continue
                    ac = apps.get("active_count", 0)
                    if ac >= 2:
                        # Get all addresses for this officer's other appointments
                        other_addrs = set()
                        for app in apps.get("items", []):
                            a = addr_str(app.get("address", {}))
                            other_addrs.add(a)
                        results["a2_3"] = {
                            "company": co_name,
                            "number": co_num,
                            "created": creation,
                            "officer": officer.get("name"),
                            "officer_role": officer.get("officer_role"),
                            "officer_active_count": ac,
                            "officer_addresses": sorted(other_addrs),
                        }
                        (OUTPUT / "a2_3_young.json").write_text(json.dumps(results["a2_3"], indent=2))
                        print(f"    >> SELECTED: officer={officer.get('name')} has {ac} active appointments, {len(other_addrs)} addresses")
                        break

        # ================================================================
        # A2-6: Company with 20+ officers
        # Search for large companies in different sectors.
        # ================================================================
        print("\n=== A2-6: Company with 20+ officers ===")
        large_co_searches = [
            "HSBC Holdings", "Vodafone Group", "BT Group", "Unilever",
            "BP plc", "Rolls-Royce", "GlaxoSmithKline", "AstraZeneca",
            "Barclays plc", "Lloyds Banking", "NatWest Group",
        ]
        for search_term in large_co_searches:
            if "a2_6" in results:
                break
            data = await ch_search(client, search_term, 5)
            if "error" in data:
                continue
            for item in data.get("items", []):
                if item.get("company_status") != "active":
                    continue
                co_num = item.get("company_number")
                co_name = item.get("title")
                officers = await ch_officers(client, co_num)
                if "error" in officers:
                    continue
                # active_count may not be present; count from items
                active_list = [o for o in officers.get("items", []) if not o.get("resigned_on")]
                # If first page has 50, there are more — check page 2
                if officers.get("total_results", 0) > 50 or len(active_list) >= 20:
                    active_count = officers.get("active_count") or len(active_list)
                    print(f"  {co_name} ({co_num}): ~{active_count} active officers (total_results={officers.get('total_results')})")
                    results["a2_6"] = {
                        "company": co_name,
                        "number": co_num,
                        "active_count": active_count,
                        "total_results": officers.get("total_results"),
                        "sample_officers": [
                            {"name": o.get("name"), "role": o.get("officer_role")}
                            for o in active_list[:10]
                        ],
                    }
                    (OUTPUT / "a2_6_many_officers.json").write_text(json.dumps(results["a2_6"], indent=2))
                    break

    elapsed = time.monotonic() - t0
    print(f"\n{'=' * 60}")
    print(f"Completed in {elapsed:.1f}s")
    print(f"Results found: {list(results.keys())}")
    print(f"Saved to: {OUTPUT}")


if __name__ == "__main__":
    asyncio.run(main())
