"""Deterministic profile extraction, merging, canonical hashing, and YAML serialisation.

This module imports only ``ai_job_crawler.models``, ``ai_job_crawler.profile.taxonomy``,
``PyYAML``, and the Python standard library.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from datetime import date
from typing import Any

import yaml

from ai_job_crawler.models import (
    CandidateProfile,
    CareerTrack,
    DomainPreference,
    SeniorityLevel,
    SkillEntry,
)
from ai_job_crawler.profile.taxonomy import SkillTaxonomy

_INVISIBLE_CHARS_RE = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_HYPHEN_WRAP_RE = re.compile(r"([a-z])-\n([a-z])")
_UNICODE_BULLET_RE = re.compile(r"^[ \t]*[•●▪◦‣⁃∙–][ \t]+", re.MULTILINE)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")

_SECTION_HEADINGS: dict[str, set[str]] = {
    "summary": {
        "summary",
        "professional summary",
        "executive summary",
        "profile",
        "professional profile",
        "about",
        "about me",
        "overview",
        "career summary",
        "career profile",
        "objective",
        "career objective",
        "bio",
    },
    "experience": {
        "experience",
        "work experience",
        "professional experience",
        "employment",
        "employment history",
        "work history",
        "career history",
        "relevant experience",
        "leadership experience",
        "positions held",
    },
    "skills": {
        "skills",
        "technical skills",
        "core skills",
        "key skills",
        "competencies",
        "core competencies",
        "technologies",
        "tech stack",
        "technical stack",
        "tools & technologies",
        "tools and technologies",
        "skills & technologies",
        "skills & expertise",
        "areas of expertise",
        "expertise",
        "capabilities",
        "technical expertise",
    },
    "certifications": {
        "certifications",
        "certificates",
        "credentials",
        "licenses & certifications",
        "licences & certifications",
        "licenses and certifications",
        "licences and certifications",
        "professional certifications",
        "accreditations",
        "qualifications",
    },
    "education": {
        "education",
        "academic background",
        "education & training",
        "academic qualifications",
        "degrees",
    },
    "projects": {
        "projects",
        "selected projects",
        "key projects",
        "notable projects",
        "open source",
        "open-source",
        "achievements",
        "key achievements",
        "selected achievements",
        "accomplishments",
        "outcomes",
        "selected outcomes",
        "selected projects & outcomes",
        "selected projects and outcomes",
        "impact & achievements",
        "portfolio",
        "highlights",
        "career highlights",
    },
    "other": {
        "publications",
        "speaking",
        "talks",
        "awards",
        "honors",
        "honours",
        "languages",
        "interests",
        "volunteering",
        "community",
        "references",
        "patents",
        "memberships",
        "affiliations",
    },
}

_HEADING_LOOKUP: dict[str, str] = {
    alias: bucket for bucket, aliases in _SECTION_HEADINGS.items() for alias in aliases
}

_INLINE_SECTION_RE = re.compile(
    r"^(?:#{1,6}\s*)?(?:\*\*|__)?(skills|technical skills|certifications|credentials|summary)"
    r"(?:\*\*|__)?\s*:\s*(.+)$",
    re.IGNORECASE,
)
_SETEXT_UNDERLINE_RE = re.compile(r"^[=-]{3,}$")

_CONTACT_LINE_RE = re.compile(
    r"(@|https?://|www\.|github\.com|linkedin\.com|\+?\d[\d\s().-]{7,}\d)",
    re.IGNORECASE,
)

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_MONTH_PATTERN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_PRESENT_PATTERN = r"(?:present|current|now|ongoing|today|to\s+date)"
_RANGE_SEP = r"(?:\s*-\s*|\s+(?:to|until|through)\s+)"

_MONTH_YEAR_RANGE_RE = re.compile(
    rf"\b(?P<sm>{_MONTH_PATTERN})\.?\s+(?P<sy>19[7-9]\d|20[0-3]\d)"
    rf"{_RANGE_SEP}"
    rf"(?:(?P<em>{_MONTH_PATTERN})\.?\s+(?P<ey>19[7-9]\d|20[0-3]\d)|(?P<pres>{_PRESENT_PATTERN}))\b",
    re.IGNORECASE,
)

_NUMERIC_MY_RANGE_RE = re.compile(
    rf"(?<![\d.])(?:(?P<sm1>0?[1-9]|1[0-2])/(?P<sy1>19[7-9]\d|20[0-3]\d)"
    rf"|(?P<sy2>19[7-9]\d|20[0-3]\d)-(?P<sm2>0?[1-9]|1[0-2]))"
    rf"{_RANGE_SEP}"
    rf"(?:(?P<em1>0?[1-9]|1[0-2])/(?P<ey1>19[7-9]\d|20[0-3]\d)"
    rf"|(?P<ey2>19[7-9]\d|20[0-3]\d)-(?P<em2>0?[1-9]|1[0-2])"
    rf"|(?P<pres>{_PRESENT_PATTERN}))(?![\d.])",
    re.IGNORECASE,
)

_YEAR_ONLY_RANGE_RE = re.compile(
    rf"(?<![\d.])(?P<sy>19[7-9]\d|20[0-3]\d)(?!\.)"
    rf"{_RANGE_SEP}"
    rf"(?:(?P<ey>19[7-9]\d|20[0-3]\d)(?!\.)|(?P<pres>{_PRESENT_PATTERN})\b)",
    re.IGNORECASE,
)

_EXPLICIT_YEARS_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)(?:\s+of)?\s+"
        r"(?:[\w/&-]+\s+){0,3}?(?:experience|expertise|background|career|leadership|"
        r"engineering|practice|industry)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:over|more\s+than|nearly|almost|approximately|~)?\s*(\d{1,2})\+?\s*"
        r"(?:years?|yrs?)\s+(?:in|leading|building|working|securing|architecting|"
        r"managing|designing|developing)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bexperience\s*[:-]\s*(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:years?|yrs?)\b",
        re.IGNORECASE,
    ),
)

_ROLE_NOUN_RE = re.compile(
    r"\b(?:engineer|architect|manager|director|head|vp|vice\s+president|ciso|cto|cio|ceo|"
    r"officer|lead|leader|principal|staff|researcher|scientist|analyst|consultant|"
    r"adviser|advisor|specialist|developer|strategist|partner|founder)\b",
    re.IGNORECASE,
)
_COMPANY_SUFFIX_RE = re.compile(
    r"\b(?:inc\.?|ltd\.?|llc|corp\.?|corporation|gmbh|plc|ventures|systems|labs|"
    r"technologies|holdings|group|solutions|partners|llp)\b",
    re.IGNORECASE,
)
_DATE_ONLY_RE = re.compile(
    rf"^(?:{_MONTH_PATTERN}\.?\s+)?(?:19|20)\d{{2}}(?:\s*-\s*(?:(?:{_MONTH_PATTERN}\.?\s+)?(?:19|20)\d{{2}}|{_PRESENT_PATTERN}))?$",
    re.IGNORECASE,
)

_IMPACT_METRIC_RE = re.compile(r"(?:\d+%|\$\d|£\d|€\d|\b\d+\+\s+\w+)")
_IMPACT_VERB_RE = re.compile(
    r"^(?:built|designed|architected|led|reduced|delivered|launched|authored|"
    r"published|scaled|established|implemented|created|improved|automated|"
    r"presented|advised|spearheaded|owned|migrated)\b",
    re.IGNORECASE,
)

_FAMILIAR_PREFIX_RE = re.compile(
    r"^(?:[-*]\s*)?(?:familiar(?:\s+with)?|exposure|working\s+knowledge|basic)\s*:",
    re.IGNORECASE,
)
_CORE_PREFIX_RE = re.compile(
    r"^(?:[-*]\s*)?(?:core|expert|primary|advanced|specialt(?:y|ies))\s*:",
    re.IGNORECASE,
)

_ADVISORY_RE = re.compile(
    r"\b(?:adviser|advisor|advisory|field\s+ciso|vciso|virtual\s+ciso|board\s+advisor|"
    r"principal\s+consultant)\b",
    re.IGNORECASE,
)
_MGMT_RE = re.compile(
    r"\b(?:ciso|cto|vp|vice\s+president|director|head\s+of|engineering\s+manager|"
    r"security\s+manager|people\s+management|direct\s+reports|led\s+a\s+team|"
    r"board\s+reporting|budget|security\s+leader)\b",
    re.IGNORECASE,
)
_IC_RE = re.compile(
    r"\b(?:engineer|architect|researcher|scientist|developer|hands-on|open-source|"
    r"production\s+code|built|architected|authored)\b",
    re.IGNORECASE,
)


def normalize_text(text: str) -> str:
    """Normalise extracted resume text for consistent downstream parsing."""
    if not text:
        return ""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _INVISIBLE_CHARS_RE.sub("", cleaned)
    cleaned = unicodedata.normalize("NFKC", cleaned)
    cleaned = (
        cleaned.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2212", "-")
    )
    cleaned = _HYPHEN_WRAP_RE.sub(r"\1\2", cleaned)
    cleaned = _UNICODE_BULLET_RE.sub("- ", cleaned)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = _MULTI_BLANK_RE.sub("\n\n", cleaned)
    return cleaned.strip()


def _clean_heading_candidate(line: str) -> str:
    """Strip Markdown/decoration tokens from a potential section heading."""
    cleaned = re.sub(r"^#{1,6}\s+", "", line.strip())
    cleaned = cleaned.strip("*_=-: \t")
    return " ".join(cleaned.lower().split())


def split_resume_sections(text: str) -> dict[str, str]:
    """Split a resume into canonical section buckets."""
    buckets: dict[str, list[str]] = {
        "header": [],
        "summary": [],
        "experience": [],
        "skills": [],
        "certifications": [],
        "education": [],
        "projects": [],
        "other": [],
    }
    lines = text.split("\n")
    current = "header"
    idx = 0

    while idx < len(lines):
        raw_line = lines[idx]
        stripped = raw_line.strip()
        if not stripped:
            if buckets[current] and buckets[current][-1] != "":
                buckets[current].append("")
            idx += 1
            continue

        # Check Setext underline on the following line
        is_setext = idx + 1 < len(lines) and bool(
            _SETEXT_UNDERLINE_RE.match(lines[idx + 1].strip())
        )
        if is_setext:
            candidate = _clean_heading_candidate(stripped)
            if candidate in _HEADING_LOOKUP:
                current = _HEADING_LOOKUP[candidate]
                idx += 2
                continue

        # Check inline "Skills: ..." / "Certifications: ..." lines without disturbing active section
        inline_match = _INLINE_SECTION_RE.match(stripped)
        if inline_match:
            label = inline_match.group(1).strip().lower()
            value = inline_match.group(2).strip()
            target_bucket = _HEADING_LOOKUP.get(label)
            if target_bucket and value:
                buckets[target_bucket].append(value)
                idx += 1
                continue

        # Standalone heading line check
        candidate = _clean_heading_candidate(stripped)
        if (
            len(stripped) <= 65
            and len(candidate.split()) <= 7
            and not stripped.endswith((".", ","))
            and candidate in _HEADING_LOOKUP
        ):
            current = _HEADING_LOOKUP[candidate]
            idx += 1
            continue

        buckets[current].append(stripped)
        idx += 1

    return {key: "\n".join(val).strip() for key, val in buckets.items()}


def _looks_like_name(text: str) -> bool:
    """Return ``True`` if ``text`` resembles a candidate name."""
    cleaned = text.strip()
    if not (2 <= len(cleaned) <= 60):
        return False
    words = cleaned.split()
    if not (1 <= len(words) <= 5):
        return False
    if _CONTACT_LINE_RE.search(cleaned):
        return False
    allowed = sum(1 for ch in cleaned if ch.isalpha() or ch in " -'.")
    return (allowed / len(cleaned)) >= 0.7


def _extract_identity(
    text: str,
    sections: dict[str, str],
) -> tuple[str, str, str]:
    """Extract ``(name, headline, summary)`` from header and summary sections."""
    header_source = sections.get("header") or "\n".join(text.split("\n")[:5])
    header_lines = [
        re.sub(r"^#{1,6}\s+", "", line).strip("*_ ")
        for line in header_source.split("\n")
        if line.strip()
    ]

    non_contact = [
        line
        for line in header_lines
        if not _CONTACT_LINE_RE.search(line) and not re.fullmatch(r"[-=_|·•\s]+", line)
    ]

    name = "Candidate"
    headline = ""
    remaining_header: list[str] = []

    if non_contact:
        first = non_contact[0]
        split_parts = re.split(r"\s+(?:\||-|—|·)\s+", first, maxsplit=1)
        left = split_parts[0].strip()
        if _looks_like_name(left):
            name = left
            if len(split_parts) == 2 and len(split_parts[1].strip()) <= 140:
                headline = split_parts[1].strip()
            remaining_header = non_contact[1:]
        else:
            remaining_header = non_contact

    if not headline and remaining_header:
        candidate_headline = remaining_header[0].strip()
        if len(candidate_headline) <= 140 and not candidate_headline.endswith("."):
            headline = candidate_headline
            remaining_header = remaining_header[1:]

    summary = sections.get("summary", "").strip()
    if not summary:
        prose_lines = [line for line in remaining_header if len(line) >= 40]
        summary = " ".join(prose_lines)
    summary = summary[:2000].strip()

    return name, headline, summary


def _extract_skills_with_proficiency(
    full_text: str,
    sections: dict[str, str],
    taxonomy: SkillTaxonomy,
) -> list[SkillEntry]:
    """Extract canonical skills and assign deterministic proficiency estimates."""
    mentions = taxonomy.count_skill_mentions(full_text)
    if not mentions:
        return []

    skills_text = sections.get("skills", "")
    exp_text = sections.get("experience", "")
    proj_text = sections.get("projects", "")
    summary_header = f"{sections.get('header', '')}\n{sections.get('summary', '')}".strip()
    edu_other = f"{sections.get('education', '')}\n{sections.get('other', '')}".strip()

    in_skills = set(taxonomy.extract_skills(skills_text))
    in_exp_proj = set(taxonomy.extract_skills(f"{exp_text}\n{proj_text}"))
    in_summary = set(taxonomy.extract_skills(summary_header))
    in_edu_other = set(taxonomy.extract_skills(edu_other))

    has_sections = any(
        bool(sections.get(k)) for k in ("skills", "experience", "projects", "summary")
    )

    familiar_skills: set[str] = set()
    core_skills: set[str] = set()
    for line in skills_text.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        if _FAMILIAR_PREFIX_RE.match(stripped):
            familiar_skills.update(taxonomy.extract_skills(stripped))
        elif _CORE_PREFIX_RE.match(stripped):
            core_skills.update(taxonomy.extract_skills(stripped))

    entries: list[SkillEntry] = []
    for canonical, count in mentions.items():
        if not has_sections:
            if count >= 3:
                prof = 1.0
            elif count == 2:
                prof = 0.80
            else:
                prof = 0.65
        else:
            if canonical in in_skills and canonical in in_exp_proj:
                prof = 1.0 if count >= 3 else 0.90
            elif canonical in in_exp_proj:
                prof = 0.85 if count >= 2 else 0.75
            elif canonical in in_skills:
                prof = 0.70
            elif canonical in in_summary:
                prof = 0.80
            elif canonical in in_edu_other:
                prof = 0.50
            else:
                prof = 0.65

        if canonical in core_skills:
            prof = max(prof, 0.95)
        if canonical in familiar_skills:
            prof = min(prof, 0.50)

        prof = round(min(1.0, max(0.40, prof)), 2)
        entries.append(SkillEntry(name=canonical, proficiency=prof, must_have=False))

    entries.sort(key=lambda item: (-item.proficiency, item.name))
    return entries


def _extract_certifications(
    full_text: str,
    sections: dict[str, str],
    taxonomy: SkillTaxonomy,
) -> list[str]:
    """Extract canonical and niche certifications without duplicates."""
    found: list[str] = []
    seen_lower: set[str] = set()

    for cert in taxonomy.extract_certifications(full_text):
        key = cert.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            found.append(cert)

    cert_section = sections.get("certifications", "")
    if cert_section:
        for raw_line in cert_section.split("\n"):
            line = re.sub(r"^[-*]\s+", "", raw_line).strip()
            if not line:
                continue
            tokens = re.split(r"[|·;,]", line)
            for token in tokens:
                cleaned = re.sub(r"\s*\([^)]{0,60}\)\s*", " ", token).strip()
                cleaned = re.sub(r"\s+", " ", cleaned).strip(" -–—:")
                if not (2 <= len(cleaned) <= 60):
                    continue
                if len(cleaned.split()) > 7:
                    continue
                # Skip fragments that are already covered by a taxonomy cert matched in this token
                token_tax_certs = taxonomy.extract_certifications(token)
                if token_tax_certs:
                    for tc in token_tax_certs:
                        if tc.lower() not in seen_lower:
                            seen_lower.add(tc.lower())
                            found.append(tc)
                    continue
                normalised = taxonomy.normalize_certification(cleaned)
                key = normalised.lower()
                if key not in seen_lower:
                    seen_lower.add(key)
                    found.append(normalised)

    return found


def _extract_date_intervals(text: str, ref: date) -> list[tuple[int, int]]:
    """Parse employment date ranges into half-open month intervals ``[start_m, end_m)``."""
    intervals: list[tuple[int, int]] = []
    masked = text
    ref_end_m = ref.year * 12 + ref.month

    def _add_interval(start_year: int, start_m: int, end_m: int) -> None:
        if start_year < 1970 or start_year > ref.year + 1:
            return
        if end_m < start_m or (end_m - start_m) > 50 * 12:
            return
        intervals.append((start_m, end_m))

    # 1. Month YYYY - Month YYYY / Present
    def _consume_month_year(match: re.Match[str]) -> str:
        sm = _MONTH_MAP[match.group("sm").lower()]
        sy = int(match.group("sy"))
        start_m = sy * 12 + (sm - 1)
        if match.group("pres"):
            end_m = ref_end_m
        else:
            em = _MONTH_MAP[match.group("em").lower()]
            ey = int(match.group("ey"))
            end_m = ey * 12 + em
        _add_interval(sy, start_m, end_m)
        return " " * len(match.group(0))

    masked = _MONTH_YEAR_RANGE_RE.sub(_consume_month_year, masked)

    # 2. MM/YYYY - MM/YYYY and YYYY-MM - YYYY-MM
    def _consume_numeric_my(match: re.Match[str]) -> str:
        if match.group("sy1"):
            sy = int(match.group("sy1"))
            sm = int(match.group("sm1"))
        else:
            sy = int(match.group("sy2"))
            sm = int(match.group("sm2"))
        start_m = sy * 12 + (sm - 1)

        if match.group("pres"):
            end_m = ref_end_m
        elif match.group("ey1"):
            ey = int(match.group("ey1"))
            em = int(match.group("em1"))
            end_m = ey * 12 + em
        else:
            ey = int(match.group("ey2"))
            em = int(match.group("em2"))
            end_m = ey * 12 + em

        _add_interval(sy, start_m, end_m)
        return " " * len(match.group(0))

    masked = _NUMERIC_MY_RANGE_RE.sub(_consume_numeric_my, masked)

    # 3. Year-only ranges: YYYY - YYYY / Present
    for match in _YEAR_ONLY_RANGE_RE.finditer(masked):
        sy = int(match.group("sy"))
        start_m = sy * 12
        if match.group("pres"):
            end_m = ref_end_m
        else:
            ey = int(match.group("ey"))
            end_m = ey * 12
        _add_interval(sy, start_m, end_m)

    return intervals


def extract_years_experience(
    text: str,
    sections: dict[str, str],
    reference_date: date | None = None,
) -> float | None:
    """Estimate total work experience years via explicit mentions and interval-merged dates."""
    ref = reference_date or date.today()

    # Method A: Explicit mentions in summary, header, and experience
    explicit_candidates: list[float] = []
    explicit_text = "\n".join(
        part
        for part in (
            sections.get("summary", ""),
            sections.get("header", ""),
            sections.get("experience", ""),
        )
        if part
    ) or text

    for pattern in _EXPLICIT_YEARS_PATTERNS:
        for match in pattern.finditer(explicit_text):
            val = float(match.group(1))
            if 0.0 < val <= 50.0:
                explicit_candidates.append(val)
    explicit_years = max(explicit_candidates) if explicit_candidates else None

    # Method B: Interval-merged date ranges strictly excluding education & certifications
    exp_section = sections.get("experience", "").strip()
    if exp_section:
        date_text = exp_section
    else:
        excluded_chunks = [
            sections.get("education", "").strip(),
            sections.get("certifications", "").strip(),
        ]
        date_text = text
        for chunk in excluded_chunks:
            if chunk:
                date_text = date_text.replace(chunk, "")

    intervals = _extract_date_intervals(date_text, ref)
    range_years: float | None = None
    if intervals:
        merged: list[tuple[int, int]] = []
        for start_m, end_m in sorted(intervals):
            if merged and start_m <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end_m))
            else:
                merged.append((start_m, end_m))
        total_months = sum(end_m - start_m for start_m, end_m in merged)
        if total_months > 0:
            range_years = round(total_months / 12.0, 1)

    if explicit_years is not None and range_years is not None:
        combined = max(explicit_years, range_years)
    elif explicit_years is not None:
        combined = explicit_years
    elif range_years is not None:
        combined = range_years
    else:
        return None

    return round(min(50.0, max(0.0, combined)), 1)


def _clean_role_segment(segment: str) -> str:
    """Clean a candidate role title segment."""
    cleaned = re.sub(r"^#{1,6}\s+", "", segment).strip("*_ \t")
    cleaned = re.sub(r"\s*\([^)]{0,60}\)\s*$", "", cleaned).strip()
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -–—|,:")
    return cleaned


def _is_valid_role_title(candidate: str) -> bool:
    """Return ``True`` if ``candidate`` looks like a genuine job title."""
    if not (3 <= len(candidate) <= 85):
        return False
    if len(candidate.split()) > 10:
        return False
    if _DATE_ONLY_RE.match(candidate):
        return False
    if _CONTACT_LINE_RE.search(candidate):
        return False
    if _COMPANY_SUFFIX_RE.search(candidate):
        return False
    return bool(_ROLE_NOUN_RE.search(candidate))


def _extract_titles(sections: dict[str, str], headline: str) -> list[str]:
    """Extract candidate target titles in recency order (capped at 5)."""
    titles: list[str] = []
    seen: set[str] = set()

    def _add(raw_seg: str) -> None:
        cleaned = _clean_role_segment(raw_seg)
        if not _is_valid_role_title(cleaned):
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            titles.append(cleaned)

    if headline:
        for seg in re.split(r"\s*(?:\||·|/)\s*", headline):
            _add(seg)

    exp_text = sections.get("experience", "")
    if exp_text:
        exp_lines = [line.strip() for line in exp_text.split("\n") if line.strip()]
        for idx, line in enumerate(exp_lines):
            if line.startswith(("-", "*")) or len(line) > 120:
                continue
            has_date = bool(
                _MONTH_YEAR_RANGE_RE.search(line)
                or _NUMERIC_MY_RANGE_RE.search(line)
                or _YEAR_ONLY_RANGE_RE.search(line)
            )
            next_has_date = (
                idx + 1 < len(exp_lines)
                and bool(
                    _MONTH_YEAR_RANGE_RE.search(exp_lines[idx + 1])
                    or _NUMERIC_MY_RANGE_RE.search(exp_lines[idx + 1])
                    or _YEAR_ONLY_RANGE_RE.search(exp_lines[idx + 1])
                )
            )
            is_heading = line.startswith("#") or "|" in line
            if not (has_date or next_has_date or is_heading):
                continue
            for seg in re.split(r"\s+(?:\||-|at|@)\s+|,\s+", line):
                _add(seg)
            if len(titles) >= 5:
                break

    return titles[:5]


def _infer_seniority(
    headline: str,
    titles: list[str],
    summary: str,
    years_experience: float | None,
    taxonomy: SkillTaxonomy,
) -> SeniorityLevel:
    """Infer candidate seniority from headline and top 2 recent titles (highest rank wins)."""
    priority_texts = [t for t in [headline, *titles[:2]] if t.strip()]
    best: SeniorityLevel = SeniorityLevel.UNKNOWN
    best_rank = -1

    for candidate in priority_texts:
        inferred = taxonomy.infer_seniority(candidate)
        if inferred.rank is not None and inferred.rank > best_rank:
            best = inferred
            best_rank = inferred.rank

    if best != SeniorityLevel.UNKNOWN:
        return best

    if summary:
        inferred_summary = taxonomy.infer_seniority("", summary)
        if inferred_summary != SeniorityLevel.UNKNOWN:
            return inferred_summary

    if years_experience is not None:
        if years_experience >= 12.0:
            return SeniorityLevel.PRINCIPAL
        if years_experience >= 8.0:
            return SeniorityLevel.STAFF
        if years_experience >= 5.0:
            return SeniorityLevel.SENIOR
        if years_experience >= 2.0:
            return SeniorityLevel.MID
        return SeniorityLevel.JUNIOR

    return SeniorityLevel.UNKNOWN


def _infer_career_track(
    headline: str,
    titles: list[str],
    summary: str,
) -> CareerTrack:
    """Infer candidate career track from headline, recent titles, and summary."""
    title_block = " | ".join(part for part in [headline, *titles[:2]] if part)
    combined = f"{title_block}\n{summary}".strip()
    if not combined:
        return CareerTrack.ANY

    advisory_in_title = bool(_ADVISORY_RE.search(title_block))
    mgmt_hits = len(_MGMT_RE.findall(combined))
    ic_hits = len(_IC_RE.findall(combined))

    if advisory_in_title and mgmt_hits == 0:
        return CareerTrack.ADVISORY
    if mgmt_hits > 0 and ic_hits > 0:
        return CareerTrack.HYBRID
    if mgmt_hits > 0:
        return CareerTrack.MANAGEMENT
    if ic_hits > 0:
        return CareerTrack.IC
    return CareerTrack.ANY


def _extract_outcomes_and_projects(sections: dict[str, str]) -> list[str]:
    """Collect notable project and impact bullets from projects and experience sections."""
    outcomes: list[str] = []
    seen: set[str] = set()

    def _add(bullet: str) -> None:
        cleaned = re.sub(r"\s+", " ", bullet).strip()
        if len(cleaned) < 20:
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            outcomes.append(cleaned)

    for raw_line in sections.get("projects", "").split("\n"):
        match = re.match(r"^[-*]\s+(.+)$", raw_line.strip())
        if match:
            _add(match.group(1))

    for raw_line in sections.get("experience", "").split("\n"):
        match = re.match(r"^[-*]\s+(.+)$", raw_line.strip())
        if not match:
            continue
        body = match.group(1).strip()
        if _IMPACT_METRIC_RE.search(body) or _IMPACT_VERB_RE.match(body):
            _add(body)
        if len(outcomes) >= 10:
            break

    return outcomes[:10]


def _infer_domains(
    skills: list[SkillEntry],
    taxonomy: SkillTaxonomy,
) -> list[DomainPreference]:
    """Infer candidate domains strictly from extracted skills using taxonomy categories."""
    grouped: dict[str, list[SkillEntry]] = {}
    for entry in skills:
        category = taxonomy.get_skill_category(entry.name)
        if not category or category == "other":
            continue
        grouped.setdefault(category, []).append(entry)

    scored_categories: list[tuple[float, str, list[SkillEntry]]] = []
    for category, entries in grouped.items():
        if len(entries) >= 2 or any(e.proficiency >= 0.85 for e in entries):
            total_prof = sum(e.proficiency for e in entries)
            scored_categories.append((total_prof, category, entries))

    if not scored_categories:
        return []

    scored_categories.sort(key=lambda item: (-item[0], item[1]))
    top = scored_categories[:5]
    max_score = top[0][0]
    min_score = top[-1][0]

    domains: list[DomainPreference] = []
    for total_prof, category, entries in top:
        if max_score > min_score:
            ratio = (total_prof - min_score) / (max_score - min_score)
            weight = round(0.8 + 0.6 * ratio, 2)
        else:
            weight = 1.2
        sorted_keywords = [
            e.name for e in sorted(entries, key=lambda item: (-item.proficiency, item.name))
        ][:8]
        domains.append(
            DomainPreference(
                name=taxonomy.get_category_display_name(category),
                keywords=sorted_keywords,
                weight=weight,
            )
        )
    return domains


def canonicalise_skill_entries(
    skills: list[SkillEntry],
    taxonomy: SkillTaxonomy | None = None,
) -> list[SkillEntry]:
    """Canonicalise and deduplicate skill entries, keeping max proficiency and any must-have."""
    if not skills:
        return []
    merged: dict[str, SkillEntry] = {}
    order: list[str] = []

    for entry in skills:
        canonical = (
            taxonomy.normalize(entry.name) if taxonomy is not None else entry.name.strip().lower()
        )
        if not canonical:
            continue
        if canonical not in merged:
            merged[canonical] = SkillEntry(
                name=canonical,
                proficiency=entry.proficiency,
                must_have=entry.must_have,
            )
            order.append(canonical)
        else:
            existing = merged[canonical]
            merged[canonical] = SkillEntry(
                name=canonical,
                proficiency=max(existing.proficiency, entry.proficiency),
                must_have=existing.must_have or entry.must_have,
            )

    return [merged[key] for key in order]


def compute_profile_hash(profile: CandidateProfile) -> str:
    """Compute an order-independent, idempotent SHA-256 hash over scoring-relevant fields."""
    payload: dict[str, Any] = {
        "headline": profile.headline.strip(),
        "summary": profile.summary.strip(),
        "raw_resume_text": profile.raw_resume_text.strip(),
        "target_titles": sorted({v.strip().lower() for v in profile.target_titles if v.strip()}),
        "excluded_titles": sorted(
            {v.strip().lower() for v in profile.excluded_titles if v.strip()}
        ),
        "seniority": profile.seniority.value,
        "track": profile.track.value,
        "years_experience": (
            round(float(profile.years_experience), 2)
            if profile.years_experience is not None
            else None
        ),
        "skills": sorted(
            [
                [s.name.strip().lower(), round(float(s.proficiency), 4), bool(s.must_have)]
                for s in profile.skills
                if s.name.strip()
            ]
        ),
        "certifications": sorted({v.strip().lower() for v in profile.certifications if v.strip()}),
        "outcomes_and_projects": sorted(
            {v.strip() for v in profile.outcomes_and_projects if v.strip()}
        ),
        "domains": sorted(
            [
                {
                    "name": d.name.strip().lower(),
                    "keywords": sorted({k.strip().lower() for k in d.keywords if k.strip()}),
                    "weight": round(float(d.weight), 4),
                }
                for d in profile.domains
                if d.name.strip()
            ],
            key=lambda item: item["name"],
        ),
        "preferred_employer_types": sorted({v.value for v in profile.preferred_employer_types}),
        "avoided_employer_types": sorted({v.value for v in profile.avoided_employer_types}),
        "preferred_work_modes": sorted({v.value for v in profile.preferred_work_modes}),
        "strict_remote": bool(profile.strict_remote),
        "preferred_locations": sorted(
            {v.strip().lower() for v in profile.preferred_locations if v.strip()}
        ),
        "min_salary": profile.min_salary,
        "salary_currency": profile.salary_currency.strip().upper(),
        "must_have_keywords": sorted(
            {v.strip().lower() for v in profile.must_have_keywords if v.strip()}
        ),
        "soft_exclusions": sorted(
            {v.strip().lower() for v in profile.soft_exclusions if v.strip()}
        ),
        "hard_dealbreakers": sorted(
            {v.strip().lower() for v in profile.hard_dealbreakers if v.strip()}
        ),
        "excluded_companies": sorted(
            {v.strip().lower() for v in profile.excluded_companies if v.strip()}
        ),
    }
    serialised = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(serialised.encode("utf-8")).hexdigest()


def extract_profile_from_text(
    raw_text: str,
    taxonomy: SkillTaxonomy | None = None,
    reference_date: date | None = None,
) -> CandidateProfile:
    """Deterministically extract a ``CandidateProfile`` from plain resume text."""
    tax = taxonomy or SkillTaxonomy.default()
    normalised = normalize_text(raw_text)
    sections = split_resume_sections(normalised)

    name, headline, summary = _extract_identity(normalised, sections)
    skills = _extract_skills_with_proficiency(normalised, sections, tax)
    certifications = _extract_certifications(normalised, sections, tax)
    years_experience = extract_years_experience(
        normalised, sections, reference_date=reference_date
    )
    target_titles = _extract_titles(sections, headline)
    if not headline and target_titles:
        headline = target_titles[0]

    seniority = _infer_seniority(headline, target_titles, summary, years_experience, tax)
    track = _infer_career_track(headline, target_titles, summary)
    outcomes_and_projects = _extract_outcomes_and_projects(sections)
    domains = _infer_domains(skills, tax)

    profile = CandidateProfile(
        name=name,
        headline=headline,
        summary=summary,
        raw_resume_text=normalised,
        target_titles=target_titles,
        seniority=seniority,
        track=track,
        years_experience=years_experience,
        skills=skills,
        certifications=certifications,
        outcomes_and_projects=outcomes_and_projects,
        domains=domains,
    )
    profile.profile_hash = compute_profile_hash(profile)
    return profile


_NON_EMPTY_STRING_FIELDS: frozenset[str] = frozenset(
    {"name", "headline", "summary", "salary_currency"}
)
_OPTIONAL_SCALAR_FIELDS: frozenset[str] = frozenset({"years_experience", "min_salary"})
_LIST_FIELDS: frozenset[str] = frozenset(
    {
        "target_titles",
        "excluded_titles",
        "skills",
        "certifications",
        "outcomes_and_projects",
        "domains",
        "preferred_employer_types",
        "avoided_employer_types",
        "preferred_work_modes",
        "preferred_locations",
        "must_have_keywords",
        "soft_exclusions",
        "hard_dealbreakers",
        "excluded_companies",
    }
)


def merge_profiles(
    inferred: CandidateProfile,
    explicit: CandidateProfile,
    explicit_fields: set[str] | None = None,
    taxonomy: SkillTaxonomy | None = None,
) -> CandidateProfile:
    """Merge an explicit YAML/JSON profile over a resume-inferred profile.

    Explicitly set fields override resume-inferred values while blank/omitted
    template fields fall back cleanly to inferred data. ``raw_resume_text`` from
    the resume is preserved unless explicitly supplied as non-empty text.
    """
    fields_set = explicit_fields if explicit_fields is not None else set(explicit.model_fields_set)
    merged_data = inferred.model_dump(mode="python")
    explicit_data = explicit.model_dump(mode="python")

    for field_name in fields_set - {"profile_hash"}:
        if field_name not in explicit_data:
            continue
        value = explicit_data[field_name]

        if field_name == "raw_resume_text":
            if isinstance(value, str) and value.strip():
                merged_data[field_name] = value
        elif field_name in _OPTIONAL_SCALAR_FIELDS:
            if value is not None:
                merged_data[field_name] = value
        elif field_name in _NON_EMPTY_STRING_FIELDS:
            if isinstance(value, str) and value.strip():
                merged_data[field_name] = value
        elif field_name == "seniority":
            if value != SeniorityLevel.UNKNOWN:
                merged_data[field_name] = value
        elif field_name == "track":
            if value != CareerTrack.UNKNOWN:
                merged_data[field_name] = value
        elif field_name == "strict_remote":
            merged_data[field_name] = bool(value)
        elif field_name in _LIST_FIELDS:
            if value:
                merged_data[field_name] = value
            elif not merged_data.get(field_name):
                merged_data[field_name] = []
        else:
            merged_data[field_name] = value

    merged = CandidateProfile.model_validate(merged_data)
    if taxonomy is not None:
        merged.skills = canonicalise_skill_entries(merged.skills, taxonomy)
    merged.profile_hash = compute_profile_hash(merged)
    return merged


class _LiteralBlockDumper(yaml.SafeDumper):
    """YAML SafeDumper that formats multiline strings with clean block literal style."""


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    if "\n" in value:
        return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", value)


_LiteralBlockDumper.add_representer(str, _represent_str)


_YAML_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Identity & positioning", ("name", "headline", "summary")),
    (
        "Target roles & seniority altitude",
        ("target_titles", "excluded_titles", "seniority", "track", "years_experience"),
    ),
    (
        "Skills, credentials & proof points",
        ("skills", "certifications", "outcomes_and_projects"),
    ),
    (
        "Domains & employer archetypes",
        ("domains", "preferred_employer_types", "avoided_employer_types"),
    ),
    (
        "Work mode, locations & compensation",
        (
            "preferred_work_modes",
            "strict_remote",
            "preferred_locations",
            "min_salary",
            "salary_currency",
        ),
    ),
    (
        "Filters & dealbreakers",
        ("must_have_keywords", "soft_exclusions", "hard_dealbreakers", "excluded_companies"),
    ),
)


def dump_profile_yaml(profile: CandidateProfile) -> str:
    """Serialise a ``CandidateProfile`` to clean, commented, StrEnum-safe YAML."""
    profile_hash = compute_profile_hash(profile)
    data = profile.model_dump(mode="json")
    data.pop("profile_hash", None)

    parts: list[str] = [
        "# AI Job Crawler — Candidate Profile",
        f"# profile_hash: {profile_hash} (recomputed automatically on load)",
        "# Customise any fields below and validate with `job-crawler profile validate`.",
    ]

    for heading, keys in _YAML_SECTIONS:
        section_dict = {key: data[key] for key in keys if key in data}
        dumped = yaml.dump(
            section_dict,
            Dumper=_LiteralBlockDumper,
            sort_keys=False,
            default_flow_style=False,
            allow_unicode=True,
            width=100,
        ).rstrip()
        parts.append(f"\n# --- {heading} ---\n{dumped}")

    raw_text = data.get("raw_resume_text", "")
    if isinstance(raw_text, str) and raw_text.strip():
        raw_dumped = yaml.dump(
            {"raw_resume_text": raw_text},
            Dumper=_LiteralBlockDumper,
            sort_keys=False,
            default_flow_style=False,
            allow_unicode=True,
            width=100,
        ).rstrip()
        parts.append(
            "\n# --- Extracted resume text (used for local TF-IDF/BM25 lexical similarity) ---\n"
            f"{raw_dumped}"
        )

    return "\n".join(parts) + "\n"
