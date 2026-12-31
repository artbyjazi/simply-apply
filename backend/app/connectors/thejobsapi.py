"""Optional daily sample of 500 US postings. Search terms stay on this machine."""

from urllib.parse import urlsplit

import httpx

from app.connectors.base import DEFAULT_TIMEOUT, JobConnector
from app.schemas import JobRecord, SearchQuery

API_URL = "https://api.thejobsapi.com/v1/demo/jobs"


class TheJobsAPIConnector(JobConnector):
    source = "thejobsapi"
    label = "The Jobs API (daily sample of 500 US postings)"
    enabled_by_default = False

    async def fetch(self, client: httpx.AsyncClient, q: SearchQuery) -> list[JobRecord]:
        jobs: dict[str, JobRecord] = {}
        params = {"limit": "100"}
        cursors: set[str] = set()
        for _ in range(5):
            response = await client.get(API_URL, params=params, timeout=DEFAULT_TIMEOUT)
            response.raise_for_status()
            page = response.json()
            if not isinstance(page, dict) or not isinstance(page.get("jobs"), list):
                raise ValueError("Invalid Jobs API feed")

            for row in page["jobs"]:
                job = self._normalize(row)
                if not job or (q.remote_only and not job.remote):
                    continue
                if self.matches(q, job.title, job.description, job.location):
                    jobs[job.id] = job

            cursor = page.get("next_cursor")
            if not cursor or len(jobs) >= q.limit:
                return list(jobs.values())
            if not isinstance(cursor, str) or cursor in cursors:
                raise ValueError("Invalid Jobs API cursor")
            cursors.add(cursor)
            params["cursor"] = cursor
        raise ValueError("Jobs API sample exceeded five pages")

    def _normalize(self, row: dict) -> JobRecord | None:
        title = (row.get("title") or "").strip()
        company = (row.get("organization") or "").strip()
        if not row.get("id") or not title or not company:
            return None
        for url in (row.get("apply_url"), row.get("url")):
            if not isinstance(url, str):
                continue
            try:
                link = urlsplit(url)
            except ValueError:
                continue
            if link.scheme in {"http", "https"} and link.hostname:
                break
        else:
            return None

        locations = [loc["label"] for loc in row.get("locations") or [] if loc.get("label")]
        salary = row.get("salary") or {}
        # JobRecord has no pay period. Avoid presenting hourly rates as annual salaries.
        if salary.get("period") != "YEAR" or salary.get("source") != "employer":
            salary = {}

        return JobRecord(
            id=f"{self.source}:{row['id']}",
            source=self.source,
            title=title,
            company=company,
            location="; ".join(locations) or "US",
            remote=row.get("remote") is True,
            posted_at=row.get("posted_at"),
            apply_url=url,
            description=row.get("description_text") or "",
            salary_min=salary.get("min"),
            salary_max=salary.get("max"),
            currency=salary.get("currency"),
        )
