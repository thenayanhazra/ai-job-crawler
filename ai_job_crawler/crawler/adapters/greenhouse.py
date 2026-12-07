"""Greenhouse public Job Board API adapter with two-phase fetching and ETag caching."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository

_DEFAULT_BASE_URL = "https://boards-api.greenhouse.io"


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _extract_location(item: dict[str, Any]) -> str:
    loc = item.get("location")
    if isinstance(loc, dict):
        return str(loc.get("name") or "")
    return str(loc or "")


def _extract_department(item: dict[str, Any]) -> str:
    depts = item.get("departments")
    if isinstance(depts, list) and depts:
        first = depts[0]
        if isinstance(first, dict):
            return str(first.get("name") or "")
        return str(first)
    return ""


class GreenhouseAdapter:
    """Adapter for Greenhouse Boards API (``/v1/boards/{slug}/jobs``)."""

    source_type: str = "greenhouse"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del browser
        slug = source.slug or source.name
        base = (source.api_base_url or _DEFAULT_BASE_URL).rstrip("/")
        list_url = source.url or f"{base}/v1/boards/{slug}/jobs"
        if source.fetch_full_list and "content=" not in list_url:
            sep = "&" if "?" in list_url else "?"
            list_url = f"{list_url}{sep}content=true"

        etag, last_mod = repo.get_http_cache(list_url) if repo is not None else (None, None)
        resp = await http.get(list_url, etag=etag, last_modified=last_mod)
        if resp.not_modified:
            return []
        if repo is not None and (resp.etag or resp.last_modified):
            repo.set_http_cache(list_url, etag=resp.etag, last_modified=resp.last_modified)

        payload = resp.json()
        raw_items = payload.get("jobs", []) if isinstance(payload, dict) else []
        company = str(source.params.get("company") or slug.replace("-", " ").title())
        force_refresh = bool(source.params.get("force_refresh", False))

        jobs: list[RawJob] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or "")
            content_html = str(item.get("content") or "")

            # Two-phase mode: fetch detail endpoint only when content absent and job is unseen.
            if not source.fetch_full_list and not content_html and ext_id:
                already_known = (
                    repo is not None
                    and not force_refresh
                    and repo.has_external_id(source.name, ext_id)
                )
                if not already_known:
                    detail_url = f"{base}/v1/boards/{slug}/jobs/{ext_id}"
                    try:
                        detail_resp = await http.get(detail_url)
                        detail_data = detail_resp.json()
                        if isinstance(detail_data, dict):
                            item = {**item, **detail_data}
                            content_html = str(detail_data.get("content") or "")
                    except Exception:
                        pass

            job_url = str(item.get("absolute_url") or f"{base}/v1/boards/{slug}/jobs/{ext_id}")
            title = str(item.get("title") or "").strip()
            if not title:
                continue

            location = _extract_location(item)
            work_mode = WorkMode.REMOTE if "remote" in location.lower() else WorkMode.UNKNOWN
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=ext_id or None,
                    url=job_url,
                    title=title,
                    company=str(item.get("company_name") or company),
                    location=location,
                    department=_extract_department(item),
                    description_html=content_html,
                    work_mode=work_mode,
                    posted_at=_parse_dt(item.get("updated_at") or item.get("first_published")),
                    raw_metadata={"greenhouse_id": ext_id},
                )
            )
        return jobs
