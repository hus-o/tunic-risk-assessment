"""Capture a demo assessment to a file.

Usage: uv run python scripts/capture_demo.py <registration_number> <company_name> <output.json>
Runs POST /api/assessments + stream, writes the finalized CompanyRiskProfile as JSON.
"""

from __future__ import annotations

import json
import sys
import urllib.request

BASE = "http://localhost:8000"


def main() -> None:
    number, name, out_path = sys.argv[1], sys.argv[2], sys.argv[3]

    req = urllib.request.Request(
        f"{BASE}/api/assessments",
        data=json.dumps(
            {"registration_number": number, "company_name": name, "jurisdiction": "GB"}
        ).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        request_id = json.loads(res.read())["request_id"]

    stream_req = urllib.request.Request(f"{BASE}/api/assessments/{request_id}/stream")
    profile = None
    with urllib.request.urlopen(stream_req, timeout=60) as res:
        event = None
        data = ""
        for raw in res:
            line = raw.decode().rstrip("\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
            elif line == "":
                if event == "finalized":
                    profile = json.loads(data)
                event = None
                data = ""

    if profile is None:
        print("no finalized event captured", file=sys.stderr)
        sys.exit(1)

    with open(out_path, "w") as f:
        json.dump(profile, f, indent=2)
    print(
        f"{profile.get('company_name', '?')} -> {profile.get('risk_tier')} "
        f"({profile.get('risk_points')} pts, completeness {profile.get('completeness_score')})"
    )


if __name__ == "__main__":
    main()