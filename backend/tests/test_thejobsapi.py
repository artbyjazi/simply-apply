"""Opt-in feed and local filtering. No network requests."""

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.connectors.thejobsapi import API_URL, TheJobsAPIConnector
from app.schemas import SearchQuery


def posting(**changes):
    return {
        "id": 42,
        "organization": "Example",
        "title": "Backend Engineer",
        "description_text": "Python and Redis",
        "locations": [{"label": "Austin, TX"}, {"label": "Boston, MA"}],
        "url": "https://example.org/jobs/42",
        "apply_url": "https://example.org/jobs/42/apply",
        "posted_at": "2026-12-30T15:00:00Z",
        "remote": True,
        **changes,
    }


async def test_filters_across_pages_without_sending_search_terms():
    requests = []

    def respond(request):
        requests.append(str(request.url))
        if len(requests) == 1:
            rows = [posting(remote=False), posting(description_text="Java")]
            return httpx.Response(200, json={"jobs": rows, "next_cursor": "a+b"})
        salary = {"period": "YEAR", "source": "employer", "min": 90000, "currency": "USD"}
        return httpx.Response(200, json={"jobs": [posting(salary=salary), posting(salary=salary)]})

    query = SearchQuery(query="python engineer", location="Boston", remote_only=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        (job,) = await TheJobsAPIConnector().fetch(client, query)
    assert requests == [f"{API_URL}?limit=100", f"{API_URL}?limit=100&cursor=a%2Bb"]
    assert job.id == "thejobsapi:42" and job.company == "Example"
    assert job.location == "Austin, TX; Boston, MA" and job.remote
    assert job.apply_url == "https://example.org/jobs/42/apply"
    assert job.salary_min == 90000 and job.currency == "USD"
    assert job.posted_at.date().isoformat() == "2026-12-30"


def test_fallback_link_and_hourly_pay():
    connector = TheJobsAPIConnector()
    job = connector._normalize(posting(
        apply_url="javascript:void(0)", locations=None,
        salary={"period": "HOUR", "source": "employer", "min": 25},
    ))
    assert job.apply_url == "https://example.org/jobs/42"
    assert job.location == "US" and job.salary_min is None
    assert connector._normalize(posting(url=None, apply_url=None)) is None


@pytest.mark.parametrize("status,page,error", [
    (429, {}, httpx.HTTPStatusError),
    (200, {"jobs": None}, ValueError),
    (200, {"jobs": [], "next_cursor": "same"}, ValueError),
])
async def test_feed_failure_is_reported(status, page, error):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=page))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(error):
            await TheJobsAPIConnector().fetch(client, SearchQuery())


def test_settings_and_search_agree_on_opt_in():
    from app.connectors.registry import build_enabled
    from app.db import Base
    from app.routers.settings import _current
    from app.services import settings_store

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        settings = _current(db)
        assert "thejobsapi" in settings.available_sources
        assert "thejobsapi" not in settings.enabled_sources
        assert settings.enabled_sources == [c.source for c in build_enabled(db)]
        settings_store.set_list(db, settings_store.KEY_ENABLED_SOURCES, ["thejobsapi"])
        assert _current(db).enabled_sources == ["thejobsapi"]
        assert [c.source for c in build_enabled(db)] == ["thejobsapi"]
