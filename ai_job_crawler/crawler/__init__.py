"""Crawler package exports (normalisation, HTTP/browser clients, adapters, and engine)."""

from __future__ import annotations

from ai_job_crawler.crawler.adapters import ADAPTER_REGISTRY, detect_ats_from_url, get_adapter
from ai_job_crawler.crawler.browser import BrowserRenderResult, PlaywrightBrowserClient
from ai_job_crawler.crawler.engine import CrawlEngine
from ai_job_crawler.crawler.http import (
    CrawlerError,
    HttpResponse,
    PoliteHttpClient,
    ResponseTooLargeError,
    RobotsDisallowedError,
    SourceBlockedError,
    SSRFBlockedError,
    detect_block_reason,
    validate_url_ssrf,
)
from ai_job_crawler.crawler.normalizer import (
    JobNormaliser,
    canonicalize_url,
    compute_content_hash,
    extract_years_required,
    html_to_text,
    infer_employer_type,
    infer_seniority,
    infer_track,
    infer_work_mode,
    normalize_job,
    parse_salary,
)

__all__ = [
    "ADAPTER_REGISTRY",
    "BrowserRenderResult",
    "CrawlEngine",
    "CrawlerError",
    "HttpResponse",
    "JobNormaliser",
    "PlaywrightBrowserClient",
    "PoliteHttpClient",
    "ResponseTooLargeError",
    "RobotsDisallowedError",
    "SSRFBlockedError",
    "SourceBlockedError",
    "canonicalize_url",
    "compute_content_hash",
    "detect_ats_from_url",
    "detect_block_reason",
    "extract_years_required",
    "get_adapter",
    "html_to_text",
    "infer_employer_type",
    "infer_seniority",
    "infer_track",
    "infer_work_mode",
    "normalize_job",
    "parse_salary",
    "validate_url_ssrf",
]
