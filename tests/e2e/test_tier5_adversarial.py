"""Tier 5 white-box adversarial hardening & architecture integrity tests."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from ai_job_crawler.crawler.http import SSRFBlockedError, validate_url_ssrf
from ai_job_crawler.crawler.normalizer import normalize_job
from ai_job_crawler.models import CandidateProfile, JobWithFitment, RawJob
from ai_job_crawler.reporting import render_html
from ai_job_crawler.scoring import FitmentScorer

_PKG_ROOT = Path(__file__).resolve().parents[2] / "ai_job_crawler"


def _internal_imports(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("ai_job_crawler"):
                    found.add(alias.name)
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.startswith("ai_job_crawler")
        ):
            found.add(node.module)
    return found


def test_tier5_acyclic_layer_dependency_boundaries() -> None:
    """Verify strict acyclic layering across all production modules via AST."""
    assert _internal_imports(_PKG_ROOT / "models.py") == set()

    config_imports = _internal_imports(_PKG_ROOT / "config.py")
    assert config_imports <= {"ai_job_crawler.models"}

    for f in (_PKG_ROOT / "storage").glob("*.py"):
        for mod in _internal_imports(f):
            assert mod.startswith(("ai_job_crawler.models", "ai_job_crawler.storage")), (
                f"Forbidden import {mod} in {f}"
            )

    for f in (_PKG_ROOT / "crawler").rglob("*.py"):
        for mod in _internal_imports(f):
            assert mod.startswith(
                (
                    "ai_job_crawler.models",
                    "ai_job_crawler.config",
                    "ai_job_crawler.storage",
                    "ai_job_crawler.crawler",
                )
            ), f"Forbidden import {mod} in {f}"

    for f in (_PKG_ROOT / "notifications").glob("*.py"):
        for mod in _internal_imports(f):
            assert mod.startswith(
                ("ai_job_crawler.models", "ai_job_crawler.config", "ai_job_crawler.notifications")
            ), f"Forbidden import {mod} in {f}"

    for f in (_PKG_ROOT / "reporting").glob("*.py"):
        for mod in _internal_imports(f):
            assert mod.startswith(("ai_job_crawler.models", "ai_job_crawler.reporting")), (
                f"Forbidden import {mod} in {f}"
            )


def test_tier5_zero_plaintext_secrets_or_stubs_in_production_code() -> None:
    """Verify zero placeholder stubs or hardcoded secret tokens exist in ai_job_crawler/."""
    secret_re = re.compile(r"(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})")
    for py_file in _PKG_ROOT.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        assert not secret_re.search(text), f"Potential secret found in {py_file}"
        assert "NotImplementedError" not in text, f"Stub NotImplementedError in {py_file}"


def test_tier5_html_export_escapes_xss_payloads_and_has_zero_cdns() -> None:
    """Verify HTML report auto-escapes untrusted XSS payloads and embeds zero external CDNs."""
    xss = '<script>alert("xss")</script><img src=x onerror=alert(1)>'
    job = normalize_job(
        RawJob(
            source_name="evil",
            source_type="generic",
            url="https://example.com/jobs/xss",
            title=f"AI Security Architect {xss}",
            company=f"EvilCorp {xss}",
            location=f"Remote {xss}",
            description_text="Python AI security architecture.",
        )
    )
    job.id = 1
    profile = CandidateProfile(name="Tester", profile_hash="xss-hash")
    fit = FitmentScorer().score_job(job, profile)
    html_out = render_html([JobWithFitment(job=job, fitment=fit, notes=xss, sources=["evil"])])

    assert '<script>alert("xss")</script>' not in html_out
    assert "<img src=x onerror=alert(1)>" not in html_out
    assert "cdn.jsdelivr" not in html_out
    assert "unpkg.com" not in html_out


def test_tier5_ssrf_ipv6_and_metadata_endpoints_blocked() -> None:
    """Verify IPv6 loopback, link-local cloud metadata, and non-HTTP schemes are blocked."""
    for target in (
        "http://[::1]:8080/admin",
        "http://[fe80::1]/metadata",
        "http://169.254.169.254/latest/meta-data/iam/security-credentials/",
        "http://0.0.0.0/internal",
        "gopher://127.0.0.1:6379/_INFO",
    ):
        with pytest.raises(SSRFBlockedError):
            validate_url_ssrf(target, allow_local_hosts=False)


def test_tier5_scoring_empty_and_extreme_boundaries() -> None:
    """Verify scorer handles empty fields and extreme profiles cleanly within [0, 100]."""
    scorer = FitmentScorer()
    empty_profile = CandidateProfile(profile_hash="empty")
    minimal_job = normalize_job(
        RawJob(
            source_name="s",
            source_type="generic",
            url="https://example.com/min",
            title="Role",
            company="Co",
            description_text="",
        )
    )
    minimal_job.id = 1
    result = scorer.score_job(minimal_job, empty_profile)
    assert 0.0 <= result.deterministic_score <= 100.0
    assert 0.0 <= result.final_score <= 100.0
    assert scorer.score_jobs([], empty_profile) == []
