"""Shared domain enums and Pydantic v2 models for AI Job Crawler.

This module is strictly pure data contracts with zero business logic and imports
only the Python standard library and ``pydantic``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(UTC)


class _DomainModel(BaseModel):
    """Base configuration shared across all domain models."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class WorkMode(StrEnum):
    """Supported working arrangement classifications."""

    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    ANY = "any"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> WorkMode | None:
        if isinstance(value, str):
            normalised = value.strip().lower().replace("-", "").replace("_", "").replace(" ", "")
            for member in cls:
                if member.value == normalised:
                    return member
        return None


_SENIORITY_RANKS: dict[str, int] = {
    "intern": 0,
    "junior": 1,
    "mid": 2,
    "senior": 3,
    "staff": 4,
    "principal": 5,
    "manager": 6,
    "director": 7,
    "executive": 8,
}


class SeniorityLevel(StrEnum):
    """Ordered seniority ladder for candidates and roles."""

    INTERN = "intern"
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    STAFF = "staff"
    PRINCIPAL = "principal"
    MANAGER = "manager"
    DIRECTOR = "director"
    EXECUTIVE = "executive"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> SeniorityLevel | None:
        if isinstance(value, str):
            normalised = value.strip().lower()
            for member in cls:
                if member.value == normalised:
                    return member
        return None

    @property
    def rank(self) -> int | None:
        """Return ordinal rank (0..8) or ``None`` for ``unknown``."""
        return _SENIORITY_RANKS.get(self.value)


class CareerTrack(StrEnum):
    """Career track orientation."""

    IC = "ic"
    MANAGEMENT = "management"
    HYBRID = "hybrid"
    ADVISORY = "advisory"
    ANY = "any"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> CareerTrack | None:
        if isinstance(value, str):
            normalised = value.strip().lower()
            for member in cls:
                if member.value == normalised:
                    return member
        return None


class EmployerType(StrEnum):
    """Employer archetype taxonomy."""

    TECH_SAAS = "tech_saas"
    AI_LAB = "ai_lab"
    SECURITY_VENDOR = "security_vendor"
    ENTERPRISE = "enterprise"
    CONSULTANCY = "consultancy"
    MSSP = "mssp"
    GOVERNMENT = "government"
    STARTUP = "startup"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> EmployerType | None:
        if isinstance(value, str):
            normalised = value.strip().lower().replace("-", "_").replace(" ", "_")
            for member in cls:
                if member.value == normalised:
                    return member
        return None


class JobStatus(StrEnum):
    """Candidate triage status for a stored job."""

    NEW = "new"
    SAVED = "saved"
    APPLIED = "applied"
    INTERVIEWING = "interviewing"
    DISMISSED = "dismissed"

    @classmethod
    def _missing_(cls, value: object) -> JobStatus | None:
        if isinstance(value, str):
            normalised = value.strip().lower()
            for member in cls:
                if member.value == normalised:
                    return member
        return None


_GRADE_RANKS: dict[str, int] = {"A": 4, "B": 3, "C": 2, "D": 1}


class FitGrade(StrEnum):
    """Letter grade derived from fitment score thresholds."""

    A = "A"
    B = "B"
    C = "C"
    D = "D"

    @classmethod
    def _missing_(cls, value: object) -> FitGrade | None:
        if isinstance(value, str):
            normalised = value.strip().upper()
            for member in cls:
                if member.value == normalised:
                    return member
        return None

    @property
    def rank(self) -> int:
        """Return ordinal quality rank where A=4 and D=1."""
        return _GRADE_RANKS[self.value]

    def meets_minimum(self, min_grade: FitGrade) -> bool:
        """Return ``True`` if this grade is at least ``min_grade``."""
        return self.rank >= min_grade.rank


class SkillEntry(_DomainModel):
    """A single candidate skill with proficiency weight and optional must-have flag."""

    name: str = Field(min_length=1)
    proficiency: float = Field(default=1.0, ge=0.1, le=1.0)
    must_have: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Skill name must not be blank.")
            return stripped
        return value


