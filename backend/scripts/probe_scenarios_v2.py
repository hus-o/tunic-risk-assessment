"""Phase A2 v2: Targeted probes for scoring validation gaps."""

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

s = get_settings()
CH_BASE = s.companies_house_base_url
CH_AUTH = (s.companies_house_api_key, "")
TAVILY_BASE = s.tavily_base_url
TAVILY_KEY = s.tavily_api_key


async def ch_search(client, q, n=10):
    r = await client.get(f"{CH_BASE}/search/companies", params={"q": q, "items_per_page": n}, auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def ch_profile(client, num):
    r = await client.get(f"{CH_BASE}/company/{num}", auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def ch_officers(client, num, page=1):
    r = await client.get(f"{CH_BASE}/company/{num}/officers", params={"items_per_page": 50, "page": page}, auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def ch_appointments(client, oid, page=1):
    r = await client.get(f"{CH_BASE}/officers/{oid}/appointments", params={"items_per_page": 50, "page": page}, auth=CH_AUTH)
    return r.json() if r.status_code == 200 else {"error": r.status_code}


async def tavily(client, q, n=5):
    r = await client.post(
        f"{TAVILY_BASE}/search",
        json={"api_key": TAVILY_KEY, "query": q, "max_results": n, "search_depth": "advanced"},
    )
    if r.status_code != 200:
        return {"error": r.status_code, "body": r.text[:300]}
    return r.json()


def addr_str(a):
    return " ".join(p for p in [a.get("address_line_1", ""), a.get("locality", ""), a.get("postal_code", "")] if p).strip()


def oid_from_link(link):
    return link.rstrip("/").split("/")[-1] if link else None


async def main():
    t0 = time.monotonic()
    R = {}

    async with httpx.AsyncClient(timeout=30.0) as c:

        # ================================================================
        # A2-4: Company in liquidation/administration
        # ================================================================
        print("\n=== A2-4: Company in liquidation/administration ===")
        liq_candidates = [
            "08947034",   # ALPHA LABS LIMITED
            "04124644",   # MASH HOLDINGS LTD
            "07023617",   # PARK GROUP LTD
            "05059720",   # INTERFACEFLUID LIMITED
            "09898616",   # PODIUM INVESTMENTS LTD
            "11147022",   # WRIGHT ELECTRICAL
            "05433183",   # ALVAMAR LIMITED
            "07624482",   # CELLA ENERGY LIMITED
            "08138520",   # AQUARIAN FUND MANAGEMENT LIMITED
            "06215347",   # ABBEY WINDOWS (SWINDON) LIMITED
        ]
        for num in liq_candidates:
            if "a2_4" in R:
                break
            p = await ch_profile(c, num)
            if "error" in p:
                continue
            status = p.get("company_status", "")
            name = p.get("company_name", "?")
            print(f"  {name} ({num}): status={status}")
            if status in ("liquidation", "administration"):
                R["a2_4"] = {"name": name, "number": num, "status": status, "profile": p}
                (OUTPUT / "a2_4_liquidation.json").write_text(json.dumps(R["a2_4"], indent=2))
                print(f"     >> FOUND: insolvency={p.get('has_insolvency_history')}, charges={p.get('has_charges')}")
                print(f"        date_of_creation={p.get('date_of_creation')}")

        # ================================================================
        # A2-5: Dissolved company (already have fixture)
        # ================================================================
        print("\n=== A2-5: Dissolved company ===")
        R["a2_5"] = {"name": "TIMPSON CONSTRUCTION LTD", "number": "14613650", "status": "dissolved",
                      "note": "from Phase A search results"}
        print("  Timpson Construction Ltd (14613650) — dissolved (fixture from Phase A)")

        # ================================================================
        # A2-1: Director with many appointments at different addresses
        # Search specific companies known for having professional directors.
        # ================================================================
        print("\n=== A2-1: Director with many appointments at different addresses ===")
        target = None

        # Strategy: look up officers from mid-size companies, then check
        # their other appointments for address diversity.
        search_terms = [
            "secretaries limited", "corporate services", "nominee directors",
            "trustees limited", "fund management", "property investment",
        ]
        for term in search_terms:
            if target:
                break
            data = await ch_search(c, term, 10)
            for item in data.get("items", []):
                if target:
                    break
                if item.get("company_status") != "active":
                    continue
                co_num = item.get("company_number")
                co_name = item.get("title")
                officers = await ch_officers(c, co_num)
                if "error" in officers:
                    continue
                active = [o for o in officers.get("items", []) if not o.get("resigned_on")]
                if len(active) < 2:
                    continue
                print(f"  Checking {co_name} ({co_num}): {len(active)} active officers")
                for officer in active[:5]:
                    link = officer.get("links", {}).get("officer_appointments", "")
                    oid = oid_from_link(link)
                    if not oid:
                        continue
                    all_addrs = set()
                    for pg in range(1, 6):
                        apps = await ch_appointments(c, oid, page=pg)
                        if "error" in apps:
                            break
                        for app in apps.get("items", []):
                            all_addrs.add(addr_str(app.get("address", {})))
                        if not apps.get("next_page"):
                            break
                    ac = apps.get("active_count", 0)
                    if ac >= 3 and len(all_addrs) >= 2:
                        oname = officer.get("name", "?")
                        print(f"  >> SELECTED: {oname}: {ac} active, {len(all_addrs)} unique addresses")
                        # Fetch full appointment detail for fixture
                        detail = []
                        for pg in range(1, 6):
                            apps = await ch_appointments(c, oid, page=pg)
                            if "error" in apps:
                                break
                            for app in apps.get("items", []):
                                at = app.get("appointed_to", {})
                                detail.append({
                                    "company": at.get("company_name") if isinstance(at, dict) else "?",
                                    "number": at.get("company_number") if isinstance(at, dict) else "?",
                                    "address": addr_str(app.get("address", {})),
                                    "active": not (isinstance(at, dict) and at.get("resigned_on")),
                                })
                            if not apps.get("next_page"):
                                break
                        target = {
                            "director": oname, "director_id": oid,
                            "from_company": co_name, "from_company_number": co_num,
                            "active_count": ac, "unique_addresses": sorted(all_addrs),
                            "appointments": detail[:20],
                        }

        if target:
            R["a2_1"] = target
            (OUTPUT / "a2_1_director.json").write_text(json.dumps(target, indent=2))
        else:
            print("  No candidate found with diverse external addresses")

        # ================================================================
        # A2-2: Company genuinely accused in adverse media
        # ================================================================
        print("\n=== A2-2: Company genuinely accused in adverse media ===")
        a22_queries = [
            "HMRC tax fraud conviction UK limited company",
            "FCA banned fined UK company director",
            "money laundering conviction UK company limited",
            "fraud sentenced UK limited company director",
            "HMRC penalty evasion UK limited company",
            "FTSE company fined regulator UK",
        ]
        for q in a22_queries:
            if "a2_2" in R:
                break
            data = await tavily(c, q, 5)
            if "error" in data:
                print(f"  Tavily error: {data}")
                continue
            for result in data.get("results", []):
                title = result.get("title", "")
                content = result.get("content", "")
                url = result.get("url", "")
                combined = (title + " " + content).lower()
                has_company = any(s in combined for s in ["ltd", "limited", "plc", " llp"])
                has_action = any(w in combined for w in ["convicted", "guilty", "fine", "penalty", "sentenced", "banned", "fraud", "laundering", "enforcement"])
                if has_company and has_action:
                    print(f"  >> [{title[:80]}]")
                    R["a2_2"] = {"query": q, "title": title, "content": content[:3000], "url": url}
                    (OUTPUT / "a2_2_adverse.json").write_text(json.dumps(R["a2_2"], indent=2))
                    break

        # ================================================================
        # A2-3: Young company with overlapping director
        # ================================================================
        print("\n=== A2-3: Young company with overlapping director ===")
        one_year_ago = datetime.date.today() - datetime.timedelta(days=365)
        for term in ["ventures limited", "holdings limited", "capital limited", "consulting limited", "solutions limited"]:
            if "a2_3" in R:
                break
            data = await ch_search(c, term, 15)
            for item in data.get("items", []):
                if "a2_3" in R:
                    break
                creation = item.get("date_of_creation", "")
                if not creation:
                    continue
                try:
                    d = datetime.date.fromisoformat(creation)
                except ValueError:
                    continue
                if d <= one_year_ago:
                    continue
                co_num = item.get("company_number")
                co_name = item.get("title")
                officers = await ch_officers(c, co_num)
                if "error" in officers:
                    continue
                active = [o for o in officers.get("items", []) if not o.get("resigned_on")]
                print(f"  Young: {co_name} ({co_num}) created={creation} officers={len(active)}")
                for officer in active[:5]:
                    link = officer.get("links", {}).get("officer_appointments", "")
                    oid = oid_from_link(link)
                    if not oid:
                        continue
                    apps = await ch_appointments(c, oid)
                    if "error" in apps:
                        continue
                    ac = apps.get("active_count", 0)
                    if ac >= 2:
                        addrs = set(addr_str(a.get("address", {})) for a in apps.get("items", []))
                        R["a2_3"] = {
                            "company": co_name, "number": co_num, "created": creation,
                            "officer": officer.get("name"), "officer_role": officer.get("officer_role"),
                            "officer_active_count": ac, "officer_addresses": sorted(addrs),
                        }
                        (OUTPUT / "a2_3_young.json").write_text(json.dumps(R["a2_3"], indent=2))
                        print(f"    >> officer={officer.get('name')} has {ac} active, {len(addrs)} addresses")
                        break

        # ================================================================
        # A2-6: Company with many officers (use total_results > 50)
        # ================================================================
        print("\n=== A2-6: Company with 20+ officers ===")
        for term in ["HSBC Holdings", "Barclays plc", "Standard Chartered", "Rolls-Royce", "BAE Systems", "Lloyds Banking"]:
            if "a2_6" in R:
                break
            data = await ch_search(c, term, 5)
            for item in data.get("items", []):
                if item.get("company_status") != "active":
                    continue
                co_num = item.get("company_number")
                co_name = item.get("title")
                off = await ch_officers(c, co_num)
                if "error" in off:
                    continue
                total = off.get("total_results", 0)
                ac = off.get("active_count", 0)
                if total >= 20 or ac >= 20:
                    # Get page 2 for variety
                    off2 = await ch_officers(c, co_num, page=2)
                    all_active = [o for o in off.get("items", []) + off2.get("items", []) if not o.get("resigned_on")]
                    print(f"  {co_name} ({co_num}): active={ac}, total_results={total}")
                    R["a2_6"] = {
                        "company": co_name, "number": co_num, "active_count": ac,
                        "total_results": total,
                        "sample_officers": [{"name": o.get("name"), "role": o.get("officer_role")} for o in all_active[:15]],
                    }
                    (OUTPUT / "a2_6_many_officers.json").write_text(json.dumps(R["a2_6"], indent=2))
                    break

    elapsed = time.monotonic() - t0
    print(f"\n{'=' * 60}")
    print(f"Completed in {elapsed:.1f}s")
    print(f"Results: {list(R.keys())}")
    for k, v in R.items():
        if isinstance(v, dict):
            name = v.get("name") or v.get("company") or v.get("director") or v.get("title", "?")[:60]
            print(f"  {k}: {name}")


if __name__ == "__main__":
    asyncio.run(main())
