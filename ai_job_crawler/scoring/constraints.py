"""Practical constraints (work mode, location, salary) plus soft exclusions & hard dealbreakers."""

from __future__ import annotations

import re

from ai_job_crawler.config import ScoringConfig
from ai_job_crawler.models import (
    CandidateProfile,
    DimensionScore,
    NormalizedJob,
    WorkMode,
)

_REGION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "uk": ("uk", "united kingdom", "london", "britain", "england", "emea", "europe"),
    "united kingdom": ("uk", "united kingdom", "london", "britain", "england", "emea", "europe"),
    "us": ("us", "usa", "united states", "america", "north america"),
    "united states": ("us", "usa", "united states", "america", "north america"),
    "europe": ("europe", "eu", "emea", "uk", "germany", "france", "netherlands", "ireland"),
    "eu": ("eu", "europe", "emea", "germany", "france", "netherlands", "ireland", "spain"),
    "india": ("india", "bengaluru", "bangalore", "hyderabad", "mumbai", "pune", "delhi", "apac"),
    "remote": ("remote", "worldwide", "global", "anywhere", "distributed"),
}


def _contains_phrase(text: str, phrase: str) -> bool:
    cleaned = phrase.strip()
    if not cleaned:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(cleaned)}(?![A-Za-z0-9_])", re.IGNORECASE)
    return bool(pattern.search(text))


def _convert_currency(
    amount: float,
    from_currency: str,
    to_currency: str,
    rates_to_usd: dict[str, float],
) -> float | None:
    src = from_currency.strip().upper()
    dst = to_currency.strip().upper()
    if src == dst:
        return amount
    src_rate = rates_to_usd.get(src)
    dst_rate = rates_to_usd.get(dst)
    if not src_rate or not dst_rate:
        return None
    usd = amount * src_rate
    return usd / dst_rate


def _evaluate_work_mode(
    job: NormalizedJob,
    profile: CandidateProfile,
) -> tuple[float, str, str | None]:
    prefs = profile.preferred_work_modes or [WorkMode.ANY]
    if profile.strict_remote and job.work_mode in {WorkMode.ONSITE, WorkMode.HYBRID}:
        return (
            0.0,
            f"Work mode '{job.work_mode.value}' violates strict_remote constraint.",
            f"Strict remote required, but role is {job.work_mode.value}.",
        )
    if WorkMode.ANY in prefs:
        return 1.0, f"Work mode '{job.work_mode.value}' accepted (any preferred).", None
    if job.work_mode in prefs:
        return 1.0, f"Work mode matches preference ({job.work_mode.value}).", None
    if job.work_mode == WorkMode.UNKNOWN:
        return 0.70, "Work mode unspecified in posting (neutral score).", None
    if job.work_mode == WorkMode.HYBRID and WorkMode.REMOTE in prefs:
        return 0.45, "Role is hybrid whereas candidate prefers remote.", None
    return 0.20, f"Work mode '{job.work_mode.value}' outside preferences.", None


def _evaluate_location(job: NormalizedJob, profile: CandidateProfile) -> tuple[float, str]:
    if not profile.preferred_locations:
        return 0.85, "No location restriction configured."
    loc_text = f"{job.location} {job.title}".lower()
    if not job.location.strip():
        if job.work_mode == WorkMode.REMOTE:
            return 0.90, "Remote role with open location."
        return 0.70, "Location unspecified in posting (neutral)."

    if any(tok in loc_text for tok in ("worldwide", "global", "anywhere")):
        return 1.0, f"Location '{job.location}' is globally compatible."

    for pref in profile.preferred_locations:
        pl = pref.strip().lower()
        if not pl:
            continue
        aliases = _REGION_SYNONYMS.get(pl, (pl,))
        if any(alias in loc_text for alias in aliases):
            return 1.0, f"Location '{job.location}' matches preferred region '{pref}'."

    if job.work_mode == WorkMode.REMOTE:
        return 0.55, f"Remote role limited to '{job.location}' (outside preferred locations)."
    return 0.20, f"Location '{job.location}' outside preferred locations."


