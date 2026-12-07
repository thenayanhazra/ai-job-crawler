"""Crawler package exports (normalisation, HTTP/browser clients, adapters, and engine)."""

from __future__ import annotations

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
    "JobNormaliser",
    "canonicalize_url",
    "compute_content_hash",
    "extract_years_required",
    "html_to_text",
    "infer_employer_type",
    "infer_seniority",
    "infer_track",
    "infer_work_mode",
    "normalize_job",
    "parse_salary",
]
