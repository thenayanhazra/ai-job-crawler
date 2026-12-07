"""SmartRecruiters public Posting API adapter with pagination and detail hydration."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository

_DEFAULT_BASE_URL = "https://api.smartrecruiters.com"


def _parse_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _extract_sections_html(detail: dict[str, Any]) -> str:
    job_ad = detail.get("jobAd")
    if not isinstance(job_ad, dict):
        return ""
    sections = job_ad.get("sections")
    if not isinstance(sections, dict):
        return ""
    parts: list[str] = []
    for key in (
        "companyDescription",
        "jobDescription",
        "qualifications",
        "additionalInformation",
    ):
        sec = sections.get(key)
        if isinstance(sec, dict):
            heading = str(sec.get("title") or "").strip()
            text = str(sec.get("text") or "").strip()
            if heading:
                parts.append(f"<h3>{heading}</h3>")
            if text:
                parts.append(text)
    return "\n".join(parts)


class SmartRecruitersAdapter:
    """Adapter for SmartRecruiters public API (``/v1/companies/{slug}/postings``)."""

    source_type: str = "smartrecruiters"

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
        list_endpoint = source.url or f"{base}/v1/companies/{slug}/postings"
        limit = int(source.params.get("limit", 100))
        company_fallback = str(source.params.get("company") or slug.replace("-", " ").title())

        jobs: list[RawJob] = []
        seen_ids: set[str] = set()

        for page in range(source.max_pages):
            offset = page * limit
            sep = "&" if "?" in list_endpoint else "?"
            url = f"{list_endpoint}{sep}limit={limit}&offset={offset}"
            resp = await http.get(url)
            payload = resp.json()
            items = payload.get("content", []) if isinstance(payload, dict) else []
            if not isinstance(items, list) or not items:
                break

            for item in items:
                if not isinstance(item, dict):
                    continue
                ext_id = str(item.get("id") or "")
                if ext_id and ext_id in seen_ids:
                    continue
                if ext_id:
                    seen_ids.add(ext_id)

                title = str(item.get("name") or item.get("title") or "").strip()
                if not title:
                    continue

                desc_html = _extract_sections_html(item)
                detail_data: dict[str, Any] = item
                if not desc_html and ext_id:
                    already_known = repo is not None and repo.has_external_id(source.name, ext_id)
                    if not already_known:
                        detail_url = f"{base}/v1/companies/{slug}/postings/{ext_id}"
                        try:
                            detail_resp = await http.get(detail_url)
                            parsed = detail_resp.json()
                            if isinstance(parsed, dict):
                                detail_data = {**item, **parsed}
                                desc_html = _extract_sections_html(detail_data)
                        except Exception:
                            pass

                loc = detail_data.get("location")
                loc_str = ""
                work_mode = WorkMode.UNKNOWN
                if isinstance(loc, dict):
                    parts = [str(loc.get(k) or "").strip() for k in ("city", "region", "country")]
                    loc_str = ", ".join(p for p in parts if p)
                    if loc.get("remote") is True:
                        work_mode = WorkMode.REMOTE
                    elif loc.get("hybrid") is True:
                        work_mode = WorkMode.HYBRID
                elif isinstance(loc, str):
                    loc_str = loc

                comp_obj = detail_data.get("company")
                comp_name = (
                    str(comp_obj.get("name") or company_fallback)
                    if isinstance(comp_obj, dict)
                    else company_fallback
                )
                dept_obj = detail_data.get("department")
                dept_name = str(dept_obj.get("label") or "") if isinstance(dept_obj, dict) else ""
                job_url = str(
                    detail_data.get("postingUrl")
                    or detail_data.get("ref")
                    or f"https://jobs.smartrecruiters.com/{slug}/{ext_id}"
                )

                jobs.append(
                    RawJob(
                        source_name=source.name,
                        source_type=self.source_type,
                        external_id=ext_id or None,
                        url=job_url,
                        title=title,
                        company=comp_name,
                        location=loc_str,
                        department=dept_name,
                        description_html=desc_html,
                        work_mode=work_mode,
                        posted_at=_parse_dt(detail_data.get("releasedDate")),
                    )
                )

            if len(items) < limit:
                break

        return jobs
