"""XXE-safe RSS 2.0 and Atom job feed adapter backed by ``defusedxml``."""

from __future__ import annotations

import email.utils
from datetime import UTC, datetime
from xml.etree.ElementTree import Element

import defusedxml.ElementTree as DefusedET

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _child_text(elem: Element, *names: str) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local_tag(child.tag) in wanted and child.text:
            return child.text.strip()
    return ""


def _parse_feed_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _split_company_title(raw_title: str, default_company: str) -> tuple[str, str]:
    if ": " in raw_title:
        comp, role = raw_title.split(": ", 1)
        if 1 < len(comp.strip()) <= 80 and role.strip():
            return comp.strip(), role.strip()
    return default_company, raw_title.strip()


class RSSAdapter:
    """XXE-safe adapter for RSS 2.0 and Atom job feeds (e.g. WeWorkRemotely)."""

    source_type: str = "rss"

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        del repo, browser
        if not source.url:
            raise ValueError(f"RSS source '{source.name}' requires 'url'.")

        resp = await http.get(source.url)
        # defusedxml raises EntitiesForbidden / DTDForbidden on XXE / billion laughs payloads.
        root = DefusedET.fromstring(resp.body)

        default_company = str(source.params.get("company") or source.name.replace("_", " ").title())
        jobs: list[RawJob] = []

        root_name = _local_tag(root.tag)
        if root_name == "feed":
            entries = [c for c in root if _local_tag(c.tag) == "entry"]
        else:
            entries = [e for e in root.iter() if _local_tag(e.tag) == "item"]

        for entry in entries:
            raw_title = _child_text(entry, "title")
            if not raw_title:
                continue

            link = _child_text(entry, "link")
            if not link:
                for child in entry:
                    if _local_tag(child.tag) == "link" and child.attrib.get("href"):
                        link = child.attrib["href"].strip()
                        break

            guid = _child_text(entry, "guid", "id") or link
            desc = _child_text(entry, "encoded", "content", "description", "summary")
            author = _child_text(entry, "creator", "author")
            if not author:
                for child in entry:
                    if _local_tag(child.tag) == "author":
                        author = _child_text(child, "name")
                        if author:
                            break

            company, title = _split_company_title(raw_title, author or default_company)
            region = _child_text(entry, "region", "location")
            tags = [
                c.text.strip()
                for c in entry
                if _local_tag(c.tag) == "category" and c.text and c.text.strip()
            ]
            pub_raw = _child_text(entry, "pubdate", "published", "updated")
            work_mode = (
                WorkMode.REMOTE
                if ("remote" in source.url.lower() or "remote" in raw_title.lower())
                else WorkMode.UNKNOWN
            )

            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=self.source_type,
                    external_id=guid or None,
                    url=link or source.url,
                    title=title,
                    company=company,
                    location=region,
                    description_html=desc,
                    work_mode=work_mode,
                    posted_at=_parse_feed_dt(pub_raw),
                    tags=tags,
                )
            )
        return jobs
