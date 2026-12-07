"""Unit tests for ai_job_crawler.profile.extractor (splitting, years, merging, hashing, YAML)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from ai_job_crawler.models import (
    CandidateProfile,
    CareerTrack,
    DomainPreference,
    SeniorityLevel,
    SkillEntry,
    WorkMode,
)
from ai_job_crawler.profile.extractor import (
    compute_profile_hash,
    dump_profile_yaml,
    extract_profile_from_text,
    extract_years_experience,
    merge_profiles,
    split_resume_sections,
)
from ai_job_crawler.profile.parser import load_profile
from ai_job_crawler.profile.taxonomy import SkillTaxonomy


def test_section_splitter_handles_markdown_allcaps_setext_and_inline() -> None:
    """split_resume_sections handles Markdown, ALL-CAPS, Setext underlines, and inline labels."""
    text = """\
Jamie Fox | Principal Engineer

PROFESSIONAL SUMMARY
Seasoned engineer building distributed systems.

Work Experience
---------------
Staff Engineer | Acme | Jan 2020 - Dec 2023
- Built high-throughput Rust services.

Skills: Python, Rust, Kubernetes
Certifications: CKA

## Education
BSc Computer Science (2012 - 2016)
"""
    sections = split_resume_sections(text)
    assert "Jamie Fox" in sections["header"]
    assert "Seasoned engineer" in sections["summary"]
    assert "Acme" in sections["experience"]
    assert "Python, Rust, Kubernetes" in sections["skills"]
    assert "CKA" in sections["certifications"]
    assert "BSc Computer Science" in sections["education"]


def test_years_experience_interval_merging_and_education_exclusion() -> None:
    """Overlapping jobs are merged without double-counting and education dates are ignored."""
    resume = """\
# Alex Morgan | Principal AI Security Architect

## Work Experience
### Principal AI Security Architect | Meridian AI | Jan 2022 - Present
- Led AI security architecture across Python 3.11 - 3.12 services.

### Advisory Security Architect | Northstar | Mar 2023 - Dec 2024
- Concurrent advisory role (fully overlaps Meridian AI!).

### Head of Security | Cobalt Cloud | Jun 2018 - Dec 2021
- Managed security engineering team.

## Education
- MSc Information Security (2012 - 2013)
- BSc Computer Science (2009 - 2012)
"""
    sections = split_resume_sections(resume)
    # Ref date: Dec 2025 -> Jun 2018 to Dec 2025 = 7 years 7 months = 91 months = 7.6 yrs
    years = extract_years_experience(resume, sections, reference_date=date(2025, 12, 1))
    assert years == pytest.approx(7.6, abs=0.1)


def test_seniority_uses_recent_altitude_not_early_junior_role(taxonomy: SkillTaxonomy) -> None:
    """Early-career junior roles must not downgrade a current Director/Principal candidate."""
    resume = """\
# Morgan Brooks | Director of Security Engineering

## Work Experience
### Director of Security Engineering | CloudScale | Jan 2022 - Present
- Led a team of 20 security engineers and reported quarterly metrics to the board.

### Senior Security Engineer | FinTrust | Jan 2018 - Dec 2021
- Built AppSec pipelines in Python and Go.

### Junior Security Analyst | EarlyCorp | Jan 2015 - Dec 2017
- Triaged alerts.
"""
    profile = extract_profile_from_text(resume, taxonomy=taxonomy, reference_date=date(2025, 1, 1))
    assert profile.seniority == SeniorityLevel.DIRECTOR
    assert profile.track in {CareerTrack.MANAGEMENT, CareerTrack.HYBRID}


def test_domain_inference_is_domain_neutral(taxonomy: SkillTaxonomy) -> None:
    """A pure frontend resume infers web/language domains with zero hardcoded security bias."""
    frontend_resume = """\
# Priya Nair | Senior Frontend Engineer

## Professional Summary
Frontend engineer building accessible web applications in TypeScript, React, and Next.js.

## Work Experience
### Senior Frontend Engineer | PixelCraft | Jan 2021 - Present
- Architected Next.js and React component libraries in TypeScript and JavaScript.
- Integrated GraphQL and REST API endpoints backed by Node.js services.

