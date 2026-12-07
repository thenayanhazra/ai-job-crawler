"""Stage 1 deterministic multi-factor fitment scoring orchestrator."""

from __future__ import annotations

from ai_job_crawler.config import ScoringConfig, scoring_config_hash
from ai_job_crawler.models import CandidateProfile, FitmentResult, NormalizedJob, utc_now
from ai_job_crawler.profile.taxonomy import SkillTaxonomy
from ai_job_crawler.scoring.constraints import score_constraints_and_penalties
from ai_job_crawler.scoring.domain import score_domain_and_employer
from ai_job_crawler.scoring.rationale import build_rationale_summary
from ai_job_crawler.scoring.similarity import CorpusSimilarityIndex
from ai_job_crawler.scoring.skills import score_skills
from ai_job_crawler.scoring.title import score_title_and_seniority

_SOFT_PENALTY_CAP = 30.0
_DISQUALIFIED_SCORE_CAP = 25.0


class FitmentScorer:
    """Deterministic local fitment scorer across five explainable dimensions."""

    def __init__(
        self,
        scoring_config: ScoringConfig | None = None,
        taxonomy: SkillTaxonomy | None = None,
    ) -> None:
        self.config = scoring_config or ScoringConfig()
        self.taxonomy = taxonomy or SkillTaxonomy.default(
            custom_aliases=self.config.custom_aliases or None
        )
        self.config_hash = scoring_config_hash(self.config)

    def _score_with_index(
        self,
        job: NormalizedJob,
        profile: CandidateProfile,
        index: CorpusSimilarityIndex,
    ) -> FitmentResult:
        weights = self.config.weights
        skills_dim, matched_skills, missing_skills, bonus_skills, skill_penalties = score_skills(
            job, profile, self.taxonomy, weights.skills
        )
        title_dim = score_title_and_seniority(job, profile, self.taxonomy, weights.title)
        domain_dim = score_domain_and_employer(job, profile, weights.domain)
        sim_dim = index.score(job, profile, weights.similarity)
        constraints_dim, constraint_penalties, disq_reasons = score_constraints_and_penalties(
            job, profile, self.config, weights.constraints
        )

        dimensions = {
            "skills": skills_dim,
            "title": title_dim,
            "domain": domain_dim,
            "similarity": sim_dim,
            "constraints": constraints_dim,
        }

        weighted_raw = (
            skills_dim.score * weights.skills
            + title_dim.score * weights.title
            + domain_dim.score * weights.domain
            + sim_dim.score * weights.similarity
            + constraints_dim.score * weights.constraints
        )

        # Apply soft penalties (capped at -30.0) and must-have penalties
        all_penalties = constraint_penalties + skill_penalties
        total_penalty = min(_SOFT_PENALTY_CAP, sum(amount for amount, _ in all_penalties))
        penalties_applied = [reason for _, reason in all_penalties]

        adjusted = max(0.0, min(100.0, weighted_raw - total_penalty))
        disqualified = len(disq_reasons) > 0
        if disqualified:
            adjusted = min(adjusted, _DISQUALIFIED_SCORE_CAP)

        final_score = round(adjusted, 2)
        grade = self.config.grade_thresholds.grade_for(final_score, disqualified=disqualified)
        summary = build_rationale_summary(
            job,
            final_score=final_score,
            grade=grade,
            dimensions=dimensions,
            matched_skills=matched_skills,
            missing_skills=missing_skills,
            penalties_applied=penalties_applied,
            disqualified=disqualified,
            disqualification_reasons=disq_reasons,
        )

        return FitmentResult(
            job_id=job.id if job.id is not None else 0,
            profile_hash=profile.profile_hash or "unhashed",
            scoring_config_hash=self.config_hash,
            scored_at=utc_now(),
            deterministic_score=final_score,
            final_score=final_score,
            grade=grade,
            disqualified=disqualified,
            disqualification_reasons=disq_reasons,
            penalties_applied=penalties_applied,
            dimensions=dimensions,
            matched_skills=matched_skills,
            missing_skills=missing_skills,
            bonus_skills=bonus_skills,
            summary=summary,
            llm_analysis=None,
        )

    def score_job(
        self,
        job: NormalizedJob,
        profile: CandidateProfile,
        *,
        corpus_jobs: list[NormalizedJob] | None = None,
    ) -> FitmentResult:
        """Score a single job against a candidate profile."""
        corpus = corpus_jobs if corpus_jobs is not None else [job]
        index = CorpusSimilarityIndex(corpus)
        return self._score_with_index(job, profile, index)

    def score_jobs(
        self,
        jobs: list[NormalizedJob],
        profile: CandidateProfile,
    ) -> list[FitmentResult]:
        """Score a batch of jobs using a shared TF-IDF/BM25 corpus index."""
        if not jobs:
            return []
        index = CorpusSimilarityIndex(jobs)
        return [self._score_with_index(job, profile, index) for job in jobs]
