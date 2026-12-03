from datetime import datetime, timezone

import httpx
import pytest

from app.connectors.cerulean import CeruleanConnector
from app.schemas import SearchQuery


def listing(slug: str) -> dict:
    return {
        "slug": slug, "title": "Watchmaker", "brand": {"name": "Example House"},
        "city": "Geneva", "region": "Geneva", "country": "Switzerland",
        "url": f"https://ceruleanjobs.com/jobs/{slug}/",
        "localizedUrl": f"https://ceruleanjobs.ch/emplois/{slug}/",
        "summary": "Service watches.", "datePosted": "2026-11-30T15:34:21Z",
    }


async def test_search_through_registry_preserves_credit_and_pages_by_rows_read():
    from app.connectors.registry import discover

    connector = discover()["cerulean"]()
    offsets = []

    def page(request: httpx.Request):
        assert request.url.host == "ceruleanjobs.com"
        assert request.url.params["query"] == "watchmaker"
        assert request.url.params["location"] == "Geneva"
        assert request.url.params["limit"] == "48"
        offset = int(request.url.params["offset"])
        offsets.append(offset)
        rows = {
            0: [listing("a"), listing("b")],
            2: [listing("b"), {"slug": "no-listing-link"}],
            4: [listing("c"), listing("d")],
        }[offset]
        return httpx.Response(200, json={"results": rows, "hasMore": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(page)) as client:
        rows = await connector.fetch(client, SearchQuery(query="watchmaker", location="Geneva", limit=3))
    assert offsets == [0, 2, 4]
    assert [row.id for row in rows] == ["cerulean:a", "cerulean:b", "cerulean:c"]
    job = rows[0]
    assert job.company == "Example House" and job.source == "cerulean"
    assert job.location == "Geneva, Switzerland"
    assert job.description == "Service watches."
    assert job.posted_at == datetime(2026, 11, 30, 15, 34, 21, tzinfo=timezone.utc)
    assert job.apply_url == listing("a")["url"] + "?utm_source=simply-apply&utm_medium=feed&utm_campaign=jobs-feed"


def test_referral_tags_preserve_listing_identity_other_query_values_and_fragment():
    raw = listing("buyer")
    raw["url"] += "?locale=en&tag=a&tag=b&utm_source=old&utm_source=older#apply"
    job = CeruleanConnector()._normalize(raw)
    assert job is not None and job.id == "cerulean:buyer"
    link = httpx.URL(job.apply_url)
    assert link.path == "/jobs/buyer/" and link.fragment == "apply"
    assert link.params.get_list("utm_source") == ["simply-apply"]
    assert link.params["utm_medium"] == "feed" and link.params["utm_campaign"] == "jobs-feed"
    assert link.params["locale"] == "en" and link.params.get_list("tag") == ["a", "b"]


async def test_remote_only_skips_a_source_without_a_remote_flag():
    def unexpected(request):
        pytest.fail("A remote-only search should not request Cerulean listings")

    async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected)) as client:
        assert await CeruleanConnector().fetch(client, SearchQuery(remote_only=True)) == []


@pytest.mark.parametrize(("status", "body", "error"), [
    (429, {}, httpx.HTTPStatusError),
    (200, {"results": {}}, ValueError),
])
async def test_api_failures_are_reported_to_the_search_service(status, body, error):
    transport = httpx.MockTransport(lambda req: httpx.Response(status, json=body))
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(error):
            await CeruleanConnector().fetch(client, SearchQuery())


async def test_default_feed_stops_on_empty_page():
    def page(request: httpx.Request):
        assert dict(request.url.params) == {"limit": "48", "offset": "0"}
        return httpx.Response(200, json={"results": [], "hasMore": False})

    async with httpx.AsyncClient(transport=httpx.MockTransport(page)) as client:
        assert await CeruleanConnector().fetch(client, SearchQuery()) == []