## Technical Skills
- Core: TypeScript, JavaScript, React, Next.js, Vue.js, Node.js, GraphQL
"""
    profile = extract_profile_from_text(frontend_resume, taxonomy=taxonomy)
    domain_names = [d.name for d in profile.domains]
    assert any("Backend, Web & APIs" in name for name in domain_names)
    assert not any("Security" in name for name in domain_names)
    assert profile.track == CareerTrack.IC


def test_sample_resume_extraction_end_to_end(
    sample_resume_path: Path,
    taxonomy: SkillTaxonomy,
) -> None:
    """examples/sample_resume.md extracts expected identity, skills, certs, years, and outcomes."""
    profile = extract_profile_from_text(
        sample_resume_path.read_text(encoding="utf-8"),
        taxonomy=taxonomy,
        reference_date=date(2026, 12, 1),
    )
    assert profile.name == "Alex Morgan"
    assert "Principal AI Security Architect" in profile.headline
    assert profile.seniority == SeniorityLevel.PRINCIPAL
    assert profile.track == CareerTrack.HYBRID
    assert profile.years_experience is not None
    assert 12.0 <= profile.years_experience <= 13.5  # overlap & education NOT double-counted!

    skills = {s.name for s in profile.skills}
    expected = {
        "ai security",
        "threat modelling",
        "kubernetes",
        "terraform",
        "python",
        "rust",
        "c++",
        "go",
    }
    assert expected.issubset(skills)
    assert {"CISM", "CDPSE", "TOGAF"}.issubset(set(profile.certifications))
    assert "API Security Architect" in profile.certifications
    assert len(profile.outcomes_and_projects) >= 3


def test_merge_profiles_overrides_and_preserves_resume_text(taxonomy: SkillTaxonomy) -> None:
    """merge_profiles applies explicit YAML overrides while preserving omitted resume fields."""
    inferred = CandidateProfile(
        name="Alex Morgan",
        headline="Principal Architect",
        raw_resume_text="Original resume text with AI security details.",
        seniority=SeniorityLevel.PRINCIPAL,
        years_experience=12.0,
        skills=[
            SkillEntry(name="python", proficiency=0.9),
            SkillEntry(name="rust", proficiency=0.8),
        ],
        certifications=["CISM"],
    )
    explicit = CandidateProfile(
        min_salary=200000,
        strict_remote=True,
        preferred_work_modes=[WorkMode.REMOTE],
        target_titles=["Head of AI Security"],
        skills=[],  # empty template list should fall back to inferred
    )
    explicit_fields = {
        "min_salary",
        "strict_remote",
        "preferred_work_modes",
        "target_titles",
        "skills",
    }
    merged = merge_profiles(
        inferred,
        explicit,
        explicit_fields=explicit_fields,
        taxonomy=taxonomy,
    )
    assert merged.name == "Alex Morgan"
    assert merged.raw_resume_text == "Original resume text with AI security details."
    assert merged.min_salary == 200000
    assert merged.strict_remote is True
    assert merged.target_titles == ["Head of AI Security"]
    assert {s.name for s in merged.skills} == {"python", "rust"}
    assert len(merged.profile_hash) == 64


def test_compute_profile_hash_idempotent_order_independent_and_sensitive() -> None:
    """compute_profile_hash is 64-char hex, order-independent, idempotent, and sensitive."""
    p1 = CandidateProfile(
        name="Candidate One",
        headline="Staff Engineer",
        target_titles=["Staff Engineer", "Principal Engineer"],
        skills=[
            SkillEntry(name="python", proficiency=1.0, must_have=True),
            SkillEntry(name="rust", proficiency=0.8),
        ],
        certifications=["CISM", "CISSP"],
        domains=[
            DomainPreference(name="AI Security", keywords=["mcp", "llm"], weight=1.5),
            DomainPreference(name="Cloud", keywords=["aws", "k8s"], weight=1.0),
        ],
        preferred_work_modes=[WorkMode.REMOTE, WorkMode.HYBRID],
    )
    p2 = CandidateProfile(
        name="Different Display Name",
        headline="Staff Engineer",
        target_titles=["Principal Engineer", "Staff Engineer"],
        skills=[
            SkillEntry(name="rust", proficiency=0.8),
            SkillEntry(name="python", proficiency=1.0, must_have=True),
        ],
        certifications=["CISSP", "CISM"],
        domains=[
            DomainPreference(name="Cloud", keywords=["k8s", "aws"], weight=1.0),
            DomainPreference(name="AI Security", keywords=["llm", "mcp"], weight=1.5),
        ],
        preferred_work_modes=[WorkMode.HYBRID, WorkMode.REMOTE],
        profile_hash="ignored-existing-hash",
    )

    h1 = compute_profile_hash(p1)
    h2 = compute_profile_hash(p2)
    assert len(h1) == 64
    assert h1 == h2

    # Mutating any scoring-relevant field changes the hash
    p_mut = p1.model_copy(update={"strict_remote": True})
    assert compute_profile_hash(p_mut) != h1


def test_dump_profile_yaml_roundtrip_and_strenum_safety(tmp_path: Path) -> None:
    """dump_profile_yaml emits clean StrEnum-safe YAML that round-trips with identical hash."""
    profile = CandidateProfile(
        name="Alex Morgan",
        headline="Principal AI Security Architect",
        summary="Line one of summary.\nLine two of summary.",
        raw_resume_text="Resume line 1\nResume line 2",
        target_titles=["Head of AI Security"],
        seniority=SeniorityLevel.PRINCIPAL,
        track=CareerTrack.HYBRID,
        years_experience=12.0,
        skills=[SkillEntry(name="ai security", proficiency=1.0, must_have=True)],
        preferred_work_modes=[WorkMode.REMOTE, WorkMode.HYBRID],
        min_salary=180000,
    )
    profile.profile_hash = compute_profile_hash(profile)

    rendered = dump_profile_yaml(profile)
    assert "!!python" not in rendered
    assert "summary: |" in rendered
    assert f"# profile_hash: {profile.profile_hash}" in rendered

    out_file = tmp_path / "profile.yaml"
    out_file.write_text(rendered, encoding="utf-8")
    reloaded = load_profile(profile_path=out_file)
    assert reloaded.profile_hash == profile.profile_hash
    assert reloaded.seniority == SeniorityLevel.PRINCIPAL
    assert reloaded.track == CareerTrack.HYBRID
