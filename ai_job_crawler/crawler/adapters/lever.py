"""Lever public Postings API adapter with pagination and salary extraction."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository

_DEFAULT_BASE_URL = "https://api.lever.co"


def _parse_epoch_ms(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) and value > 0:
        seconds = value / 1000.0 if value > 1e11 else float(value)
        return datetime.fromtimestamp(seconds, tz=UTC)
    return None


def _map_workplace(raw: Any) -> WorkMode:
    text = str(raw or "").strip().lower()
    if "remote" in text:
        return WorkMode.REMOTE
    if "hybrid" in text:
        return WorkMode.HYBRID
    if "on-site" in text or "onsite" in text:
        return WorkMode.ONSITE
    return WorkMode.UNKNOWN


class LeverAdapter:
    """Adapter for Lever Postings API (``/v0/postings/{slug}``)."""

    source_type: str = "lever"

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
        endpoint = source.url or f"{base}/v0/postings/{slug}"
        page_size = int(source.params.get("limit", 100))
        company = str(source.params.get("company") or slug.replace("-", " ").title())

        jobs: list[RawJob] = []
        seen_ids: set[str] = set()

        for page in range(source.max_pages):
            skip = page * page_size
            sep = "&" if "?" in endpoint else "?"
            url = f"{endpoint}{sep}mode=json&limit={page_size}&skip={skip}"
            resp = await http.get(url)
            batch = resp.json()
            if not isinstance(batch, list) or not batch:
                break

            added_in_page = 0
            for item in batch:
                if not isinstance(item, dict):
                    continue
                ext_id = str(item.get("id") or "")
                if ext_id and ext_id in seen_ids:
                    continue
                if ext_id:
                    seen_ids.add(ext_id)

                title = str(item.get("text") or item.get("title") or "").strip()
                if not title:
                    continue

                cats = item.get("categories") if isinstance(item.get("categories"), dict) else {}
                location = str(cats.get("location") or "")
                department = str(cats.get("department") or cats.get("team") or "")

                desc_parts: list[str] = []
                if item.get("descriptionPlain"):
                    desc_parts.append(str(item["descriptionPlain"]))
                elif item.get("description"):
                    desc_parts.append(str(item["description"]))
                for lst in item.get("lists") or []:
                    if isinstance(lst, dict):
                        heading = str(lst.get("text") or "").strip()
                        content = str(lst.get("content") or "").strip()
                        if heading:
                            desc_parts.append(f"<h3>{heading}</h3>")
                        if content:
                            desc_parts.append(content)
                if item.get("additionalPlain"):
                    desc_parts.append(str(item["additionalPlain"]))
                elif item.get("additional"):
                    desc_parts.append(str(item["additional"]))

                sal = item.get("salaryRange") if isinstance(item.get("salaryRange"), dict) else {}
                sal_min = int(sal["min"]) if isinstance(sal.get("min"), (int, float)) else None
                sal_max = int(sal["max"]) if isinstance(sal.get("max"), (int, float)) else None
                sal_curr = str(sal.get("currency")).upper() if sal.get("currency") else None

                job_url = str(item.get("hostedUrl") or item.get("applyUrl") or url)
                jobs.append(
                    RawJob(
                        source_name=source.name,
                        source_type=self.source_type,
                        external_id=ext_id or None,
                        url=job_url,
                        title=title,
                        company=str(item.get("company") or company),
                        location=location,
                        department=department,
                        description_html="\n".join(desc_parts),
                        salary_min=sal_min,
                        salary_max=sal_max,
                        salary_currency=sal_curr,
                        work_mode=_map_workplace(item.get("workplaceType")),
                        posted_at=_parse_epoch_ms(item.get("createdAt")),
                        tags=[t for t in [cats.get("commitment"), department] if t],
                    )
                )
                added_in_page += 1

            if len(batch) < page_size or added_in_page == 0:
                break

        return jobs
