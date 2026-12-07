"""Deterministic evidence-backed fitment rationale builder (British English)."""

from __future__ import annotations

from ai_job_crawler.models import DimensionScore, FitGrade, NormalizedJob, SkillMatch


def build_rationale_summary(
    job: NormalizedJob,
    *,
    final_score: float,
    grade: FitGrade,
    dimensions: dict[str, DimensionScore],
    matched_skills: list[SkillMatch],
    missing_skills: list[str],
    penalties_applied: list[str],
    disqualified: bool,
    disqualification_reasons: list[str],
) -> str:
    """Build a concise, auditable fitment rationale grounded strictly in computed evidence."""
    grade_labels = {
        FitGrade.A: "Strong Fit",
        FitGrade.B: "Good Fit",
        FitGrade.C: "Partial Fit",
        FitGrade.D: "Low Fit",
    }
    if disqualified:
        reasons = "; ".join(disqualification_reasons) if disqualification_reasons else "dealbreaker"
        return (
            f"Grade D (Disqualified, capped at {final_score:.1f}/100) for {job.title} at "
            f"{job.company}: {reasons}"
        )

    parts: list[str] = [
        f"Grade {grade.value} ({grade_labels[grade]}, {final_score:.1f}/100) for "
        f"{job.title} at {job.company}."
    ]

    if matched_skills:
        top_matched = ", ".join(m.skill for m in matched_skills[:6])
        parts.append(f"Matched skills: {top_matched}.")
    if missing_skills:
        top_missing = ", ".join(missing_skills[:4])
        parts.append(f"Gaps: {top_missing}.")

    # Highlight strongest and weakest dimensions
    if dimensions:
        ordered = sorted(dimensions.values(), key=lambda d: d.score, reverse=True)
        strongest = ordered[0]
        weakest = ordered[-1]
        parts.append(
            f"Strongest signal: {strongest.name} ({strongest.score:.0f}/100); "
            f"lowest: {weakest.name} ({weakest.score:.0f}/100)."
        )

    if penalties_applied:
        parts.append(f"Penalties: {'; '.join(penalties_applied[:2])}.")

    return " ".join(parts)
