"""Tests for guards.py (Phase F5)."""

from __future__ import annotations

from app.adapters.base import CompanyContext
from app.llm.guards import (
    _entity_check,
    _verbatim_check,
    distinctive_tokens,
    validate_findings,
)


def _ctx(**overrides) -> CompanyContext:
    defaults = {
        "registration_number": "00502851",
        "request_id": "test-req",
        "supplied_name": "GREGGS PLC",
        "director_surnames": ("HUTTON", "WEEDALL"),
    }
    defaults.update(overrides)
    return CompanyContext(**defaults)


# --- distinctive_tokens ---


class TestDistinctiveTokens:
    def test_basic(self):
        tokens = distinctive_tokens("GREGGS PLC")
        assert "greggs" in tokens
        assert "plc" not in tokens

    def test_generic_stripped(self):
        tokens = distinctive_tokens("APEX SOLUTIONS LIMITED")
        assert "solutions" not in tokens
        assert "limited" not in tokens
        assert "apex" in tokens

    def test_short_tokens_excluded(self):
        tokens = distinctive_tokens("AB PLC")
        assert tokens == set()


# --- _verbatim_check ---


class TestVerbatimCheck:
    def test_match_found(self):
        snippets = [
            {"content": "Greggs reported record profits this quarter", "title": "Profit Rise"}
        ]
        assert _verbatim_check("record profits", snippets) is True

    def test_no_match(self):
        snippets = [
            {"content": "Greggs reported record profits this quarter", "title": "Profit Rise"}
        ]
        assert _verbatim_check("massive losses", snippets) is False

    def test_whitespace_normalised(self):
        snippets = [{"content": "Greggs  reported   record  profits", "title": ""}]
        assert _verbatim_check("Greggs reported record profits", snippets) is True


# --- _entity_check ---


class TestEntityCheck:
    def test_registration_number_match(self):
        snippet = {"content": "Company 00502851 reported strong results", "title": ""}
        matched_on, confirmed = _entity_check(snippet, _ctx())
        assert matched_on == "registration_number"
        assert confirmed is True

    def test_director_name_match(self):
        snippet = {
            "content": "CEO Roger Hutton announced the new strategy",
            "title": "",
        }
        matched_on, confirmed = _entity_check(snippet, _ctx())
        assert matched_on == "director_name"
        assert confirmed is True

    def test_distinctive_name_match(self):
        snippet = {
            "content": "Greggs bakery chain reported record profits",
            "title": "",
        }
        matched_on, confirmed = _entity_check(snippet, _ctx())
        assert matched_on == "distinctive_name_tokens"
        assert confirmed is True

    def test_no_match(self):
        snippet = {
            "content": "Some random company had problems today",
            "title": "",
        }
        matched_on, confirmed = _entity_check(snippet, _ctx())
        assert matched_on is None
        assert confirmed is False


# --- validate_findings ---


class TestValidateFindings:
    def test_confirmed_finding(self):
        snippets = [
            {
                "content": "Greggs PLC was fined £500,000 for food safety violations",
                "title": "Greggs Fined",
                "url": "https://example.com/1",
                "found_via": "adverse_query",
            }
        ]
        extraction = {
            "coverage": "found",
            "findings": [
                {
                    "summary": "Greggs fined for food safety",
                    "topics": ["regulatory"],
                    "evidence_quote": "Greggs PLC was fined £500,000",
                    "subject_role": "accused",
                }
            ],
        }
        result = validate_findings(extraction, _ctx(), snippets)

        assert result["coverage"] == "found"
        assert len(result["findings"]) == 1
        assert result["findings"][0]["entity_confirmed"] is True
        assert result["findings"][0]["matched_on"] == "distinctive_name_tokens"

    def test_unconfirmed_finding_demoted(self):
        snippets = [
            {
                "content": "Some other company was fined for fraud today",
                "title": "Other Fined",
                "url": "https://example.com/2",
                "found_via": "adverse_query",
            }
        ]
        extraction = {
            "coverage": "found",
            "findings": [
                {
                    "summary": "Other company fined",
                    "topics": ["fraud"],
                    "evidence_quote": "Some other company was fined for fraud",
                    "subject_role": "accused",
                }
            ],
        }
        result = validate_findings(extraction, _ctx(), snippets)

        assert len(result["findings"]) == 0
        assert len(result["unconfirmed_mentions"]) == 1
        assert result["unconfirmed_mentions"][0]["entity_confirmed"] is False

    def test_hallucinated_quote_rejected(self):
        snippets = [
            {
                "content": "Greggs reported profits today",
                "title": "Profits",
                "url": "https://example.com/3",
                "found_via": "neutral_query",
            }
        ]
        extraction = {
            "coverage": "found",
            "findings": [
                {
                    "summary": "Greggs fined heavily",
                    "topics": ["regulatory"],
                    "evidence_quote": "Greggs was fined £10 million by the FCA",
                    "subject_role": "accused",
                }
            ],
        }
        result = validate_findings(extraction, _ctx(), snippets)

        assert len(result["findings"]) == 0
        assert len(result["unconfirmed_mentions"]) == 0

    def test_empty_findings(self):
        extraction = {"coverage": "none", "findings": []}
        result = validate_findings(extraction, _ctx(), [])

        assert result["coverage"] == "none"
        assert result["findings"] == []
        assert result["unconfirmed_mentions"] == []

    def test_victim_not_perpetrator(self):
        """Greggs impersonation victim — should not score as accused."""
        snippets = [
            {
                "content": (
                    "Aftab Baig defrauded Leeds City Council while posing as a Greggs "
                    "area manager to claim COVID grants"
                ),
                "title": "Fake Greggs Manager Jailed",
                "url": "https://example.com/4",
                "found_via": "adverse_query",
            }
        ]
        extraction = {
            "coverage": "found",
            "findings": [
                {
                    "summary": "Fake Greggs manager jailed for fraud",
                    "topics": ["fraud"],
                    "evidence_quote": (
                        "Aftab Baig defrauded Leeds City Council "
                        "while posing as a Greggs"
                    ),
                    "subject_role": "victim",
                }
            ],
        }
        result = validate_findings(extraction, _ctx(), snippets)

        assert len(result["findings"]) == 1
        assert result["findings"][0]["entity_confirmed"] is True
        assert result["findings"][0]["matched_on"] == "distinctive_name_tokens"
