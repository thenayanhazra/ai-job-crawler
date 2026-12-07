"""Public job aggregator adapters: Himalayas, Jobicy, HN Algolia, RemoteOK, and Arbeitnow."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.crawler.normalizer import html_to_text
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository


def _parse_any_dt(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        seconds = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(seconds, tz=UTC)
    if isinstance(value, str) and value.strip():
        cleaned = value.strip()
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
    return None


def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else None
    if isinstance(value, str):
        digits = re.sub(r"[^0-9.]", "", value)
        if digits:
            try:
                num = int(float(digits))
                return num if num > 0 else None
            except ValueError:
                return None
    return None


class HimalayasAdapter:
    """Adapter for Himalayas public remote jobs JSON API with cursor/offset pagination."""

    source_type: str = "himalayas"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        base = (source.api_base_url or "https://himalayas.app").rstrip("/")
        endpoint = source.url or f"{base}/jobs/api"
        limit = int(source.params.get("limit", 20))

        jobs: list[RawJob] = []
        cursor: str | None = None
        offset = 0

        for _ in range(source.max_pages):
            params: dict[str, Any] = {"limit": limit}
            if cursor:
                params["cursor"] = cursor
            elif offset > 0:
                params["offset"] = offset
            sep = "&" if "?" in endpoint else "?"
            url = f"{endpoint}{sep}{urlencode(params)}"
            resp = await http.get(url)
            payload = resp.json()
            if not isinstance(payload, dict):
                break
            items = payload.get("jobs", [])
            if not isinstance(items, list) or not items:
                break

            for item in items:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                locs = item.get("locationRestrictions") or []
                location = ", ".join(str(x) for x in locs) if isinstance(locs, list) else str(locs)
                if not location:
                    location = "Remote (Worldwide)"
                job_url = str(item.get("applicationLink") or item.get("guid") or url)
                ext_id = str(item.get("guid") or item.get("id") or job_url)
                tags = [str(c) for c in (item.get("categories") or []) if c]
                jobs.append(
                    RawJob(
                        source_name=source.name,
                        source_type=self.source_type,
                        external_id=ext_id,
                        url=job_url,
                        title=title,
                        company=str(item.get("companyName") or "Unknown Company"),
                        location=location,
                        description_html=str(item.get("description") or ""),
                        salary_min=_safe_int(item.get("minSalary")),
                        salary_max=_safe_int(item.get("maxSalary")),
                        salary_currency=str(item.get("currency")).upper()
                        if item.get("currency")
                        else None,
                        work_mode=WorkMode.REMOTE,
                        posted_at=_parse_any_dt(item.get("pubDate")),
                        tags=tags,
                    )
                )

            next_cursor = payload.get("nextCursor")
            if next_cursor:
                cursor = str(next_cursor)
            elif len(items) < limit:
                break
            else:
                offset += len(items)

        return jobs


class JobicyAdapter:
    """Adapter for Jobicy public remote jobs JSON API (``/api/jobs``)."""

    source_type: str = "jobicy"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        base = (source.api_base_url or "https://jobicy.com").rstrip("/")
        endpoint = source.url or f"{base}/api/jobs"
        query_params = {
            k: v for k, v in source.params.items() if k in {"count", "geo", "industry", "tag"}
        }
        url = (
            f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(query_params)}"
            if query_params
            else endpoint
        )

        resp = await http.get(url)
        payload = resp.json()
        items = payload.get("jobs", []) if isinstance(payload, dict) else []
        jobs: list[RawJob] = []

        for item in items:
            if not isinstance(item, dict):
                continue
            title = html.unescape(str(item.get("jobTitle") or item.get("title") or "")).strip()
            if not title:
                continue
            industries = item.get("jobIndustry") or []
            tags = (
                [html.unescape(str(i)) for i in industries] if isinstance(industries, list) else []
            )
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=str(item.get("id") or "") or None,
                    url=str(item.get("url") or url),
                    title=title,
                    company=html.unescape(
                        str(item.get("companyName") or "Unknown Company")
                    ).strip(),
                    location=str(item.get("jobGeo") or "Remote"),
                    description_html=str(
                        item.get("jobDescription") or item.get("jobExcerpt") or ""
                    ),
                    salary_min=_safe_int(item.get("annualSalaryMin")),
                    salary_max=_safe_int(item.get("annualSalaryMax")),
                    salary_currency=str(item.get("salaryCurrency")).upper()
                    if item.get("salaryCurrency")
                    else None,
                    work_mode=WorkMode.REMOTE,
                    posted_at=_parse_any_dt(item.get("pubDate")),
                    tags=tags,
                )
            )
        return jobs


class HNAlgoliaAdapter:
    """Adapter for Hacker News 'Ask HN: Who is hiring?' threads via Algolia API."""

    source_type: str = "hn_algolia"

    @staticmethod
    def _parse_comment_header(plain_text: str) -> tuple[str, str, str]:
        first_line = next((ln.strip() for ln in plain_text.splitlines() if ln.strip()), "")
        parts = [p.strip() for p in first_line.split("|") if p.strip()]
        if len(parts) >= 2:
            company = parts[0][:120]
            title = parts[1][:160]
            location = " | ".join(parts[2:4])[:160] if len(parts) > 2 else ""
            return company, title, location
        if " - " in first_line:
            left, right = first_line.split(" - ", 1)
            return left.strip()[:120], right.strip()[:160], ""
        return (first_line[:80] or "HN Employer"), "Engineering / Security Role", ""

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        base = (source.api_base_url or "https://hn.algolia.com").rstrip("/")
        search_url = (
            source.url
            or f"{base}/api/v1/search_by_date?tags=story,author_whoishiring&query=who+is+hiring"
        )
        search_resp = await http.get(search_url)
        search_data = search_resp.json()
        hits = search_data.get("hits", []) if isinstance(search_data, dict) else []
        if not hits:
            return []

        story = hits[0] if isinstance(hits[0], dict) else {}
        story_id = str(story.get("objectID") or story.get("id") or "")
        if not story_id:
            return []

        item_url = f"{base}/api/v1/items/{story_id}"
        item_resp = await http.get(item_url)
        item_data = item_resp.json()
        children = item_data.get("children", []) if isinstance(item_data, dict) else []

        max_comments = int(source.params.get("max_comments", 100))
        jobs: list[RawJob] = []
        for child in children[:max_comments]:
            if not isinstance(child, dict):
                continue
            raw_html = str(child.get("text") or "").strip()
            if not raw_html:
                continue
            plain = html_to_text(raw_html)
            if len(plain) < 30:
                continue
            company, title, location = self._parse_comment_header(plain)
            comment_id = str(child.get("id") or "")
            job_url = (
                f"https://news.ycombinator.com/item?id={comment_id}" if comment_id else item_url
            )
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=comment_id or None,
                    url=job_url,
                    title=title,
                    company=company,
                    location=location,
                    description_html=raw_html,
                    description_text=plain,
                    posted_at=_parse_any_dt(child.get("created_at") or child.get("created_at_i")),
                )
            )
        return jobs


class RemoteOKAdapter:
    """Adapter for RemoteOK public JSON feed (skipping index-0 legal metadata entry)."""

    source_type: str = "remoteok"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        base = (source.api_base_url or "https://remoteok.com").rstrip("/")
        url = source.url or f"{base}/api"
        resp = await http.get(url)
        payload = resp.json()
        if not isinstance(payload, list):
            return []

        jobs: list[RawJob] = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            # Skip index-0 legal/disclaimer object.
            if "legal" in item or not (item.get("position") and item.get("company")):
                continue
            title = str(item.get("position") or "").strip()
            company = str(item.get("company") or "").strip()
            ext_id = str(item.get("id") or item.get("slug") or "")
            job_url = str(
                item.get("url") or item.get("apply_url") or f"https://remoteok.com/l/{ext_id}"
            )
            tags = [str(t) for t in (item.get("tags") or []) if t]
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=ext_id or None,
                    url=job_url,
                    title=title,
                    company=company,
                    location=str(item.get("location") or "Remote"),
                    description_html=str(item.get("description") or ""),
                    salary_min=_safe_int(item.get("salary_min")),
                    salary_max=_safe_int(item.get("salary_max")),
                    salary_currency="USD"
                    if (_safe_int(item.get("salary_min")) or _safe_int(item.get("salary_max")))
                    else None,
                    work_mode=WorkMode.REMOTE,
                    posted_at=_parse_any_dt(item.get("date") or item.get("epoch")),
                    tags=tags,
                )
            )
        return jobs


class ArbeitnowAdapter:
    """Adapter for Arbeitnow public job board JSON API with pagination."""

    source_type: str = "arbeitnow"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        base = (source.api_base_url or "https://www.arbeitnow.com").rstrip("/")
        endpoint = source.url or f"{base}/api/job-board-api"
        jobs: list[RawJob] = []

        for page in range(1, source.max_pages + 1):
            sep = "&" if "?" in endpoint else "?"
            url = f"{endpoint}{sep}page={page}"
            resp = await http.get(url)
            payload = resp.json()
            if not isinstance(payload, dict):
                break
            items = payload.get("data", [])
            if not isinstance(items, list) or not items:
                break

            for item in items:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                tags = [str(t) for t in (item.get("tags") or []) if t]
                is_remote = bool(item.get("remote"))
                jobs.append(
                    RawJob(
                        source_name=source.name,
                        source_type=self.source_type,
                        external_id=str(item.get("slug") or "") or None,
                        url=str(item.get("url") or url),
                        title=title,
                        company=str(item.get("company_name") or "Unknown Company"),
                        location=str(item.get("location") or ""),
                        description_html=str(item.get("description") or ""),
                        work_mode=WorkMode.REMOTE if is_remote else WorkMode.UNKNOWN,
                        posted_at=_parse_any_dt(item.get("created_at")),
                        tags=tags,
                    )
                )

            links = payload.get("links")
            if isinstance(links, dict) and not links.get("next"):
                break

        return jobs
