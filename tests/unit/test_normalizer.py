"""Unit tests for ai_job_crawler.crawler.normalizer."""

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
    parse_salary,
)
from ai_job_crawler.models import CareerTrack, EmployerType, RawJob, SeniorityLevel, WorkMode


def test_canonicalize_url_strips_tracking_and_normalises_host() -> None:
    u1 = "HTTPS://Boards.Greenhouse.io:443/Anthropic/jobs/12345/?utm_source=hn&gh_src=abc&b=2&a=1#apply"
    u2 = "https://boards.greenhouse.io/Anthropic/jobs/12345?a=1&b=2&ref=linkedin"
    assert canonicalize_url(u1) == "https://boards.greenhouse.io/Anthropic/jobs/12345?a=1&b=2"
    assert canonicalize_url(u1) == canonicalize_url(u2)
    # Non-default port preserved
    assert (
        canonicalize_url("http://127.0.0.1:8765/jobs/1/?utm_medium=x")
        == "http://127.0.0.1:8765/jobs/1"
    )


def test_html_to_text_removes_scripts_and_preserves_structure() -> None:
    raw = (
        "<div><h1>Principal AI Security Architect</h1><script>alert(1)</script>"
        "<p>Lead &amp; build.</p><ul><li>Python</li><li>Rust</li></ul></div>"
    )
    txt = html_to_text(raw)
    assert "alert(1)" not in txt
    assert "Principal AI Security Architect" in txt
    assert "Lead & build." in txt
    assert "- Python" in txt
    assert "- Rust" in txt


def test_parse_salary_variants() -> None:
    assert parse_salary("$180k - $220k USD") == (180_000, 220_000, "USD")
    assert parse_salary("£95,000 - £120,000 per year") == (95_000, 120_000, "GBP")
    assert parse_salary("€110k–€130k") == (110_000, 130_000, "EUR")
    assert parse_salary("$100/hr") == (208_000, None, "USD")
    assert parse_salary("INR 40 LPA") == (4_000_000, None, "INR")
    assert parse_salary("Founded in 2024 with 15 employees") == (None, None, None)
    assert parse_salary("", salary_min=240_000, salary_max=190_000, currency="usd") == (
        190_000,
        240_000,
        "USD",
    )


def test_infer_work_mode_seniority_track_employer_and_years() -> None:
    assert infer_work_mode(WorkMode.UNKNOWN, "Remote - UK", "Engineer", "") == WorkMode.REMOTE
    assert (
        infer_work_mode(WorkMode.UNKNOWN, "London (Hybrid, 2 days in office)", "Engineer", "")
        == WorkMode.HYBRID
    )
    assert (
        infer_work_mode(
            WorkMode.UNKNOWN, "London", "Engineer", "This role is not remote; onsite only."
        )
        == WorkMode.ONSITE
    )
    assert infer_seniority("Principal AI Security Architect") == SeniorityLevel.PRINCIPAL
    assert infer_seniority("Head of AI Security") == SeniorityLevel.EXECUTIVE
    assert infer_seniority("Junior SOC Analyst") == SeniorityLevel.JUNIOR
    assert (
        infer_track(
            "Hands-on Director of Security", "Player-coach leading architecture and direct reports."
        )
        == CareerTrack.HYBRID
    )
    assert (
        infer_track("Field CISO / Security Advisor", "Executive advisory role.")
        == CareerTrack.ADVISORY
    )
    assert infer_employer_type("Anthropic", "Frontier AI research lab") == EmployerType.AI_LAB
    assert infer_employer_type("Acme MSSP", "Managed SOC services") == EmployerType.MSSP
    assert extract_years_required("Requires 8-12 years of security architecture experience") == (
        8,
        12,
    )
    assert extract_years_required("At least 7+ years working in AppSec") == (7, None)


def test_normalizer_and_content_hash_stability() -> None:
    raw = RawJob(
        source_name="anthropic",
        source_type="greenhouse",
        external_id="401",
        url="https://boards.greenhouse.io/anthropic/jobs/401/?utm_source=test",
        title="  Principal AI Security Architect  ",
        company="Anthropic",
        location="Remote (US / UK)",
        description_html=(
            "<p>Requires 10+ years of experience in AI security. Comp: $260k - $320k.</p>"
        ),
        tags=["Security", "AI", "Security"],
    )
    job = JobNormaliser().normalize(raw)
    assert job.canonical_url == "https://boards.greenhouse.io/anthropic/jobs/401"
    assert job.work_mode == WorkMode.REMOTE
    assert job.inferred_seniority == SeniorityLevel.PRINCIPAL
    assert job.inferred_employer_type == EmployerType.AI_LAB
    assert job.min_years_required == 10
    assert job.salary_min == 260_000
    assert job.salary_max == 320_000
    assert job.salary_currency == "USD"
    assert job.tags == ["AI", "Security"]
    assert len(job.content_hash) == 64
    assert job.content_hash == compute_content_hash(
        "anthropic", "Principal AI Security Architect", job.description_text
    )
