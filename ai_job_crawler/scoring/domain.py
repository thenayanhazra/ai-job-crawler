"""Profile-driven domain saturation and employer archetype alignment scorer."""

from __future__ import annotations

import math
import re

from ai_job_crawler.models import CandidateProfile, DimensionScore, EmployerType, NormalizedJob


def _count_keyword_hits(text: str, keywords: list[str]) -> int:
    hits = 0
    for kw in keywords:
        cleaned = kw.strip()
        if not cleaned:
            continue
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(cleaned)}(?![A-Za-z0-9_])", re.I)
        if pattern.search(text):
            hits += 1
    return hits


def score_domain_and_employer(
    job: NormalizedJob,
    profile: CandidateProfile,
    weight: float,
) -> DimensionScore:
    """Evaluate domain relevance (saturation curve) and preferred/avoided employer archetype."""
    evidence: list[str] = []
    combined = f"{job.title}\n{job.company}\n{' '.join(job.tags)}\n{job.description_text}"

    # 1. Profile-driven domain saturation: 1 - exp(-0.45 * weighted_hits)
    domain_score: float | None = None
    if profile.domains:
        weighted_hits = 0.0
        matched_domains: list[str] = []
        for pref in profile.domains:
            terms = list(pref.keywords) if pref.keywords else [pref.name]
            hits = _count_keyword_hits(combined, terms)
            if hits > 0:
                weighted_hits += hits * pref.weight
                matched_domains.append(f"{pref.name} ({hits})")
        domain_score = 100.0 * (1.0 - math.exp(-0.45 * weighted_hits))
        if matched_domains:
            evidence.append(f"Domain signals matched: {', '.join(matched_domains)}.")
        else:
            evidence.append("No configured domain keywords detected in posting.")

    # 2. Employer archetype alignment
    emp_score: float | None = None
    has_emp_prefs = bool(profile.preferred_employer_types or profile.avoided_employer_types)
    if has_emp_prefs:
        emp = job.inferred_employer_type
        if emp in profile.avoided_employer_types:
            emp_score = 15.0
            evidence.append(f"Avoided employer archetype detected: {emp.value}.")
        elif emp in profile.preferred_employer_types:
            emp_score = 98.0
            evidence.append(f"Preferred employer archetype matched: {emp.value}.")
        elif emp == EmployerType.UNKNOWN:
            emp_score = 65.0
            evidence.append("Employer archetype unclassified (neutral score).")
        else:
            emp_score = 60.0
            evidence.append(f"Neutral employer archetype: {emp.value}.")

    if domain_score is not None and emp_score is not None:
        raw = 0.70 * domain_score + 0.30 * emp_score
    elif domain_score is not None:
        raw = domain_score
    elif emp_score is not None:
        raw = emp_score
    else:
        raw = 60.0
        evidence.append("No domain or employer archetype preferences configured (neutral).")

    score_val = max(0.0, min(100.0, round(raw, 2)))
    return DimensionScore(
        name="domain",
        score=score_val,
        weight=weight,
        weighted_contribution=round(score_val * weight, 2),
        evidence=evidence,
    )
