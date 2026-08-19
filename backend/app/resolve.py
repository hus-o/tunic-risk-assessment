"""Identity resolution. Exact only when there is one result and the normalised names match."""


from __future__ import annotations

import re
import unicodedata

import httpx

from app.config import get_settings
from app.errors import SourceError
from app.http import request_json
from app.schema import CompanyCandidate

# Suffixes stripped during normalisation; longest first.
_SUFFIX_RE = re.compile(
    r"(?:"
    r"united kingdom of great britain and northern ireland"
    r"|united kingdom"
    r"|england and wales"
    r"|england"
    r"|wales"
    r"|scotland"
    r"|northern ireland"
    r"|public limited company"
    r"|limited"
    r"|ltd"
    r"|plc"
    r"|llp"
    r"|lp"
    r"|&\s*co\.?\s*ltd"
    r"|&\s*co\.?"
    r"|\bthe\b"
    r")\b",
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]")


def normalise_name(raw: str) -> str:
    """Case-fold, strip suffixes, remove punctuation, collapse whitespace."""
    s = raw.lower()
    s = unicodedata.normalize("NFKD", s)
    s = _SUFFIX_RE.sub("", s)
    s = _NON_ALNUM_RE.sub(" ", s)
    s = _MULTI_SPACE_RE.sub(" ", s).strip()
    return s


async def ch_search(
    client: httpx.AsyncClient,
    name: str,
    *,
    deadline: float,
) -> list[dict]:
    """Call the Companies House search/name endpoint. Returns list of company dicts."""
    settings = get_settings()
    url = f"{settings.companies_house_base_url}/search/companies"
    response_json = await request_json(
        client,
        "GET",
        url,
        deadline=deadline,
        params={"q": name},
        auth=(settings.companies_house_api_key, ""),
    )
    if response_json is None:
        raise SourceError("CH search returned no data")
    return response_json.get("items", [])


def classify_results(
    results: list[dict],
    supplied_normalised: str,
) -> tuple[str, list[CompanyCandidate]]:
    """Classify CH results into exact / ambiguous / none."""
    candidates = []
    for item in results:
        raw_name = item.get("title", "")
        candidates.append(
            CompanyCandidate(
                company_name=raw_name,
                registration_number=item.get("company_number", ""),
                company_status=item.get("company_status"),
                registered_address=item.get("address_snippet"),
                incorporation_date=None,  # not provided by CH search
            )
        )

    if len(candidates) == 0:
        return "none", []

    if len(candidates) == 1:
        match_normalised = normalise_name(candidates[0].company_name)
        if match_normalised == supplied_normalised:
            return "exact", candidates

    return "ambiguous", candidates