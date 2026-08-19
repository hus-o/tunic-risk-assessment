"""Find external director by checking NEDs of small investment/property companies."""

from __future__ import annotations
import asyncio, httpx, json
from app.config import get_settings

s = get_settings()
CH = s.companies_house_base_url
AUTH = (s.companies_house_api_key, "")

def addr(a):
    return " ".join(p for p in [a.get("address_line_1",""), a.get("locality",""), a.get("postal_code","")] if p).strip()

def oid(o):
    link = o.get("links", {}).get("officer", {}).get("appointments", "")
    if not link:
        link = o.get("links", {}).get("officer_appointments", "")
    parts = link.strip("/").split("/")
    return parts[-2] if len(parts) >= 2 and parts[-1] == "appointments" else None

async def get(c, path, **kw):
    r = await c.get(f"{CH}{path}", params=kw, auth=AUTH)
    return r.json() if r.status_code == 200 else {}

async def check_officer(c, officer, source_co):
    """Check if an officer has external diverse appointments."""
    o_id = oid(officer)
    if not o_id:
        return None
    apps = await get(c, f"/officers/{o_id}/appointments", items_per_page=50)
    ac = apps.get("active_count", 0)
    if ac < 3:
        return None
    addrs = set()
    details = []
    for app in apps.get("items", []):
        a = addr(app.get("address", {}))
        addrs.add(a)
        at = app.get("appointed_to", {})
        cn = at.get("company_name", "?") if isinstance(at, dict) else "?"
        cnum = at.get("company_number", "?") if isinstance(at, dict) else "?"
        is_active = not (isinstance(at, dict) and at.get("resigned_on"))
        details.append({"company": cn, "number": cnum, "address": a, "active": is_active})
    if len(addrs) >= 2:
        return {
            "director": officer.get("name"), "director_id": o_id,
            "from_company": source_co, "from_company_number": "",
            "active_count": ac, "unique_addresses": sorted(addrs),
            "appointments": [d for d in details if d["active"]][:20],
        }
    return None

async def main():
    async with httpx.AsyncClient(timeout=30) as c:
        # Try companies that likely have NEDs with diverse boards
        # Investment companies, property developers, small-cap plcs
        for term in [
            "investment company limited", "property holdings plc",
            "real estate investment", "infrastructure fund",
            "technology ventures plc", "growth fund limited",
        ]:
            r = await c.get(f"{CH}/search/companies", params={"q": term, "items_per_page": 8}, auth=AUTH)
            if r.status_code != 200:
                continue
            for item in r.json().get("items", []):
                if item.get("company_status") != "active":
                    continue
                co_num = item["company_number"]
                co_name = item["title"]
                off = await get(c, f"/company/{co_num}/officers", items_per_page=50)
                active = [o for o in off.get("items", []) if not o.get("resigned_on")]
                if len(active) < 3:
                    continue
                for officer in active[:8]:
                    result = await check_officer(c, officer, co_name)
                    if result:
                        result["from_company_number"] = co_num
                        name = result["director"]
                        print(f"FOUND: {name} from {co_name} ({co_num})")
                        print(f"  active={result['active_count']}, addresses={len(result['unique_addresses'])}")
                        for d in result["appointments"]:
                            if d["active"]:
                                print(f"  [{d['company']:50s}] {d['address']}")
                        with open("probe_output/scenarios/a2_1_director.json", "w") as f:
                            json.dump(result, f, indent=2)
                        print(f"\nSaved to probe_output/scenarios/a2_1_director.json")
                        return
        print("No candidate found.")

asyncio.run(main())
