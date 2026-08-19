"""Importing this package registers every adapter so the orchestrator can resolve them by jurisdiction."""

from app.adapters.companies_house import CompaniesHouseAdapter  # noqa: F401
from app.adapters.news_tavily import NewsAdapter  # noqa: F401
from app.adapters.opensanctions import OpenSanctionsAdapter  # noqa: F401