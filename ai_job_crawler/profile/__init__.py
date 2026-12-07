"""Profile ingestion, skill taxonomy, extraction, merging, and YAML persistence."""

from __future__ import annotations

from ai_job_crawler.profile.extractor import (
    canonicalise_skill_entries,
    compute_profile_hash,
    dump_profile_yaml,
    extract_profile_from_text,
    extract_years_experience,
    merge_profiles,
    normalize_text,
    split_resume_sections,
)
from ai_job_crawler.profile.parser import (
    SUPPORTED_EXTENSIONS,
    SUPPORTED_RESUME_EXTENSIONS,
    SUPPORTED_STRUCTURED_EXTENSIONS,
    ProfileParseError,
    load_profile,
    parse_resume_file,
    parse_structured_profile,
    read_structured_profile_raw,
)
from ai_job_crawler.profile.taxonomy import SkillTaxonomy

__all__ = [
    "ProfileParseError",
    "SUPPORTED_EXTENSIONS",
    "SUPPORTED_RESUME_EXTENSIONS",
    "SUPPORTED_STRUCTURED_EXTENSIONS",
    "SkillTaxonomy",
    "canonicalise_skill_entries",
    "compute_profile_hash",
    "dump_profile_yaml",
    "extract_profile_from_text",
    "extract_years_experience",
    "load_profile",
    "merge_profiles",
    "normalize_text",
    "parse_resume_file",
    "parse_structured_profile",
    "read_structured_profile_raw",
    "split_resume_sections",
]
