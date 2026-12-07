"""Workable public Widget JSON API adapter."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository

_DEFAULT_BASE_URL = "https://apply.workable.com"


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


class WorkableAdapter:
    """Adapter for Workable Widget API (``/api/v1/widget/accounts/{slug}?details=true``)."""

    source_type: str = "workable"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        slug = source.slug or source.name
        base = (source.api_base_url or _DEFAULT_BASE_URL).rstrip("/")
        url = source.url or f"{base}/api/v1/widget/accounts/{slug}?details=true"
        if "details=" not in url:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}details=true"

        resp = await http.get(url)
        payload = resp.json()
        if not isinstance(payload, dict):
            return []

        company = str(
            payload.get("name") or source.params.get("company") or slug.replace("-", " ").title()
        )
        jobs: list[RawJob] = []
        for item in payload.get("jobs", []):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            loc_parts = [
                str(item.get("city") or "").strip(),
                str(item.get("state") or "").strip(),
                str(item.get("country") or "").strip(),
            ]
            location = ", ".join(p for p in loc_parts if p) or str(item.get("location") or "")
            is_remote = bool(item.get("telecommuting"))
            work_mode = WorkMode.REMOTE if is_remote else WorkMode.UNKNOWN
            shortcode = str(item.get("shortcode") or item.get("id") or "")
            job_url = str(item.get("url") or f"{base}/{slug}/j/{shortcode}/")
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=shortcode or None,
                    url=job_url,
                    title=title,
                    company=company,
                    location=location,
                    department=str(item.get("department") or ""),
                    description_html=str(item.get("description") or ""),
                    work_mode=work_mode,
                    posted_at=_parse_dt(item.get("published_on")),
                )
            )
        return jobs