class DomainPreference(_DomainModel):
    """A candidate domain preference with associated keywords and relative weight."""

    name: str = Field(min_length=1)
    keywords: list[str] = Field(default_factory=list)
    weight: float = Field(default=1.0, ge=0.1, le=2.0)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Domain name must not be blank.")
            return stripped
        return value

    @field_validator("keywords", mode="before")
    @classmethod
    def _coerce_keywords(cls, value: Any) -> Any:
        if value is None:
            return []
        return value


class CandidateProfile(_DomainModel):
    """Structured candidate profile used for deterministic and LLM fitment scoring."""

    name: str = "Candidate"
    headline: str = ""
    summary: str = ""
    raw_resume_text: str = ""
    target_titles: list[str] = Field(default_factory=list)
    excluded_titles: list[str] = Field(default_factory=list)
    seniority: SeniorityLevel = SeniorityLevel.UNKNOWN
    track: CareerTrack = CareerTrack.ANY
    years_experience: float | None = Field(default=None, ge=0.0, le=60.0)
    skills: list[SkillEntry] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    outcomes_and_projects: list[str] = Field(default_factory=list)
    domains: list[DomainPreference] = Field(default_factory=list)
    preferred_employer_types: list[EmployerType] = Field(default_factory=list)
    avoided_employer_types: list[EmployerType] = Field(default_factory=list)
    preferred_work_modes: list[WorkMode] = Field(default_factory=lambda: [WorkMode.REMOTE])
    strict_remote: bool = False
    preferred_locations: list[str] = Field(default_factory=list)
    min_salary: int | None = Field(default=None, ge=0)
    salary_currency: str = "USD"
    must_have_keywords: list[str] = Field(default_factory=list)
    soft_exclusions: list[str] = Field(default_factory=list)
    hard_dealbreakers: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    profile_hash: str = ""

    @field_validator("skills", mode="before")
    @classmethod
    def _coerce_skills(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, list):
            return [{"name": item} if isinstance(item, str) else item for item in value]
        return value

    @field_validator("domains", mode="before")
    @classmethod
    def _coerce_domains(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, list):
            return [{"name": item} if isinstance(item, str) else item for item in value]
        return value

    @field_validator(
        "target_titles",
        "excluded_titles",
        "certifications",
        "outcomes_and_projects",
        "preferred_employer_types",
        "avoided_employer_types",
        "preferred_locations",
        "must_have_keywords",
        "soft_exclusions",
        "hard_dealbreakers",
        "excluded_companies",
        mode="before",
    )
    @classmethod
    def _coerce_none_list(cls, value: Any) -> Any:
        if value is None:
            return []
        return value

    @field_validator("preferred_work_modes", mode="before")
    @classmethod
    def _coerce_work_modes(cls, value: Any) -> Any:
        if value is None:
            return [WorkMode.REMOTE]
        if isinstance(value, str):
            return [value]
        return value

    @field_validator("salary_currency", mode="before")
    @classmethod
    def _normalise_currency(cls, value: Any) -> Any:
        if value is None:
            return "USD"
        if isinstance(value, str):
            cleaned = value.strip().upper()
            return cleaned or "USD"
        return value


class RawJob(_DomainModel):
    """Unnormalised job posting emitted directly by a source adapter."""

    source_name: str
    source_type: str
    external_id: str | None = None
    url: str
    title: str
    company: str
    location: str = ""
    department: str = ""
    description_html: str = ""
    description_text: str = ""
    salary_raw: str = ""
    salary_min: int | None = Field(default=None, ge=0)
    salary_max: int | None = Field(default=None, ge=0)
    salary_currency: str | None = None
    work_mode: WorkMode = WorkMode.UNKNOWN
    posted_at: datetime | None = None
    tags: list[str] = Field(default_factory=list)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("tags", mode="before")
    @classmethod
    def _coerce_tags(cls, value: Any) -> Any:
        return [] if value is None else value

    @field_validator("raw_metadata", mode="before")
    @classmethod
    def _coerce_metadata(cls, value: Any) -> Any:
        return {} if value is None else value


