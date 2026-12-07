"""Integration tests for SQLite WAL JobRepository (3-stage dedup, provenance, caching, triage)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ai_job_crawler.crawler.normalizer import normalize_job
from ai_job_crawler.models import (
    CandidateProfile,
    CrawlRunSummary,
    FitGrade,
    FitmentResult,
    JobQueryFilter,
    JobStatus,
    RawJob,
    WorkMode,
)
from ai_job_crawler.storage import CURRENT_SCHEMA_VERSION, JobRepository


def _make_raw(
    source: str,
    url: str,
    title: str = "Principal AI Security Architect",
    company: str = "Anthropic",
    ext_id: str | None = "101",
    desc: str = "Build frontier AI security architecture with Python and Kubernetes.",
    work_mode: WorkMode = WorkMode.REMOTE,
) -> RawJob:
    return RawJob(
        source_name=source,
        source_type="greenhouse" if source == "anthropic" else "himalayas",
        external_id=ext_id,
        url=url,
        title=title,
        company=company,
        description_text=desc,
        work_mode=work_mode,
    )


def test_wal_mode_and_idempotent_migrations(tmp_path: Path) -> None:
    db_path = tmp_path / "jobs.db"
    with JobRepository(db_path) as repo:
        assert repo.schema_version == CURRENT_SCHEMA_VERSION
        mode = repo.connection.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

    # Re-opening runs migrations idempotently
    with JobRepository(db_path) as repo2:
        assert repo2.schema_version == CURRENT_SCHEMA_VERSION


def test_three_stage_dedup_and_multi_source_provenance(tmp_path: Path) -> None:
    db_path = tmp_path / "dedup.db"
    with JobRepository(db_path) as repo:
        run1 = repo.start_crawl_run(["anthropic", "himalayas"])
        j1 = normalize_job(
            _make_raw(
                "anthropic",
                "https://boards.greenhouse.io/anthropic/jobs/101?utm_source=x",
                ext_id="101",
            )
        )
        id1, outcome1 = repo.upsert_job(j1, run_id=run1)
        assert outcome1 == "new"
        assert repo.has_external_id("anthropic", "101") is True

        # Stage 1 dedup: same canonical URL with different tracking params
        j1_url_dup = normalize_job(
            _make_raw(
                "anthropic", "https://boards.greenhouse.io/anthropic/jobs/101?ref=hn", ext_id="999"
            )
        )
        id1_dup, outcome_url = repo.upsert_job(j1_url_dup, run_id=run1)
        assert id1_dup == id1
        assert outcome_url == "deduplicated"

        # Stage 2 dedup: same (source_name, external_id) with moved URL + updated title
        j1_ext_dup = normalize_job(
            _make_raw(
                "anthropic",
                "https://boards.greenhouse.io/anthropic/jobs/101-renamed",
                title="Principal AI Security Architect (Updated)",
                ext_id="101",
            )
        )
        id1_ext, outcome_ext = repo.upsert_job(j1_ext_dup, run_id=run1)
        assert id1_ext == id1
        assert outcome_ext == "updated"

        # Stage 3 dedup: cross-source repost (new URL & external_id, same content_hash)
        j2_repost = normalize_job(
            _make_raw(
                "himalayas",
                "https://himalayas.app/companies/anthropic/jobs/principal-ai-sec",
                title="Principal AI Security Architect (Updated)",
                ext_id="him-555",
            )
        )
        id2_repost, outcome_hash = repo.upsert_job(j2_repost, run_id=run1)
        assert id2_repost == id1
        assert outcome_hash == "deduplicated"

        sources = repo.get_job_sources(id1)
        assert sources == ["anthropic", "himalayas"]


def test_incremental_new_only_scoring_cache_triage_and_stats(tmp_path: Path) -> None:
    db_path = tmp_path / "workflow.db"
    with JobRepository(db_path) as repo:
        profile = CandidateProfile(name="Tester", profile_hash="prof-hash-1")
        repo.save_profile(profile)
        assert repo.get_profile("prof-hash-1") is not None

        run1 = repo.start_crawl_run(["anthropic"])
        id1, _ = repo.upsert_job(
            normalize_job(
                _make_raw(
                    "anthropic",
                    "https://example.com/1",
                    title="Role One",
                    ext_id="1",
                    desc="Desc one",
                )
            ),
            run_id=run1,
        )
        repo.finish_crawl_run(
            CrawlRunSummary(
                run_id=run1, sources=["anthropic"], jobs_fetched=1, jobs_new=1, status="completed"
            )
        )

        run2 = repo.start_crawl_run(["anthropic"])
        id2, _ = repo.upsert_job(
            normalize_job(
                _make_raw(
                    "anthropic",
                    "https://example.com/2",
                    title="Role Two",
                    ext_id="2",
                    desc="Desc two",
                )
            ),
            run_id=run2,
        )
        repo.finish_crawl_run(
            CrawlRunSummary(
                run_id=run2, sources=["anthropic"], jobs_fetched=1, jobs_new=1, status="completed"
            )
        )

        # Unscored detection and cache invalidation on new profile_hash
        unscored = repo.get_unscored_jobs("prof-hash-1", "cfg-1")
        assert [j.id for j in unscored] == [id1, id2]

        repo.save_fitments(
            [
                FitmentResult(
                    job_id=id1,
                    profile_hash="prof-hash-1",
                    scoring_config_hash="cfg-1",
                    deterministic_score=88.0,
                    final_score=88.0,
                    grade=FitGrade.A,
                ),
                FitmentResult(
                    job_id=id2,
                    profile_hash="prof-hash-1",
                    scoring_config_hash="cfg-1",
                    deterministic_score=70.0,
                    final_score=70.0,
                    grade=FitGrade.B,
                ),
            ]
        )
        assert repo.get_unscored_jobs("prof-hash-1", "cfg-1") == []
        assert len(repo.get_unscored_jobs("prof-hash-2", "cfg-1")) == 2

        # Incremental --new-only returns only run2 job
        new_items, new_total = repo.query_jobs(
            JobQueryFilter(new_only=True, profile_hash="prof-hash-1")
        )
        assert new_total == 1
        assert new_items[0].job.id == id2

        # Triage status + dismissed filtering + notification tracking
        updated = repo.update_job_status(id1, JobStatus.DISMISSED, notes="Not right now")
        assert updated.status == JobStatus.DISMISSED
        assert updated.notes == "Not right now"

        visible, total_visible = repo.query_jobs(JobQueryFilter(profile_hash="prof-hash-1"))
        assert total_visible == 1
        assert visible[0].job.id == id2

        all_items, total_all = repo.query_jobs(
            JobQueryFilter(profile_hash="prof-hash-1", include_dismissed=True)
        )
        assert total_all == 2
        assert all_items[0].job.id == id1  # sorted by final_score DESC

        # Notifications respect dismissed & notified_at dedup
        unnotified = repo.get_unnotified_jobs(FitGrade.B, profile_hash="prof-hash-1")
        assert [u.job.id for u in unnotified] == [id2]
        repo.mark_notified([id2])
        assert repo.get_unnotified_jobs(FitGrade.B, profile_hash="prof-hash-1") == []

        # Stats & HTTP cache
        stats = repo.get_stats(profile_hash="prof-hash-1")
        assert stats["total_jobs"] == 2
        assert stats["by_grade"]["A"] == 1
        assert stats["by_grade"]["B"] == 1
        assert stats["by_status"]["dismissed"] == 1

        repo.set_http_cache(
            "https://api.example.com/jobs",
            etag='"v1"',
            last_modified="Wed, 01 Jan 2026 00:00:00 GMT",
        )
        assert repo.get_http_cache("https://api.example.com/jobs") == (
            '"v1"',
            "Wed, 01 Jan 2026 00:00:00 GMT",
        )

        with pytest.raises(KeyError):
            repo.update_job_status(99999, JobStatus.SAVED)
