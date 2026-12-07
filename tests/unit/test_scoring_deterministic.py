"""Unit tests for Stage 1 deterministic FitmentScorer."""

from __future__ import annotations

from ai_job_crawler.crawler.normalizer import normalize_job
from ai_job_crawler.models import (
    CandidateProfile,
    CareerTrack,
    DomainPreference,
    EmployerType,
    FitGrade,
    RawJob,
    SeniorityLevel,
    SkillEntry,
    WorkMode,
)
from ai_job_crawler.scoring import FitmentScorer


def _candidate() -> CandidateProfile:
    return CandidateProfile(
        name="Alex Morgan",
        headline="Principal AI Security Architect & Security Leader",
        summary=(
            "AI security architecture, threat modelling, enterprise AI governance, Python, AWS."
        ),
        target_titles=["Principal AI Security Architect", "Head of AI Security"],
        excluded_titles=["SOC Analyst Tier 1", "Intern"],
        seniority=SeniorityLevel.PRINCIPAL,
        track=CareerTrack.HYBRID,
        years_experience=12.0,
        skills=[
            SkillEntry(name="ai security", proficiency=1.0, must_have=True),
            SkillEntry(name="threat modelling", proficiency=1.0),
            SkillEntry(name="security architecture", proficiency=1.0),
            SkillEntry(name="python", proficiency=0.95),
            SkillEntry(name="kubernetes", proficiency=0.85),
            SkillEntry(name="aws", proficiency=0.85),
            SkillEntry(name="ai governance", proficiency=0.95),
        ],
        certifications=["CISM", "CDPSE"],
        domains=[
            DomainPreference(
                name="AI Security",
                keywords=[
                    "llm",
                    "ai security",
                    "prompt injection",
                    "agent security",
                    "ai governance",
                ],
                weight=1.5,
            )
        ],
        preferred_employer_types=[EmployerType.AI_LAB, EmployerType.SECURITY_VENDOR],
        avoided_employer_types=[EmployerType.MSSP],
        preferred_work_modes=[WorkMode.REMOTE],
        strict_remote=True,
        preferred_locations=["UK", "Remote"],
        min_salary=180_000,
        salary_currency="USD",
        soft_exclusions=["on-call rotation"],
        hard_dealbreakers=["top secret clearance"],
        excluded_companies=["BadCorp"],
        profile_hash="test-prof-hash",
    )


def test_golden_ranking_invariance_and_bounds() -> None:
    profile = _candidate()
    scorer = FitmentScorer()

    job_a = normalize_job(
        RawJob(
            source_name="anthropic",
            source_type="greenhouse",
            url="https://example.com/a",
            title="Principal AI Security Architect",
            company="Anthropic",
            location="Remote (UK / US)",
            work_mode=WorkMode.REMOTE,
            salary_min=260_000,
            salary_max=320_000,
            salary_currency="USD",
            description_text=(
                "Requirements:\n"
                "10+ years of experience in AI security, threat modelling, security architecture, "
                "Python, Kubernetes, AWS, and AI governance. CISM or CISSP preferred.\n"
                "Preferred:\nHands-on player-coach leading LLM and agent security.\n"
            ),
        )
    )
    job_a.id = 1

    job_b = normalize_job(
        RawJob(
            source_name="cloudco",
            source_type="lever",
            url="https://example.com/b",
            title="Senior Security Architect",
            company="Cloudflare",
            location="Remote (EMEA)",
            work_mode=WorkMode.REMOTE,
            description_text=(
                "Requirements:\n"
                "8+ years in security architecture, Python, AWS, AI security, and Kubernetes.\n"
                "Work on cloud platform security and threat modelling.\n"
            ),
        )
    )
    job_b.id = 2

    job_c = normalize_job(
        RawJob(
            source_name="other",
            source_type="himalayas",
            url="https://example.com/c",
            title="Junior Frontend Developer",
            company="WebShop",
            location="Remote",
            work_mode=WorkMode.REMOTE,
            description_text="Requirements:\n2 years React, CSS, HTML, Figma.",
        )
    )
    job_c.id = 3

    job_disq = normalize_job(
        RawJob(
            source_name="gov",
            source_type="generic",
            url="https://example.com/d",
            title="Principal AI Security Architect",
            company="DefenseOrg",
            location="London (Onsite)",
            work_mode=WorkMode.ONSITE,
            description_text=(
                "AI security, threat modelling, Python, AWS. Requires Top Secret clearance."
            ),
        )
    )
    job_disq.id = 4

    results = scorer.score_jobs([job_a, job_b, job_c, job_disq], profile)
    res_a, res_b, res_c, res_d = results

    assert res_a.grade == FitGrade.A
    assert res_a.final_score > res_b.final_score > res_c.final_score
    assert res_d.disqualified is True
    assert res_d.grade == FitGrade.D
    assert res_d.final_score <= 25.0
    assert any("clearance" in r.lower() for r in res_d.disqualification_reasons)
    assert any("strict remote" in r.lower() for r in res_d.disqualification_reasons)

    # Missing salary neutrality check on job_b
    assert any("not listed" in e.lower() for e in res_b.dimensions["constraints"].evidence)
    # Single-job cold-start works cleanly
    single = scorer.score_job(job_a, profile)
    assert 0.0 <= single.final_score <= 100.0
    assert single.grade == FitGrade.A
