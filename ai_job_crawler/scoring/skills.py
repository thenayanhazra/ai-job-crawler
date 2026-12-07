"""Skills and credentials scoring dimension (section-aware Required vs Preferred split)."""

from __future__ import annotations

import re

from ai_job_crawler.models import CandidateProfile, DimensionScore, NormalizedJob, SkillMatch
from ai_job_crawler.profile.taxonomy import SkillTaxonomy

_REQUIRED_HEADING_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:required(?:\s+qualifications|\s+skills|\s+experience)?|"
    r"requirements|minimum\s+qualifications|must\s+haves?|what\s+you(?:'ll)?\s+bring|"
    r"qualifications|who\s+you\s+are)\s*:?\s*$",
    re.IGNORECASE,
)

_PREFERRED_HEADING_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:preferred(?:\s+qualifications|\s+skills|\s+experience)?|"
    r"nice\s+to\s+haves?|bonus(?:\s+points|\s+skills)?|desirable|"
    r"additional\s+qualifications|plus(?:es)?)\s*:?\s*$",
    re.IGNORECASE,
)

_OTHER_HEADING_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:about\s+(?:us|the\s+role|the\s+company)|benefits|compensation|"
    r"perks|equal\s+opportunity|how\s+to\s+apply|responsibilities|what\s+you(?:'ll)?\s+do)\s*:?\s*$",
    re.IGNORECASE,
)


def split_job_sections(text: str) -> tuple[str, str, str]:
    """Split JD text into ``(required_text, preferred_text, general_text)``."""
    req_lines: list[str] = []
    pref_lines: list[str] = []
    gen_lines: list[str] = []
    bucket = "general"

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if len(stripped) <= 80 and _REQUIRED_HEADING_RE.match(stripped):
            bucket = "required"
            continue
        if len(stripped) <= 80 and _PREFERRED_HEADING_RE.match(stripped):
            bucket = "preferred"
            continue
        if len(stripped) <= 80 and _OTHER_HEADING_RE.match(stripped):
            bucket = "general"
            continue

        if bucket == "required":
            req_lines.append(stripped)
        elif bucket == "preferred":
            pref_lines.append(stripped)
        else:
            gen_lines.append(stripped)

    return "\n".join(req_lines), "\n".join(pref_lines), "\n".join(gen_lines)


def _match_coverage(
    jd_skills: list[str],
    candidate_map: dict[str, float],
) -> tuple[float, list[tuple[str, float]], list[str]]:
    if not jd_skills:
        return 1.0, [], []
    matched: list[tuple[str, float]] = []
    missing: list[str] = []
    earned = 0.0
    for sk in jd_skills:
        if sk in candidate_map:
            prof = candidate_map[sk]
            matched.append((sk, prof))
            earned += 0.65 + 0.35 * prof
        else:
            missing.append(sk)
    return min(1.0, earned / len(jd_skills)), matched, missing


