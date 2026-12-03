"""Cerulean's key-free search API for jobs at luxury employers worldwide."""

from __future__ import annotations

from datetime import datetime

import httpx

from app.connectors.base import DEFAULT_TIMEOUT, JobConnector
from app.schemas import JobRecord, SearchQuery

API_URL = "https://ceruleanjobs.com/api/search"
PAGE_SIZE = 48  # Cerulean's maximum per request.
MAX_PAGES = 5  # Simply Apply accepts a search limit of up to 200.


class CeruleanConnector(JobConnector):
    source = "cerulean"
    label = "Cerulean (luxury jobs)"

    async def fetch(self, client: httpx.AsyncClient, q: SearchQuery) -> list[JobRecord]:
        # The feed does not declare which roles can be done remotely.
        if q.remote_only or q.limit <= 0:
            return []

        params: dict[str, str | int] = {"limit": PAGE_SIZE}
        if q.query.strip():
            params["query"] = q.query.strip()
        if q.location.strip():
            params["location"] = q.location.strip()

        jobs: dict[str, JobRecord] = {}
        offset = 0
        for _ in range(MAX_PAGES):
            params["offset"] = offset
            response = await client.get(
                API_URL,
                params=params,
                timeout=DEFAULT_TIMEOUT,
                headers={"User-Agent": "SimplyApply (+https://github.com/artbyjazi/simply-apply)"},
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise ValueError("Cerulean returned an invalid search response")
            rows = data["results"]
            for row in rows:
                record = self._normalize(row)
                if record and self.matches(q, record.title, record.description, record.location):
                    jobs.setdefault(record.id, record)
                    if len(jobs) >= q.limit:
                        return list(jobs.values())
            if not rows or not data.get("hasMore"):
                break
            offset += len(rows)
        return list(jobs.values())

    def _normalize(self, row: dict) -> JobRecord | None:
        if not isinstance(row, dict):
            return None
        slug, title, url = row.get("slug"), row.get("title"), row.get("url")
        if not slug or not title:
            return None
        if not isinstance(url, str) or not url.startswith("https://ceruleanjobs.com/jobs/"):
            return None
        places = (row.get("city"), row.get("region"), row.get("country"))
        try:
            posted_at = datetime.fromisoformat(row["datePosted"]) if row.get("datePosted") else None
        except ValueError:
            posted_at = None
        return JobRecord(
            id=f"cerulean:{slug}",
            source=self.source,
            title=title,
            company=(row.get("brand") or {}).get("name", ""),
            location=", ".join(dict.fromkeys(place for place in places if place)),
            posted_at=posted_at,
            apply_url=str(httpx.URL(url).copy_merge_params({
                "utm_source": "simply-apply", "utm_medium": "feed", "utm_campaign": "jobs-feed",
            })),
            description=row.get("description") or row.get("summary") or "",
        )
