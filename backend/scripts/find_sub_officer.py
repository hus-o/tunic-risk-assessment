"""Find a director with external appointments at different addresses."""

from __future__ import annotations
import asyncio, httpx, json
from app.config import get_settings

s = get_settings()
CH = s.companies_house_base_url
AUTH = (s.companies_house_api_key, "")
OUT = "probe_output/scenarios"

def addr(a):
    return " ".join(p for p in [a.get("address_line_1",""), a.get("locality",""), a.get("postal_code","")] if p).strip()

def oid(o):
    """Extract officer ID from links.officer.appointments path."""
    link = o.get("links", {}).get("officer", {}).get("appointments", "")
    if not link:
        link = o.get("links", {}).get("officer_appointments", "")
    parts = link.strip("/").split("/")
    # path is /officers/{oid}/appointments — oid is second-to-last
    return parts[-2] if len(parts) >= 2 and parts[-1] == "appointments" else (parts[-1] if parts else None)

async def get(client, path, **kw):
    r = await client.get(f"{CH}{path}", params=kw, auth=AUTH)
    return r.json() if r.status_code == 200 else {}

async def main():
    async with httpx.AsyncClient(timeout=30) as c:
        # Step 1: Get Majithia's full appointment list
        off = await get(c, "/company/00675216/officers", items_per_page=50)
        majithia = None
        for o in off.get("items", []):
            if "MAJITHIA" in o.get("name", "").upper():
                majithia = o
                break
        if not majithia:
            print("Majithia not found"); return
        
        mid = oid(majithia)
        print(f"Officer ID: {mid}")
        
        all_apps = []
        page = 1
        while page <= 4:
            apps = await get(c, f"/officers/{mid}/appointments", items_per_page=50, page=page)
            all_apps.extend(apps.get("items", []))
            if not apps.get("next_page"):
                break
            page += 1
        
        active = [a for a in all_apps if not (isinstance(a.get("appointed_to"), dict) and a["appointed_to"].get("resigned_on"))]
        addrs = {}
        for a in active:
            at = a.get("appointed_to", {})
            cn = at.get("company_name", "?") if isinstance(at, dict) else "?"
            ad = addr(a.get("address", {}))
            addrs.setdefault(ad, []).append(cn)
        
        print(f"Fetched {len(all_apps)} appointments, {len(active)} active, {len(addrs)} unique addresses")
        for ad, cos in sorted(addrs.items(), key=lambda x: -len(x[1])):
            print(f"  [{len(cos):3d}] {ad}")
        
        # Step 2: Search each Timpson subsidiary for officers with external appointments
        print("\n--- Searching subsidiary officers for external directors ---")
        searched = set()
        for ad, cos in addrs.items():
            for cn in cos[:3]:
                if len(searched) > 20:
                    break
                results = await get(c, "/search/companies", q=cn, items_per_page=3)
                for item in results.get("items", []):
                    num = item.get("company_number", "")
                    if num in searched or num == "00675216":
                        continue
                    searched.add(num)
                    sub_off = await get(c, f"/company/{num}/officers", items_per_page=50)
                    for so in sub_off.get("items", []):
                        if so.get("resigned_on"):
                            continue
                        sid = oid(so)
                        if not sid:
                            continue
                        sapps = await get(c, f"/officers/{sid}/appointments", items_per_page=50)
                        sac = sapps.get("active_count", 0)
                        saddrs = set(addr(a.get("address", {})) for a in sapps.get("items", []))
                        if sac >= 3 and len(saddrs) >= 2:
                            sname = so.get("name", "?")
                            srole = so.get("officer_role", "?")
                            print(f"\n  >> {sname} ({srole}) from {item['title']} ({num})")
                            print(f"     active={sac}, addresses={len(saddrs)}")
                            details = []
                            for a in sapps.get("items", []):
                                at = a.get("appointed_to", {})
                                ocn = at.get("company_name", "?") if isinstance(at, dict) else "?"
                                oad = addr(a.get("address", {}))
                                is_active = not (isinstance(at, dict) and at.get("resigned_on"))
                                details.append({"company": ocn, "number": at.get("company_number","?") if isinstance(at, dict) else "?",
                                                "address": oad, "active": is_active})
                                if is_active:
                                    print(f"     {ocn:50s} {oad}")
                            result = {
                                "director": sname, "director_id": sid,
                                "from_company": item["title"], "from_company_number": num,
                                "active_count": sac, "unique_addresses": sorted(saddrs),
                                "appointments": details[:20],
                            }
                            with open(f"{OUT}/a2_1_director.json", "w") as f:
                                json.dump(result, f, indent=2)
                            print(f"\n  Saved to {OUT}/a2_1_director.json")
                            asyncio.get_event_loop().stop()
                            return

asyncio.run(main())
