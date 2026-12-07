"""Unit tests for ai_job_crawler.models (enums, Pydantic v2 contracts, import hygiene)."""

from __future__ import annotations

import ast
import sys
from datetime import UTC
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_job_crawler.models import (
    CandidateProfile,
    CareerTrack,
    CrawlError,
    CrawlRunSummary,
    DimensionScore,
    DomainPreference,
    EmployerType,
    FitGrade,
    FitmentResult,
    JobQueryFilter,
    JobStatus,
    JobWithFitment,
    LLMAnalysis,
    NormalizedJob,
    RawJob,
    SeniorityLevel,
    SkillEntry,
    SkillMatch,
    WorkMode,
    utc_now,
)


def test_models_import_hygiene_stdlib_and_pydantic_only() -> None:
    """models.py must strictly import only stdlib and pydantic."""
    models_path = Path(__file__).resolve().parents[2] / "ai_job_crawler" / "models.py"
    tree = ast.parse(models_path.read_text(encoding="utf-8"))
    allowed = set(sys.stdlib_module_names) | {"pydantic"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed, f"Forbidden import in models.py: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root in allowed, f"Forbidden import in models.py: {node.module}"


def test_strenum_values_and_case_folding() -> None:
    """All 6 StrEnums stringify to their values, fold case harmlessly, and reject junk."""
    assert str(WorkMode.REMOTE) == "remote"
    assert WorkMode("REMOTE") == WorkMode.REMOTE
    assert WorkMode("on-site") == WorkMode.ONSITE
    assert WorkMode("On_Site") == WorkMode.ONSITE

    assert str(SeniorityLevel.PRINCIPAL) == "principal"
    assert SeniorityLevel("Director") == SeniorityLevel.DIRECTOR
    assert SeniorityLevel.INTERN.rank == 0
    assert SeniorityLevel.EXECUTIVE.rank == 8
    assert SeniorityLevel.UNKNOWN.rank is None

    assert str(CareerTrack.HYBRID) == "hybrid"
    assert CareerTrack("ADVISORY") == CareerTrack.ADVISORY

    assert str(EmployerType.AI_LAB) == "ai_lab"
    assert EmployerType("AI Lab") == EmployerType.AI_LAB
    assert EmployerType("tech-saas") == EmployerType.TECH_SAAS

    assert str(JobStatus.INTERVIEWING) == "interviewing"
    assert JobStatus("SAVED") == JobStatus.SAVED

    assert str(FitGrade.A) == "A"
    assert FitGrade("b") == FitGrade.B
    assert FitGrade.A.meets_minimum(FitGrade.B)
    assert FitGrade.B.meets_minimum(FitGrade.B)
    assert not FitGrade.C.meets_minimum(FitGrade.B)

    with pytest.raises(ValueError):
        WorkMode("teleport")
    with pytest.raises(ValueError):
        FitGrade("Z")


def test_skill_and_domain_validation() -> None:
    """SkillEntry and DomainPreference enforce bounds and reject blank names."""
    skill = SkillEntry(name="  Python  ", proficiency=0.9, must_have=True)
    assert skill.name == "Python"

    with pytest.raises(ValidationError):
        SkillEntry(name="   ")
    with pytest.raises(ValidationError):
        SkillEntry(name="Python", proficiency=1.5)
    with pytest.raises(ValidationError):
        SkillEntry(name="Python", proficiency=0.05)

    domain = DomainPreference(name="AI Security", keywords=None, weight=1.5)
    assert domain.keywords == []
    with pytest.raises(ValidationError):
        DomainPreference(name="AI Security", weight=2.5)


def test_candidate_profile_coercions_and_defaults() -> None:
    """CandidateProfile supports shorthand strings, None lists, and isolated defaults."""
    p1 = CandidateProfile()
    p2 = CandidateProfile()
    p1.target_titles.append("Architect")
    assert p2.target_titles == []
    assert p1.preferred_work_modes == [WorkMode.REMOTE]

    coerced = CandidateProfile.model_validate(
        {
            "name": "Jordan Taylor",
            "skills": ["Python", {"name": "Rust", "proficiency": 0.8, "must_have": True}],
            "domains": ["AI Security", {"name": "Cloud", "keywords": ["aws"], "weight": 1.2}],
            "certifications": None,
            "preferred_work_modes": "Remote",
            "salary_currency": " gbp ",
            "seniority": "Principal",
            "track": "Hybrid",
            "preferred_employer_types": ["AI Lab", "tech-saas"],
        }
    )
    assert [s.name for s in coerced.skills] == ["Python", "Rust"]
    assert coerced.skills[1].must_have is True
    assert [d.name for d in coerced.domains] == ["AI Security", "Cloud"]
    assert coerced.certifications == []
    assert coerced.preferred_work_modes == [WorkMode.REMOTE]
    assert coerced.salary_currency == "GBP"
    assert coerced.seniority == SeniorityLevel.PRINCIPAL
    assert coerced.track == CareerTrack.HYBRID
    assert coerced.preferred_employer_types == [EmployerType.AI_LAB, EmployerType.TECH_SAAS]

    with pytest.raises(ValidationError):
        CandidateProfile(years_experience=-1.0)
    with pytest.raises(ValidationError):
        CandidateProfile(min_salary=-500)
    with pytest.raises(ValidationError):
        CandidateProfile(seniority="overlord")  # type: ignore[arg-type]


def test_job_fitment_and_crawl_models_json_roundtrip() -> None:
    """All job, fitment, filter, and crawl models round-trip cleanly through JSON."""
    now = utc_now()
    assert now.tzinfo == UTC

    raw = RawJob(
        source_name="anthropic",
        source_type="greenhouse",
        external_id="12345",
        url="https://boards.greenhouse.io/anthropic/jobs/12345",
        title="Staff AI Security Engineer",
        company="Anthropic",
        tags=None,  # type: ignore[arg-type]
        raw_metadata=None,  # type: ignore[arg-type]
    )
    assert raw.tags == []
    assert raw.raw_metadata == {}

    job = NormalizedJob(
        id=1,
        canonical_url="https://boards.greenhouse.io/anthropic/jobs/12345",
        content_hash="abc123",
        source_name="anthropic",
        source_type="greenhouse",
        company="Anthropic",
        title="Staff AI Security Engineer",
        work_mode=WorkMode.HYBRID,
        inferred_seniority=SeniorityLevel.STAFF,
        inferred_track=CareerTrack.IC,
        inferred_employer_type=EmployerType.AI_LAB,
        first_run_id=1,
        last_run_id=2,
    )

    fitment = FitmentResult(
        job_id=1,
        profile_hash="p" * 64,
        scoring_config_hash="s" * 64,
        deterministic_score=84.5,
        final_score=86.2,
        grade=FitGrade.A,
        dimensions={
            "skills": DimensionScore(
                name="skills",
                score=90.0,
                weight=0.35,
                weighted_contribution=31.5,
                evidence=["Matched ai security, python"],
            )
        },
        matched_skills=[SkillMatch(skill="ai security", matched_in="required", proficiency=1.0)],
        missing_skills=["go"],
        bonus_skills=["rust"],
        summary="Strong alignment.",
        llm_analysis=LLMAnalysis(
            provider="openai",
            model="gpt-4.1-mini",
            llm_score=90.0,
            rationale="Excellent match on AI security architecture.",
            talking_points=["MCP adversarial testing"],
        ),
    )

    composite = JobWithFitment(
        job=job,
        fitment=fitment,
        status=JobStatus.SAVED,
        notes="Priority application",
        sources=["anthropic", "himalayas"],
        notified_at=now,
    )
    restored = JobWithFitment.model_validate_json(composite.model_dump_json())
    assert restored.job.inferred_employer_type == EmployerType.AI_LAB
    assert restored.fitment is not None
    assert restored.fitment.grade == FitGrade.A
    assert restored.status == JobStatus.SAVED

    qfilter = JobQueryFilter(min_score=70.0, grades=[FitGrade.A, FitGrade.B], limit=50)
    assert JobQueryFilter.model_validate_json(qfilter.model_dump_json()) == qfilter

    summary = CrawlRunSummary(
        run_id=None,
        sources=["anthropic"],
        jobs_fetched=10,
        jobs_new=8,
        jobs_updated=1,
        jobs_deduplicated=1,
        errors=[
            CrawlError(
                source_name="remoteok",
                url="https://remoteok.com/api",
                error_type="RateLimited",
                message="HTTP 429",
                status_code=429,
            )
        ],
        status="partial",
    )
    restored_summary = CrawlRunSummary.model_validate_json(summary.model_dump_json())
    assert restored_summary.status == "partial"
    assert len(restored_summary.errors) == 1
