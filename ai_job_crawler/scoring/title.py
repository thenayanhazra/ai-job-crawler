"""Title similarity, seniority altitude, career track, and years-of-experience scorer."""

from __future__ import annotations

import re

from ai_job_crawler.models import (
    CandidateProfile,
    CareerTrack,
    DimensionScore,
    NormalizedJob,
    SeniorityLevel,
)
from ai_job_crawler.profile.taxonomy import SkillTaxonomy

_TITLE_STOPWORDS: frozenset[str] = frozenset(
    {"of", "and", "&", "the", "a", "an", "for", "in", "to", "-", "/", ",", "|"}
)


def _title_tokens(title: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9+#.]+", title.lower())
    return {t for t in tokens if t not in _TITLE_STOPWORDS and len(t) > 1}


def _char_bigrams(text: str) -> set[str]:
    cleaned = re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def _title_pair_similarity(a: str, b: str) -> float:
    ta, tb = _title_tokens(a), _title_tokens(b)
    jaccard = len(ta & tb) / len(ta | tb) if (ta and tb) else 0.0
    ba, bb = _char_bigrams(a), _char_bigrams(b)
    dice = (2.0 * len(ba & bb)) / (len(ba) + len(bb)) if (ba and bb) else 0.0
    return 0.65 * jaccard + 0.35 * dice


def _seniority_score(cand: SeniorityLevel, job_lvl: SeniorityLevel) -> tuple[float, str]:
    if cand == SeniorityLevel.UNKNOWN or job_lvl == SeniorityLevel.UNKNOWN:
        return 0.72, f"Seniority: candidate={cand.value}, role={job_lvl.value} (neutral)."
    cr, jr = cand.rank, job_lvl.rank
    assert cr is not None and jr is not None
    diff = abs(cr - jr)
    if diff == 0:
        return 1.0, f"Exact seniority match ({job_lvl.value})."
    if diff == 1:
        return 0.85, f"Adjacent seniority level ({cand.value} vs {job_lvl.value})."
    if diff == 2:
        return 0.60, f"Moderate seniority gap ({cand.value} vs {job_lvl.value})."
    if diff == 3:
        return 0.35, f"Significant seniority gap ({cand.value} vs {job_lvl.value})."
    return 0.10, f"Large seniority mismatch ({cand.value} vs {job_lvl.value})."


def _track_score(cand: CareerTrack, job_track: CareerTrack) -> tuple[float, str]:
    if cand in {CareerTrack.ANY, CareerTrack.UNKNOWN} or job_track in {
        CareerTrack.ANY,
        CareerTrack.UNKNOWN,
    }:
        return 0.80, f"Track: candidate={cand.value}, role={job_track.value} (neutral)."
    if cand == job_track:
        return 1.0, f"Exact career track alignment ({job_track.value})."
    if CareerTrack.HYBRID in {cand, job_track} and {cand, job_track} <= {
        CareerTrack.HYBRID,
        CareerTrack.IC,
        CareerTrack.MANAGEMENT,
    }:
        return 0.85, f"Compatible hybrid career track ({cand.value} vs {job_track.value})."
    return 0.45, f"Career track divergence ({cand.value} vs {job_track.value})."


def _years_score(
    cand_years: float | None,
    min_req: int | None,
    max_req: int | None,
) -> tuple[float | None, str | None]:
    if min_req is None and max_req is None:
        return None, None
    if cand_years is None:
        return 0.70, f"Role asks for {min_req}+ yrs (candidate years unset; neutral)."
    if min_req is not None and cand_years >= min_req:
        if max_req is not None and cand_years > max_req + 6:
            return (
                0.70,
                f"Candidate ({cand_years:.0f} yrs) exceeds typical {min_req}-{max_req} yrs band.",
            )
        return 1.0, f"Experience meets requirement ({cand_years:.0f} yrs vs {min_req}+ yrs)."
    assert min_req is not None
    gap = min_req - cand_years
    if gap <= 1.5:
        return 0.80, f"Near required experience ({cand_years:.0f} vs {min_req} yrs)."
    if gap <= 3.0:
        return 0.55, f"Below required experience ({cand_years:.0f} vs {min_req} yrs)."
    return 0.25, f"Significantly below required experience ({cand_years:.0f} vs {min_req} yrs)."


def score_title_and_seniority(
    job: NormalizedJob,
    profile: CandidateProfile,
    taxonomy: SkillTaxonomy,
    weight: float,
) -> DimensionScore:
    """Score title alignment, seniority altitude, track compatibility, and years fit."""
    evidence: list[str] = []
    job_variants = taxonomy.expand_title_synonyms(job.title) or [job.title.lower()]

    if profile.target_titles:
        best_sim = 0.0
        best_target = profile.target_titles[0]
        for target in profile.target_titles:
            target_variants = taxonomy.expand_title_synonyms(target) or [target.lower()]
            sim = max(
                _title_pair_similarity(tv, jv) for tv in target_variants for jv in job_variants
            )
            if sim > best_sim:
                best_sim = sim
                best_target = target
        title_ratio = best_sim
        evidence.append(
            f"Best title match: '{job.title}' vs '{best_target}' ({title_ratio * 100:.0f}%)."
        )
    else:
        title_ratio = 0.60
        evidence.append("No target_titles configured (neutral title baseline).")

    sen_ratio, sen_note = _seniority_score(profile.seniority, job.inferred_seniority)
    trk_ratio, trk_note = _track_score(profile.track, job.inferred_track)
    altitude_ratio = 0.65 * sen_ratio + 0.35 * trk_ratio
    evidence.append(sen_note)
    evidence.append(trk_note)

    yrs_ratio, yrs_note = _years_score(
        profile.years_experience, job.min_years_required, job.max_years_required
    )
    if yrs_ratio is not None:
        combined = 0.55 * title_ratio + 0.25 * altitude_ratio + 0.20 * yrs_ratio
        if yrs_note:
            evidence.append(yrs_note)
    else:
        # Re-weight 70/30 when JD omits explicit years requirement.
        combined = 0.70 * title_ratio + 0.30 * altitude_ratio

    score_val = max(0.0, min(100.0, round(combined * 100.0, 2)))
    return DimensionScore(
        name="title",
        score=score_val,
        weight=weight,
        weighted_contribution=round(score_val * weight, 2),
        evidence=evidence,
    )