def score_skills(
    job: NormalizedJob,
    profile: CandidateProfile,
    taxonomy: SkillTaxonomy,
    weight: float,
) -> tuple[DimensionScore, list[SkillMatch], list[str], list[str], list[tuple[float, str]]]:
    """Evaluate skill & certification alignment and detect missing must-have criteria."""
    candidate_map: dict[str, float] = {}
    must_have_skills: set[str] = set()
    for entry in profile.skills:
        canon = taxonomy.normalize(entry.name)
        if not canon:
            continue
        candidate_map[canon] = max(candidate_map.get(canon, 0.0), entry.proficiency)
        if entry.must_have:
            must_have_skills.add(canon)

    full_jd = f"{job.title}\n{' '.join(job.tags)}\n{job.description_text}".strip()
    req_text, pref_text, _ = split_job_sections(job.description_text)

    req_skills = taxonomy.extract_skills(req_text) if req_text else []
    pref_skills = [
        s for s in (taxonomy.extract_skills(pref_text) if pref_text else []) if s not in req_skills
    ]
    all_jd_skills = taxonomy.extract_skills(full_jd)
    all_jd_set = set(all_jd_skills)

    matched_skills: list[SkillMatch] = []
    missing_skills: list[str] = []
    evidence: list[str] = []

    if req_skills and pref_skills:
        req_cov, req_m, req_miss = _match_coverage(req_skills, candidate_map)
        pref_cov, pref_m, pref_miss = _match_coverage(pref_skills, candidate_map)
        base_ratio = 0.72 * req_cov + 0.28 * pref_cov
        for sk, prof in req_m:
            matched_skills.append(SkillMatch(skill=sk, matched_in="required", proficiency=prof))
        for sk, prof in pref_m:
            matched_skills.append(SkillMatch(skill=sk, matched_in="preferred", proficiency=prof))
        missing_skills = req_miss + pref_miss
        evidence.append(
            f"Required skills matched: {len(req_m)}/{len(req_skills)}; "
            f"preferred matched: {len(pref_m)}/{len(pref_skills)}."
        )
    elif req_skills:
        req_cov, req_m, req_miss = _match_coverage(req_skills, candidate_map)
        # Also credit general skills mentioned in title/body outside Requirements section.
        extra_jd = [s for s in all_jd_skills if s not in req_skills]
        extra_cov, extra_m, _ = _match_coverage(extra_jd, candidate_map)
        base_ratio = 0.80 * req_cov + 0.20 * extra_cov if extra_jd else req_cov
        for sk, prof in req_m:
            matched_skills.append(SkillMatch(skill=sk, matched_in="required", proficiency=prof))
        for sk, prof in extra_m:
            matched_skills.append(SkillMatch(skill=sk, matched_in="general", proficiency=prof))
        missing_skills = req_miss
        evidence.append(f"Required skills matched: {len(req_m)}/{len(req_skills)}.")
    elif all_jd_skills:
        gen_cov, gen_m, gen_miss = _match_coverage(all_jd_skills, candidate_map)
        base_ratio = gen_cov
        for sk, prof in gen_m:
            matched_skills.append(SkillMatch(skill=sk, matched_in="general", proficiency=prof))
        missing_skills = gen_miss
        evidence.append(f"Skills matched: {len(gen_m)}/{len(all_jd_skills)}.")
    else:
        base_ratio = 0.55
        evidence.append("No taxonomy skills detected in posting (neutral baseline applied).")

    # Certification matching & symmetric equivalency bonus (up to +12 points)
    jd_certs = taxonomy.extract_certifications(full_jd)
    cand_certs = [taxonomy.normalize_certification(c) for c in profile.certifications if c.strip()]
    cert_bonus = 0.0
    matched_certs: list[str] = []
    for jc in jd_certs:
        if any(taxonomy.are_certs_equivalent(cc, jc) for cc in cand_certs):
            matched_certs.append(jc)
    if jd_certs and matched_certs:
        cert_bonus = min(12.0, 12.0 * (len(matched_certs) / len(jd_certs)))
        evidence.append(f"Certifications matched: {', '.join(matched_certs)}.")
    elif jd_certs:
        evidence.append(f"Requested certifications not on profile: {', '.join(jd_certs)}.")

    # Bonus skills the candidate brings beyond what was explicitly requested
    matched_names = {m.skill for m in matched_skills}
    bonus_skills = sorted(sk for sk in candidate_map if sk not in matched_names)[:10]

    # Must-have skill & keyword penalties (-10 each, capped downstream)
    penalties: list[tuple[float, str]] = []
    full_lower = full_jd.lower()
    for mh in sorted(must_have_skills):
        if mh not in all_jd_set and mh not in full_lower:
            penalties.append((10.0, f"Must-have skill absent from role: '{mh}' (-10.0)"))
    for kw in profile.must_have_keywords:
        kw_clean = kw.strip().lower()
        if kw_clean and kw_clean not in full_lower:
            penalties.append((10.0, f"Must-have keyword absent from role: '{kw.strip()}' (-10.0)"))

    raw_dim_score = max(0.0, min(100.0, round(base_ratio * 100.0 + cert_bonus, 2)))
    dim = DimensionScore(
        name="skills",
        score=raw_dim_score,
        weight=weight,
        weighted_contribution=round(raw_dim_score * weight, 2),
        evidence=evidence,
    )
    return dim, matched_skills, missing_skills, bonus_skills, penalties
