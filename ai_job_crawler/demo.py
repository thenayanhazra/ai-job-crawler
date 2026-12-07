"""Zero-network, zero-API-key end-to-end demo pipeline using bundled fixtures."""

from __future__ import annotations

import importlib.resources
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_job_crawler.config import ScoringConfig
from ai_job_crawler.crawler.normalizer import JobNormaliser
from ai_job_crawler.models import (
    CandidateProfile,
    CrawlRunSummary,
    JobQueryFilter,
    JobWithFitment,
    RawJob,
    utc_now,
)
from ai_job_crawler.profile.extractor import compute_profile_hash
from ai_job_crawler.reporting import export_jobs
from ai_job_crawler.scoring import FitmentScorer
from ai_job_crawler.storage import JobRepository


@dataclass
class DemoRunResult:
    """Artefacts and summary produced by :func:`run_demo`."""

    out_dir: Path
    db_path: Path
    profile: CandidateProfile
    summary: CrawlRunSummary
    items: list[JobWithFitment]
    exported_files: dict[str, Path]


def _load_demo_fixtures() -> dict[str, Any]:
    try:
        res = importlib.resources.files("ai_job_crawler").joinpath("data", "demo_fixtures.json")
        raw = res.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, TypeError):
        fallback = Path(__file__).resolve().parent / "data" / "demo_fixtures.json"
        raw = fallback.read_text(encoding="utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Bundled demo_fixtures.json must contain a JSON object.")
    return data


def run_demo(out_dir: str | Path = Path("./demo-output")) -> DemoRunResult:
    """Execute the full offline pipeline (normalise -> dedup SQLite -> score -> export)."""
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True)
    db_path = dest / "demo_jobs.db"
    if db_path.exists():
        db_path.unlink()

    fixtures = _load_demo_fixtures()
    profile = CandidateProfile.model_validate(fixtures["profile"])
    profile = profile.model_copy(update={"profile_hash": compute_profile_hash(profile)})

    raw_jobs = [RawJob.model_validate(entry) for entry in fixtures["jobs"]]
    sources = sorted({j.source_name for j in raw_jobs})
    normaliser = JobNormaliser()

    with JobRepository(db_path) as repo:
        repo.save_profile(profile)
        run_id = repo.start_crawl_run(sources)
        summary = CrawlRunSummary(
            run_id=run_id,
            started_at=utc_now(),
            sources=sources,
            status="running",
        )
        for raw in raw_jobs:
            summary.jobs_fetched += 1
            norm = normaliser.normalize(raw)
            _, outcome = repo.upsert_job(norm, run_id=run_id)
            if outcome == "new":
                summary.jobs_new += 1
            elif outcome == "updated":
                summary.jobs_updated += 1
            else:
                summary.jobs_deduplicated += 1

        summary.finished_at = utc_now()
        summary.status = "completed"
        repo.finish_crawl_run(summary)

        scorer = FitmentScorer(ScoringConfig())
        stored_jobs = repo.get_all_jobs(active_only=True)
        fitments = scorer.score_jobs(stored_jobs, profile)
        repo.save_fitments(fitments)

        items, _ = repo.query_jobs(
            JobQueryFilter(
                profile_hash=profile.profile_hash,
                include_dismissed=True,
                limit=200,
            )
        )

    exported_files = {
        "html": export_jobs(items, "html", dest / "report.html", profile=profile),
        "md": export_jobs(items, "md", dest / "digest.md", profile=profile),
        "json": export_jobs(items, "json", dest / "jobs.json", profile=profile),
        "csv": export_jobs(items, "csv", dest / "jobs.csv", profile=profile),
    }

    return DemoRunResult(
        out_dir=dest,
        db_path=db_path,
        profile=profile,
        summary=summary,
        items=items,
        exported_files=exported_files,
    )
