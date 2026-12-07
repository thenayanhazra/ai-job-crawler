"""Ashby public Posting API adapter with structured compensation extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository

_DEFAULT_BASE_URL = "https://api.ashbyhq.com"


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _extract_compensation(item: dict[str, Any]) -> tuple[int | None, int | None, str | None, str]:
    comp = item.get("compensation")
    if not isinstance(comp, dict):
        return None, None, None, ""
    raw_summary = str(comp.get("compensationTierSummary") or "")
    for component in comp.get("summaryComponents") or []:
        if not isinstance(component, dict):
            continue
        if str(component.get("compensationType") or "").lower() in {"salary", ""}:
            lo = component.get("minValue")
            hi = component.get("maxValue")
            curr = component.get("currencyCode")
            if isinstance(lo, (int, float)) or isinstance(hi, (int, float)):
                return (
                    int(lo) if isinstance(lo, (int, float)) else None,
                    int(hi) if isinstance(hi, (int, float)) else None,
                    str(curr).upper() if curr else "USD",
                    raw_summary,
                )
    return None, None, None, raw_summary


def _map_work_mode(item: dict[str, Any]) -> WorkMode:
    if item.get("isRemote") is True:
        return WorkMode.REMOTE
    wtype = str(item.get("workplaceType") or "").strip().lower()
    if "remote" in wtype:
        return WorkMode.REMOTE
    if "hybrid" in wtype:
        return WorkMode.HYBRID
    if "onsite" in wtype or "on-site" in wtype:
        return WorkMode.ONSITE
    return WorkMode.UNKNOWN


class AshbyAdapter:
    """Adapter for Ashby Posting API (``/posting-api/job-board/{slug}``)."""

    source_type: str = "ashby"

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
        url = source.url or f"{base}/posting-api/job-board/{slug}?includeCompensation=true"
        if "includeCompensation=" not in url:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}includeCompensation=true"

        resp = await http.get(url)
        payload = resp.json()
        raw_jobs = payload.get("jobs", []) if isinstance(payload, dict) else []
        company = str(source.params.get("company") or slug.replace("-", " ").title())

        jobs: list[RawJob] = []
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            sal_min, sal_max, sal_curr, sal_raw = _extract_compensation(item)
            ext_id = str(item.get("id") or "")
            job_url = str(item.get("jobUrl") or item.get("applyUrl") or url)
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=ext_id or None,
                    url=job_url,
                    title=title,
                    company=str(item.get("organizationName") or company),
                    location=str(item.get("location") or ""),
                    department=str(item.get("department") or item.get("team") or ""),
                    description_html=str(item.get("descriptionHtml") or ""),
                    description_text=str(item.get("descriptionPlain") or ""),
                    salary_raw=sal_raw,
                    salary_min=sal_min,
                    salary_max=sal_max,
                    salary_currency=sal_curr,
                    work_mode=_map_work_mode(item),
                    posted_at=_parse_dt(item.get("publishedAt")),
                )
            )
        return jobs
