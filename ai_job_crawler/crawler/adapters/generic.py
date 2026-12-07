"""Generic career page & JS-rendered board adapter.

Pipeline:
1. ATS URL auto-upgrade (Greenhouse/Lever/Ashby/Workable/SmartRecruiters).
2. HTTP fetch or optional Playwright headless rendering (with anti-bot circuit breaker).
3. ``schema.org/JobPosting`` JSON-LD extraction.
4. OpenGraph / semantic HTML extraction fallback.
5. Optional bounded same-origin shallow link discovery (``max_depth=1``).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob, WorkMode
from ai_job_crawler.storage.repository import JobRepository

_ATS_URL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "greenhouse",
        re.compile(r"https?://(?:boards|job-boards)\.greenhouse\.io/([A-Za-z0-9_-]+)", re.I),
    ),
    ("lever", re.compile(r"https?://jobs\.lever\.co/([A-Za-z0-9_-]+)", re.I)),
    ("ashby", re.compile(r"https?://jobs\.ashbyhq\.com/([A-Za-z0-9_-]+)", re.I)),
    ("workable", re.compile(r"https?://apply\.workable\.com/([A-Za-z0-9_-]+)", re.I)),
    (
        "smartrecruiters",
        re.compile(r"https?://careers\.smartrecruiters\.com/([A-Za-z0-9_-]+)", re.I),
    ),
)

_JOB_LINK_HINT_RE = re.compile(
    r"(?:/(?:jobs?|careers?|positions?|roles?|openings?|vacancies)/[^/?#]+"
    r"|/[^/?#]*(?:job|role|position|opening|vacancy|career)[^/?#]*\.(?:html?|php|aspx?)?)$",
    re.IGNORECASE,
)

_LISTING_TITLE_RE = re.compile(
    r"\b(?:open\s+positions|open\s+roles|current\s+openings|job\s+openings|"
    r"careers\s+at|join\s+(?:us|our\s+team)|we(?:'re|\s+are)\s+hiring)\b",
    re.IGNORECASE,
)


def detect_ats_from_url(url: str) -> tuple[str, str] | None:
    """Return ``(source_type, slug)`` if ``url`` matches a known public ATS board."""
    for source_type, pattern in _ATS_URL_PATTERNS:
        match = pattern.search(url)
        if match:
            slug = match.group(1)
            if slug.lower() not in {"embed", "api", "v1", "v0", "jobs"}:
                return source_type, slug
    return None


def _parse_iso_dt(value: Any) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _collect_job_postings(obj: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(obj, list):
        for item in obj:
            found.extend(_collect_job_postings(item))
    elif isinstance(obj, dict):
        raw_type = obj.get("@type")
        types = raw_type if isinstance(raw_type, list) else [raw_type]
        if any(isinstance(t, str) and t.lower() == "jobposting" for t in types):
            found.append(obj)
        if "@graph" in obj:
            found.extend(_collect_job_postings(obj["@graph"]))
    return found


def _extract_location_from_ld(item: dict[str, Any]) -> tuple[str, WorkMode]:
    loc_type = str(item.get("jobLocationType") or "").upper()
    work_mode = WorkMode.REMOTE if "TELECOMMUT" in loc_type else WorkMode.UNKNOWN

    raw_loc = item.get("jobLocation")
    locs = raw_loc if isinstance(raw_loc, list) else ([raw_loc] if raw_loc else [])
    parts: list[str] = []
    for loc in locs:
        if isinstance(loc, str) and loc.strip():
            parts.append(loc.strip())
        elif isinstance(loc, dict):
            addr = loc.get("address")
            if isinstance(addr, str) and addr.strip():
                parts.append(addr.strip())
            elif isinstance(addr, dict):
                tokens = [
                    str(addr.get(k) or "").strip()
                    for k in ("addressLocality", "addressRegion", "addressCountry")
                ]
                joined = ", ".join(t for t in tokens if t)
                if joined:
                    parts.append(joined)
            elif loc.get("name"):
                parts.append(str(loc["name"]).strip())

    location_str = "; ".join(dict.fromkeys(parts))
    if not location_str and work_mode == WorkMode.REMOTE:
        req = item.get("applicantLocationRequirements")
        if isinstance(req, dict) and req.get("name"):
            location_str = f"Remote ({req['name']})"
        else:
            location_str = "Remote"
    return location_str, work_mode


def _extract_salary_from_ld(item: dict[str, Any]) -> tuple[int | None, int | None, str | None]:
    base_sal = item.get("baseSalary")
    if not isinstance(base_sal, dict):
        return None, None, None
    currency = str(base_sal.get("currency")).upper() if base_sal.get("currency") else None
    val = base_sal.get("value")
    if isinstance(val, dict):
        lo = val.get("minValue") or val.get("value")
        hi = val.get("maxValue")
        unit = str(val.get("unitText") or "YEAR").upper()
        mult = {"HOUR": 2080, "DAY": 240, "WEEK": 52, "MONTH": 12}.get(unit, 1)
        smin = int(float(lo) * mult) if isinstance(lo, (int, float)) else None
        smax = int(float(hi) * mult) if isinstance(hi, (int, float)) else None
        return smin, smax, currency
    if isinstance(val, (int, float)):
        return int(val), None, currency
    return None, None, currency


def extract_jobs_from_html(
    html_text: str,
    page_url: str,
    source: SourceConfig,
) -> list[RawJob]:
    """Extract ``RawJob`` records from JSON-LD ``JobPosting`` or semantic HTML fallback."""
    soup = BeautifulSoup(html_text, "html.parser")
    host_company = (urlsplit(page_url).hostname or source.name).split(".")[0].title()
    default_company = str(source.params.get("company") or host_company)

    jobs: list[RawJob] = []
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw_json = script.string or script.get_text()
        if not raw_json or not raw_json.strip():
            continue
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError:
            continue
        for posting in _collect_job_postings(parsed):
            title = str(posting.get("title") or "").strip()
            if not title:
                continue
            org = posting.get("hiringOrganization")
            company = (
                str(org.get("name") or default_company).strip()
                if isinstance(org, dict)
                else (str(org).strip() if isinstance(org, str) and org.strip() else default_company)
            )
            loc_str, work_mode = _extract_location_from_ld(posting)
            sal_min, sal_max, sal_curr = _extract_salary_from_ld(posting)
            ident = posting.get("identifier")
            ext_id = (
                str(ident.get("value") or "")
                if isinstance(ident, dict)
                else (str(ident) if ident else "")
            )
            job_url = urljoin(page_url, str(posting.get("url") or page_url))
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=source.type,
                    external_id=ext_id or None,
                    url=job_url,
                    title=title,
                    company=company,
                    location=loc_str,
                    description_html=str(posting.get("description") or ""),
                    salary_min=sal_min,
                    salary_max=sal_max,
                    salary_currency=sal_curr,
                    work_mode=work_mode,
                    posted_at=_parse_iso_dt(posting.get("datePosted")),
                )
            )

    if jobs:
        return jobs

    # Semantic HTML / OpenGraph fallback for single job detail pages
    h1 = soup.find("h1")
    og_title = soup.find("meta", attrs={"property": "og:title"})
    title_text = (
        h1.get_text(" ", strip=True)
        if h1
        else (str(og_title.get("content", "")).strip() if og_title else "")
    )
    main_el = soup.find("main") or soup.find("article") or soup.body
    body_html = str(main_el) if main_el else ""
    body_plain = main_el.get_text(" ", strip=True) if main_el else ""

    if title_text and len(body_plain) >= 10:
        job_links = _discover_same_origin_job_links(soup, page_url)
        is_listing_page = bool(_LISTING_TITLE_RE.search(title_text)) or len(job_links) >= 2
        if not is_listing_page and not job_links:
            og_site = soup.find("meta", attrs={"property": "og:site_name"})
            company = (
                str(og_site.get("content", "")).strip() if og_site else ""
            ) or default_company
            jobs.append(
                RawJob(
                    source_name=source.name,
                    source_type=source.type,
                    url=page_url,
                    title=title_text,
                    company=company,
                    description_html=body_html,
                )
            )
    return jobs


def _discover_same_origin_job_links(soup: BeautifulSoup, base_url: str) -> list[str]:
    base_parts = urlsplit(base_url)
    base_origin = (base_parts.scheme.lower(), base_parts.netloc.lower())
    seen: set[str] = {base_url}
    discovered: list[str] = []
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "javascript:")):
            continue
        abs_url = urljoin(base_url, href)
        parts = urlsplit(abs_url)
        if (parts.scheme.lower(), parts.netloc.lower()) != base_origin:
            continue
        if abs_url in seen:
            continue
        if _JOB_LINK_HINT_RE.search(parts.path):
            seen.add(abs_url)
            discovered.append(abs_url)
    return discovered


class GenericCareerAdapter:
    """Generic career-page crawler supporting ATS upgrade, JSON-LD, HTML, and Playwright."""

    source_type: str = "generic"

    async def _fetch_html(
        self,
        url: str,
        source: SourceConfig,
        http: PoliteHttpClient,
        browser: PlaywrightBrowserClient | None,
    ) -> tuple[str, str]:
        use_browser = bool(source.render_js or http.policy.browser_enabled)
        if use_browser and browser is not None:
            rendered = await browser.render_page(url)
            return rendered.html, rendered.final_url
        resp = await http.get(url)
        return resp.text, resp.final_url

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]:
        if not source.url:
            raise ValueError(f"Generic source '{source.name}' requires 'url'.")

        # 1. Auto-upgrade known public ATS URLs directly to Tier 1 JSON adapters.
        ats_match = detect_ats_from_url(source.url)
        if ats_match is not None and not source.params.get("disable_ats_upgrade"):
            from ai_job_crawler.crawler.adapters import get_adapter

            ats_type, ats_slug = ats_match
            upgraded = source.model_copy(
                update={
                    "type": ats_type,
                    "slug": ats_slug,
                    "url": None,
                }
            )
            return await get_adapter(ats_type).fetch(upgraded, http, repo=repo, browser=browser)

        # 2. Fetch primary page (HTTP or Playwright).
        html_text, final_url = await self._fetch_html(source.url, source, http, browser)
        jobs = extract_jobs_from_html(html_text, final_url, source)
        if jobs:
            return jobs

        soup = BeautifulSoup(html_text, "html.parser")

        # 3. Check for embedded ATS link/iframe upgrade when no direct jobs were found.
        if not source.params.get("disable_ats_upgrade"):
            for tag in soup.find_all(["a", "iframe"]):
                target = str(tag.get("href") or tag.get("src") or "").strip()
                embedded = detect_ats_from_url(target)
                if embedded is not None:
                    from ai_job_crawler.crawler.adapters import get_adapter

                    ats_type, ats_slug = embedded
                    upgraded = source.model_copy(
                        update={
                            "type": ats_type,
                            "slug": ats_slug,
                            "url": None,
                        }
                    )
                    return await get_adapter(ats_type).fetch(
                        upgraded, http, repo=repo, browser=browser
                    )

        # 4. Bounded shallow same-origin link discovery (max_depth >= 1).
        max_depth = int(source.params.get("max_depth", 1))
        max_links = int(source.params.get("max_links", 20))
        if max_depth >= 1:
            links = _discover_same_origin_job_links(soup, final_url)[:max_links]
            for link_url in links:
                try:
                    sub_html, sub_final = await self._fetch_html(link_url, source, http, browser)
                    jobs.extend(extract_jobs_from_html(sub_html, sub_final, source))
                except Exception:
                    continue

        return jobs
