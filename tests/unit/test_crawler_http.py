"""Unit tests for PoliteHttpClient security guards, anti-bot detection, and ATS URL detection."""

from __future__ import annotations

import pytest

from ai_job_crawler.crawler.adapters import ADAPTER_REGISTRY, detect_ats_from_url
from ai_job_crawler.crawler.http import (
    SSRFBlockedError,
    detect_block_reason,
    validate_url_ssrf,
)


def test_ssrf_guard_blocks_unsafe_schemes_and_private_ips() -> None:
    for bad_url in (
        "file:///etc/passwd",
        "ftp://example.com/jobs.json",
        "http://127.0.0.1:8080/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://192.168.1.5/jobs",
    ):
        with pytest.raises(SSRFBlockedError):
            validate_url_ssrf(bad_url, allow_local_hosts=False)

    # Local hosts permitted strictly when explicitly enabled for local test servers
    validate_url_ssrf("http://127.0.0.1:8765/jobs", allow_local_hosts=True)


def test_detect_block_reason_identifies_challenges_and_login_walls() -> None:
    assert detect_block_reason(403, "https://example.com/jobs", {}, "Forbidden") == "http_403"
    assert detect_block_reason(429, "https://example.com/jobs", {}, "Slow down") == "http_429"
    assert (
        detect_block_reason(
            200,
            "https://example.com/jobs",
            {"cf-mitigated": "challenge", "content-type": "text/html"},
            "<html><title>Just a moment...</title></html>",
        )
        == "cloudflare_challenge"
    )
    assert (
        detect_block_reason(
            200,
            "https://example.com/jobs",
            {"content-type": "text/html"},
            '<div class="g-recaptcha" data-sitekey="abc"></div>',
        )
        == "captcha_detected"
    )
    assert (
        detect_block_reason(
            200,
            "https://example.com/authwall?trk=guest",
            {"content-type": "text/html"},
            "<html><body>Sign in</body></html>",
        )
        == "login_wall"
    )
    assert (
        detect_block_reason(
            200,
            "https://example.com/api/jobs",
            {"content-type": "application/json"},
            '{"jobs": [{"title": "Captcha Defense Engineer"}]}',
        )
        is None
    )


def test_adapter_registry_and_ats_url_detection() -> None:
    assert len(ADAPTER_REGISTRY) == 12
    assert detect_ats_from_url("https://boards.greenhouse.io/anthropic") == (
        "greenhouse",
        "anthropic",
    )
    assert detect_ats_from_url("https://jobs.lever.co/palantir/abc") == ("lever", "palantir")
    assert detect_ats_from_url("https://jobs.ashbyhq.com/openai") == ("ashby", "openai")
    assert detect_ats_from_url("https://apply.workable.com/huggingface/") == (
        "workable",
        "huggingface",
    )
    assert detect_ats_from_url("https://careers.smartrecruiters.com/acme") == (
        "smartrecruiters",
        "acme",
    )
    assert detect_ats_from_url("https://example.com/careers") is None