def _evaluate_salary(
    job: NormalizedJob,
    profile: CandidateProfile,
    scoring_config: ScoringConfig,
) -> tuple[float, str]:
    if profile.min_salary is None or profile.min_salary <= 0:
        return 0.85, "No minimum salary floor configured."
    if job.salary_min is None and job.salary_max is None:
        return 0.75, "Compensation not listed (neutral score applied)."

    job_ref = float(job.salary_max or job.salary_min or 0)
    job_curr = (job.salary_currency or profile.salary_currency or "USD").upper()
    converted = _convert_currency(
        job_ref,
        job_curr,
        profile.salary_currency,
        scoring_config.currency_rates_to_usd,
    )
    if converted is None:
        return 0.75, f"Unmapped currency '{job_curr}' (neutral score applied)."

    floor = float(profile.min_salary)
    if converted >= floor:
        return (
            1.0,
            f"Compensation ({job_curr} {job_ref:,.0f}) meets floor "
            f"({profile.salary_currency} {floor:,.0f}).",
        )
    ratio = max(0.0, converted / floor)
    return (
        max(0.10, round(ratio**1.5, 3)),
        f"Compensation ({job_curr} {job_ref:,.0f}) below floor "
        f"({profile.salary_currency} {floor:,.0f}).",
    )


def score_constraints_and_penalties(
    job: NormalizedJob,
    profile: CandidateProfile,
    scoring_config: ScoringConfig,
    weight: float,
) -> tuple[DimensionScore, list[tuple[float, str]], list[str]]:
    """Score practical constraints and detect soft exclusions & hard dealbreakers."""
    wm_ratio, wm_note, wm_disq = _evaluate_work_mode(job, profile)
    loc_ratio, loc_note = _evaluate_location(job, profile)
    sal_ratio, sal_note = _evaluate_salary(job, profile, scoring_config)

    combined = 0.40 * wm_ratio + 0.30 * loc_ratio + 0.30 * sal_ratio
    score_val = max(0.0, min(100.0, round(combined * 100.0, 2)))
    dim = DimensionScore(
        name="constraints",
        score=score_val,
        weight=weight,
        weighted_contribution=round(score_val * weight, 2),
        evidence=[wm_note, loc_note, sal_note],
    )

    full_text = f"{job.title}\n{job.company}\n{job.location}\n{job.description_text}"
    penalties: list[tuple[float, str]] = []
    disqualifications: list[str] = []

    if wm_disq:
        disqualifications.append(wm_disq)

    # Excluded companies -> hard disqualification
    comp_lower = job.company.strip().lower()
    for exc_comp in profile.excluded_companies:
        ec = exc_comp.strip().lower()
        if ec and (ec == comp_lower or ec in comp_lower):
            disqualifications.append(
                f"Company '{job.company}' matches excluded company '{exc_comp}'."
            )

    # Hard dealbreakers -> hard disqualification
    for dealbreaker in profile.hard_dealbreakers:
        if _contains_phrase(full_text, dealbreaker):
            disqualifications.append(f"Hard dealbreaker triggered: '{dealbreaker.strip()}'.")

    # Excluded titles -> hard disqualification
    for exc_title in profile.excluded_titles:
        if _contains_phrase(job.title, exc_title):
            disqualifications.append(
                f"Role title '{job.title}' matches excluded title '{exc_title.strip()}'."
            )
            break

    # Soft exclusions -> -15 each (total soft penalty capped at -30 in engine)
    for soft in profile.soft_exclusions:
        if _contains_phrase(full_text, soft):
            penalties.append((15.0, f"Soft exclusion triggered: '{soft.strip()}' (-15.0)"))

    return dim, penalties, disqualifications
