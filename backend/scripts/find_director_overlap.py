"""Quick probe: find directors with external appointments at different addresses."""

from __future__ import annotations
import asyncio, httpx, json
from app.config import get_settings

s = get_settings()
CH_BASE = s.companies_house_base_url
CH_AUTH = (s.companies_house_api_key, "")

def addr_str(a):
    return " ".join(p for p in [a.get("address_line_1",""), a.get("locality",""), a.get("postal_code","")] if p).strip()

def get_oid(officer):
    link = officer.get("links", {}).get("officer_appointments", "")
    if not link:
        link = officer.get("links", {}).get("officer", {}).get("appointments", "")
    return link.rstrip("/").split("/")[-1] if link else None

async def main():
    async with httpx.AsyncClient(timeout=30) as c:
        # Search for mid-size companies where directors likely have external boards
        # Law firms, accountancy practices, and corporate advisors
        search_terms = [
            "solicitors limited", "accountants limited", "advisors limited",
            "consultancy limited", "partnership llp", "law limited",
        ]
        found = False
        for term in search_terms:
            if found:
                break
            r = await c.get(f"{CH_BASE}/search/companies",
                params={"q": term, "items_per_page": 10}, auth=CH_AUTH)
            if r.status_code != 200:
                continue
            for item in r.json().get("items", []):
                if found:
                    break
                if item.get("company_status") != "active":
                    continue
                co_num = item["company_number"]
                co_name = item["title"]
                r2 = await c.get(f"{CH_BASE}/company/{co_num}/officers",
                    params={"items_per_page": 50}, auth=CH_AUTH)
                if r2.status_code != 200:
                    continue
                off = r2.json()
                active = [o for o in off.get("items", []) if not o.get("resigned_on")]
                if len(active) < 2:
                    continue
                for officer in active[:5]:
                    oid = get_oid(officer)
                    if not oid:
                        continue
                    r3 = await c.get(f"{CH_BASE}/officers/{oid}/appointments",
                        params={"items_per_page": 50}, auth=CH_AUTH)
                    if r3.status_code != 200:
                        continue
                    apps = r3.json()
                    ac = apps.get("active_count", 0)
                    addrs = set()
                    details = []
                    for app in apps.get("items", []):
                        a = addr_str(app.get("address", {}))
                        addrs.add(a)
                        at = app.get("appointed_to", {})
                        cn = at.get("company_name", "?") if isinstance(at, dict) else "?"
                        details.append({"company": cn, "address": a,
                                        "active": not (isinstance(at, dict) and at.get("resigned_on"))})
                    if ac >= 3 and len(addrs) >= 2:
                        name = officer.get("name", "?")
                        role = officer.get("officer_role", "?")
                        print(f"FOUND: {name} ({role}) from {co_name} ({co_num})")
                        print(f"  active={ac}, unique_addresses={len(addrs)}")
                        for d in details:
                            if d["active"]:
                                print(f"  [{d['company']:50s}] {d['address']}")
                        result = {
                            "director": name, "director_id": oid,
                            "from_company": co_name, "from_company_number": co_num,
                            "active_count": ac, "unique_addresses": sorted(addrs),
                            "appointments": details[:20],
                        }
                        with open("probe_output/scenarios/a2_1_director.json", "w") as f:
                            json.dump(result, f, indent=2)
                        found = True
                        break
        if not found:
            print("No director with diverse external addresses found via search.")
            print("Falling back to known data: Greggs Richard Hutton")

asyncio.run(main())