class NormalizedJob(_DomainModel):
    """Canonicalised, deduplicable job record stored in SQLite."""

    id: int | None = None
    canonical_url: str
    content_hash: str
    source_name: str
    source_type: str
    external_id: str | None = None
    company: str
    title: str
    location: str = ""
    department: str = ""
    work_mode: WorkMode = WorkMode.UNKNOWN
    inferred_seniority: SeniorityLevel = SeniorityLevel.UNKNOWN
    inferred_track: CareerTrack = CareerTrack.UNKNOWN
    inferred_employer_type: EmployerType = EmployerType.UNKNOWN
    min_years_required: int | None = Field(default=None, ge=0, le=50)
    max_years_required: int | None = Field(default=None, ge=0, le=50)
    salary_min: int | None = Field(default=None, ge=0)
    salary_max: int | None = Field(default=None, ge=0)
    salary_currency: str | None = None
    description_raw: str = ""
    description_text: str = ""
    tags: list[str] = Field(default_factory=list)
    posted_at: datetime | None = None
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    first_run_id: int | None = None
    last_run_id: int | None = None
    is_active: bool = True

    @field_validator("tags", mode="before")
    @classmethod
    def _coerce_tags(cls, value: Any) -> Any:
        return [] if value is None else value


class DimensionScore(_DomainModel):
    """Single dimension breakdown within a deterministic fitment evaluation."""

    name: str
    score: float = Field(ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=1.0)
    weighted_contribution: float = Field(ge=0.0, le=100.0)
    evidence: list[str] = Field(default_factory=list)


class SkillMatch(_DomainModel):
    """Matched skill evidence between candidate profile and job description."""

    skill: str
    matched_in: Literal["required", "preferred", "general"] = "general"
    proficiency: float = Field(default=1.0, ge=0.0, le=1.0)


class LLMAnalysis(_DomainModel):
    """Structured output returned by the optional Stage 2 LLM deep review."""

    provider: str
    model: str
    llm_score: float = Field(ge=0.0, le=100.0)
    rationale: str
    talking_points: list[str] = Field(default_factory=list)
    resume_tailoring_tips: list[str] = Field(default_factory=list)
    red_flags: list[str] = Field(default_factory=list)


class FitmentResult(_DomainModel):
    """Complete deterministic (and optional LLM-blended) fitment evaluation for a job."""

    job_id: int
    profile_hash: str
    scoring_config_hash: str
    scored_at: datetime = Field(default_factory=utc_now)
    deterministic_score: float = Field(ge=0.0, le=100.0)
    final_score: float = Field(ge=0.0, le=100.0)
    grade: FitGrade
    disqualified: bool = False
    disqualification_reasons: list[str] = Field(default_factory=list)
    penalties_applied: list[str] = Field(default_factory=list)
    dimensions: dict[str, DimensionScore] = Field(default_factory=dict)
    matched_skills: list[SkillMatch] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    bonus_skills: list[str] = Field(default_factory=list)
    summary: str = ""
    llm_analysis: LLMAnalysis | None = None


class JobWithFitment(_DomainModel):
    """Composite view combining a stored job, its fitment score, provenance, and triage state."""

    job: NormalizedJob
    fitment: FitmentResult | None = None
    status: JobStatus = JobStatus.NEW
    notes: str = ""
    sources: list[str] = Field(default_factory=list)
    notified_at: datetime | None = None


class JobQueryFilter(_DomainModel):
    """Filter criteria for querying stored jobs from the repository or web API."""

    min_score: float | None = Field(default=None, ge=0.0, le=100.0)
    grades: list[FitGrade] | None = None
    statuses: list[JobStatus] | None = None
    work_modes: list[WorkMode] | None = None
    source_name: str | None = None
    query: str | None = None
    new_only: bool = False
    profile_hash: str | None = None
    include_dismissed: bool = False
    limit: int = Field(default=100, ge=1, le=10000)
    offset: int = Field(default=0, ge=0)


class CrawlError(_DomainModel):
    """Isolated per-source or per-item error captured during a crawl run."""

    source_name: str
    url: str = ""
    error_type: str
    message: str
    status_code: int | None = None


class CrawlRunSummary(_DomainModel):
    """Audit summary of a single crawl execution."""

    run_id: int | None = None
    started_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    sources: list[str] = Field(default_factory=list)
    jobs_fetched: int = Field(default=0, ge=0)
    jobs_new: int = Field(default=0, ge=0)
    jobs_updated: int = Field(default=0, ge=0)
    jobs_deduplicated: int = Field(default=0, ge=0)
    errors: list[CrawlError] = Field(default_factory=list)
    status: Literal["running", "completed", "partial", "failed"] = "running"
