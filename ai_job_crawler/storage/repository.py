"""SQLite persistence repository with 3-stage deduplication, provenance, caching, and triage.

Imports only ``ai_job_crawler.models``, ``ai_job_crawler.storage.schema``, and
the Python standard library.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from ai_job_crawler.models import (
    CandidateProfile,
    CareerTrack,
    CrawlError,
    CrawlRunSummary,
    EmployerType,
    FitGrade,
    FitmentResult,
    JobQueryFilter,
    JobStatus,
    JobWithFitment,
    NormalizedJob,
    SeniorityLevel,
    WorkMode,
    utc_now,
)
from ai_job_crawler.storage.schema import apply_migrations, connect_sqlite

UpsertOutcome = Literal["new", "updated", "deduplicated"]


def _dt_to_iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def _iso_to_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _row_to_normalized_job(row: sqlite3.Row) -> NormalizedJob:
    tags = json.loads(row["tags_json"]) if row["tags_json"] else []
    return NormalizedJob(
        id=int(row["id"]),
        canonical_url=str(row["canonical_url"]),
        content_hash=str(row["content_hash"]),
        source_name=str(row["source_name"]),
        source_type=str(row["source_type"]),
        external_id=row["external_id"],
        company=str(row["company"]),
        title=str(row["title"]),
        location=str(row["location"] or ""),
        department=str(row["department"] or ""),
        work_mode=WorkMode(row["work_mode"] or "unknown"),
        inferred_seniority=SeniorityLevel(row["inferred_seniority"] or "unknown"),
        inferred_track=CareerTrack(row["inferred_track"] or "unknown"),
        inferred_employer_type=EmployerType(row["inferred_employer_type"] or "unknown"),
        min_years_required=row["min_years_required"],
        max_years_required=row["max_years_required"],
        salary_min=row["salary_min"],
        salary_max=row["salary_max"],
        salary_currency=row["salary_currency"],
        description_raw=str(row["description_raw"] or ""),
        description_text=str(row["description_text"] or ""),
        tags=tags if isinstance(tags, list) else [],
        posted_at=_iso_to_dt(row["posted_at"]),
        first_seen_at=_iso_to_dt(row["first_seen_at"]),
        last_seen_at=_iso_to_dt(row["last_seen_at"]),
        first_run_id=row["first_run_id"],
        last_run_id=row["last_run_id"],
        is_active=bool(row["is_active"]),
    )


def _row_to_crawl_run(row: sqlite3.Row) -> CrawlRunSummary:
    raw_sources = json.loads(row["sources_json"]) if row["sources_json"] else []
    raw_errors = json.loads(row["errors_json"]) if row["errors_json"] else []
    errors = [CrawlError.model_validate(item) for item in raw_errors]
    return CrawlRunSummary(
        run_id=int(row["run_id"]),
        started_at=_iso_to_dt(row["started_at"]) or utc_now(),
        finished_at=_iso_to_dt(row["finished_at"]),
        sources=[str(s) for s in raw_sources],
        jobs_fetched=int(row["jobs_fetched"]),
        jobs_new=int(row["jobs_new"]),
        jobs_updated=int(row["jobs_updated"]),
        jobs_deduplicated=int(row["jobs_deduplicated"]),
        errors=errors,
        status=row["status"],
    )


class JobRepository:
    """High-level persistence interface over the SQLite WAL database."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path) if str(db_path) != ":memory:" else Path(":memory:")
        self._raw_path = str(db_path)
        self._conn = connect_sqlite(db_path)
        self.schema_version = apply_migrations(self._conn)

    @property
    def connection(self) -> sqlite3.Connection:
        """Expose underlying SQLite connection for inspection or transactions."""
        return self._conn

    def close(self) -> None:
        """Close the SQLite database connection."""
        self._conn.close()

    def __enter__(self) -> JobRepository:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Profiles
    # ------------------------------------------------------------------
    def save_profile(self, profile: CandidateProfile) -> None:
        """Persist or refresh a candidate profile snapshot keyed by ``profile_hash``."""
        if not profile.profile_hash:
            raise ValueError("CandidateProfile must have a non-empty profile_hash before saving.")
        now = utc_now().isoformat()
        payload = profile.model_dump_json()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO profiles (profile_hash, name, profile_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(profile_hash) DO UPDATE SET
                    name = excluded.name,
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (profile.profile_hash, profile.name, payload, now, now),
            )

    def get_profile(self, profile_hash: str) -> CandidateProfile | None:
        """Load a stored candidate profile snapshot by ``profile_hash``."""
        row = self._conn.execute(
            "SELECT profile_json FROM profiles WHERE profile_hash = ?",
            (profile_hash,),
        ).fetchone()
        if row is None:
            return None
        return CandidateProfile.model_validate_json(row["profile_json"])

    def get_latest_profile(self) -> CandidateProfile | None:
        """Return the most recently saved candidate profile snapshot, if any."""
        row = self._conn.execute(
            "SELECT profile_json FROM profiles ORDER BY updated_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return CandidateProfile.model_validate_json(row["profile_json"])

    # ------------------------------------------------------------------
    # Crawl Runs
    # ------------------------------------------------------------------
    def start_crawl_run(self, sources: list[str]) -> int:
        """Insert a new ``running`` crawl run row and return its ``run_id``."""
        now = utc_now().isoformat()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO crawl_runs (started_at, sources_json, status)
                VALUES (?, ?, 'running')
                """,
                (now, json.dumps(list(sources))),
            )
            return int(cur.lastrowid)

    def finish_crawl_run(self, summary: CrawlRunSummary) -> None:
        """Update a crawl run record with final counts, errors, and status."""
        if summary.run_id is None:
            raise ValueError("CrawlRunSummary.run_id must be set to finish a crawl run.")
        finished = _dt_to_iso(summary.finished_at or utc_now())
        errors_json = json.dumps([e.model_dump(mode="json") for e in summary.errors])
        with self._conn:
            self._conn.execute(
                """
                UPDATE crawl_runs
                SET finished_at = ?,
                    sources_json = ?,
                    jobs_fetched = ?,
                    jobs_new = ?,
                    jobs_updated = ?,
                    jobs_deduplicated = ?,
                    errors_json = ?,
                    status = ?
                WHERE run_id = ?
                """,
                (
                    finished,
                    json.dumps(list(summary.sources)),
                    summary.jobs_fetched,
                    summary.jobs_new,
                    summary.jobs_updated,
                    summary.jobs_deduplicated,
                    errors_json,
                    summary.status,
                    summary.run_id,
                ),
            )

    def get_crawl_runs(self, limit: int = 20) -> list[CrawlRunSummary]:
        """Return recent crawl runs ordered newest-first."""
        rows = self._conn.execute(
            "SELECT * FROM crawl_runs ORDER BY run_id DESC LIMIT ?",
            (max(1, limit),),
        ).fetchall()
        return [_row_to_crawl_run(r) for r in rows]

    def get_latest_crawl_run(self) -> CrawlRunSummary | None:
        """Return the most recent crawl run summary, or ``None`` if none exist."""
        runs = self.get_crawl_runs(limit=1)
        return runs[0] if runs else None

    # ------------------------------------------------------------------
    # Jobs & 3-Stage Deduplication
    # ------------------------------------------------------------------
    def _find_existing_job_row(self, job: NormalizedJob) -> sqlite3.Row | None:
        """Locate an existing job via 3-stage dedup: URL -> (source, ext_id) -> content_hash."""
        # Stage 1: canonical URL match in jobs or source_url in job_sources
        row = self._conn.execute(
            "SELECT * FROM jobs WHERE canonical_url = ?",
            (job.canonical_url,),
        ).fetchone()
        if row is not None:
            return row

        row = self._conn.execute(
            """
            SELECT j.* FROM jobs j
            JOIN job_sources js ON js.job_id = j.id
            WHERE js.source_url = ?
            LIMIT 1
            """,
            (job.canonical_url,),
        ).fetchone()
        if row is not None:
            return row

        # Stage 2: (source_name, external_id) match when external_id is present
        if job.external_id:
            row = self._conn.execute(
                """
                SELECT j.* FROM jobs j
                JOIN job_sources js ON js.job_id = j.id
                WHERE js.source_name = ? AND js.external_id = ?
                LIMIT 1
                """,
                (job.source_name, job.external_id),
            ).fetchone()
            if row is not None:
                return row

            row = self._conn.execute(
                "SELECT * FROM jobs WHERE source_name = ? AND external_id = ? LIMIT 1",
                (job.source_name, job.external_id),
            ).fetchone()
            if row is not None:
                return row

        # Stage 3: normalised content_hash match (cross-source reposts)
        if job.content_hash:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE content_hash = ? LIMIT 1",
                (job.content_hash,),
            ).fetchone()
            if row is not None:
                return row

        return None

    def upsert_job(
        self,
        job: NormalizedJob,
        run_id: int | None = None,
    ) -> tuple[int, UpsertOutcome]:
        """Insert or deduplicate/update a normalised job and record its source provenance."""
        now_iso = _dt_to_iso(utc_now())
        assert now_iso is not None

        with self._conn:
            existing = self._find_existing_job_row(job)
            if existing is None:
                first_seen = _dt_to_iso(job.first_seen_at) or now_iso
                last_seen = _dt_to_iso(job.last_seen_at) or now_iso
                cur = self._conn.execute(
                    """
                    INSERT INTO jobs (
                        canonical_url, content_hash, source_name, source_type, external_id,
                        company, title, location, department, work_mode,
                        inferred_seniority, inferred_track, inferred_employer_type,
                        min_years_required, max_years_required,
                        salary_min, salary_max, salary_currency,
                        description_raw, description_text, tags_json,
                        posted_at, first_seen_at, last_seen_at,
                        first_run_id, last_run_id, is_active
                    ) VALUES (
                        ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?,
                        ?, ?, ?,
                        ?, ?,
                        ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?,
                        ?, ?, ?
                    )
                    """,
                    (
                        job.canonical_url,
                        job.content_hash,
                        job.source_name,
                        job.source_type,
                        job.external_id,
                        job.company,
                        job.title,
                        job.location,
                        job.department,
                        job.work_mode.value,
                        job.inferred_seniority.value,
                        job.inferred_track.value,
                        job.inferred_employer_type.value,
                        job.min_years_required,
                        job.max_years_required,
                        job.salary_min,
                        job.salary_max,
                        job.salary_currency,
                        job.description_raw,
                        job.description_text,
                        json.dumps(list(job.tags)),
                        _dt_to_iso(job.posted_at),
                        first_seen,
                        last_seen,
                        run_id if run_id is not None else job.first_run_id,
                        run_id if run_id is not None else job.last_run_id,
                        1 if job.is_active else 0,
                    ),
                )
                job_id = int(cur.lastrowid)
                self._conn.execute(
                    """
                    INSERT INTO job_sources (
                        job_id, source_name, source_type, external_id,
                        source_url, first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        job.source_name,
                        job.source_type,
                        job.external_id,
                        job.canonical_url,
                        first_seen,
                        last_seen,
                    ),
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO job_status (job_id, status, notes, updated_at)
                    VALUES (?, 'new', '', ?)
                    """,
                    (job_id, now_iso),
                )
                return job_id, "new"

            # Existing job found: record provenance and detect substantive updates.
            job_id = int(existing["id"])
            self._conn.execute(
                """
                INSERT INTO job_sources (
                    job_id, source_name, source_type, external_id,
                    source_url, first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, source_name) DO UPDATE SET
                    external_id = COALESCE(excluded.external_id, job_sources.external_id),
                    source_url = excluded.source_url,
                    last_seen_at = excluded.last_seen_at
                """,
                (
                    job_id,
                    job.source_name,
                    job.source_type,
                    job.external_id,
                    job.canonical_url,
                    now_iso,
                    now_iso,
                ),
            )

            # Determine whether the incoming payload materially enriches or updates the record.
            existing_desc = str(existing["description_text"] or "")
            new_desc = job.description_text or ""
            same_source = str(existing["source_name"]) == job.source_name

            merged_desc_text = existing_desc
            merged_desc_raw = str(existing["description_raw"] or "")
            changed = False

            if same_source and job.content_hash != str(existing["content_hash"]):
                merged_desc_text = new_desc or existing_desc
                merged_desc_raw = job.description_raw or merged_desc_raw
                changed = True
            elif len(new_desc) > len(existing_desc) + 20:
                merged_desc_text = new_desc
                merged_desc_raw = job.description_raw or merged_desc_raw
                changed = True

            merged_title = (
                job.title
                if (same_source and job.title and job.title != existing["title"])
                else str(existing["title"])
            )
            if merged_title != str(existing["title"]):
                changed = True

            merged_location = (
                job.location
                if (
                    job.location
                    and (
                        not existing["location"]
                        or (same_source and job.location != existing["location"])
                    )
                )
                else str(existing["location"] or "")
            )
            if merged_location != str(existing["location"] or ""):
                changed = True

            merged_dept = (
                job.department
                if (job.department and not existing["department"])
                else str(existing["department"] or "")
            )
            merged_work_mode = (
                job.work_mode.value
                if (
                    job.work_mode != WorkMode.UNKNOWN
                    and (
                        existing["work_mode"] == "unknown"
                        or (same_source and job.work_mode.value != existing["work_mode"])
                    )
                )
                else str(existing["work_mode"] or "unknown")
            )
            if merged_work_mode != str(existing["work_mode"] or "unknown"):
                changed = True

            merged_sal_min = (
                job.salary_min
                if (
                    job.salary_min is not None
                    and (
                        existing["salary_min"] is None
                        or (same_source and job.salary_min != existing["salary_min"])
                    )
                )
                else existing["salary_min"]
            )
            merged_sal_max = (
                job.salary_max
                if (
                    job.salary_max is not None
                    and (
                        existing["salary_max"] is None
                        or (same_source and job.salary_max != existing["salary_max"])
                    )
                )
                else existing["salary_max"]
            )
            merged_sal_curr = (
                job.salary_currency
                if (job.salary_currency and (existing["salary_currency"] is None or same_source))
                else existing["salary_currency"]
            )
            if (merged_sal_min, merged_sal_max) != (existing["salary_min"], existing["salary_max"]):
                changed = True

            existing_tags = json.loads(existing["tags_json"]) if existing["tags_json"] else []
            merged_tags = sorted({*(str(t) for t in existing_tags), *(str(t) for t in job.tags)})

            merged_seniority = (
                job.inferred_seniority.value
                if (
                    existing["inferred_seniority"] == "unknown"
                    and job.inferred_seniority != SeniorityLevel.UNKNOWN
                )
                else str(existing["inferred_seniority"] or "unknown")
            )
            merged_track = (
                job.inferred_track.value
                if (
                    existing["inferred_track"] == "unknown"
                    and job.inferred_track != CareerTrack.UNKNOWN
                )
                else str(existing["inferred_track"] or "unknown")
            )
            merged_employer = (
                job.inferred_employer_type.value
                if (
                    existing["inferred_employer_type"] == "unknown"
                    and job.inferred_employer_type != EmployerType.UNKNOWN
                )
                else str(existing["inferred_employer_type"] or "unknown")
            )
            merged_min_yrs = (
                existing["min_years_required"]
                if existing["min_years_required"] is not None
                else job.min_years_required
            )
            merged_max_yrs = (
                existing["max_years_required"]
                if existing["max_years_required"] is not None
                else job.max_years_required
            )
            merged_content_hash = (
                job.content_hash if (same_source and changed) else str(existing["content_hash"])
            )

            self._conn.execute(
                """
                UPDATE jobs SET
                    content_hash = ?,
                    title = ?,
                    location = ?,
                    department = ?,
                    work_mode = ?,
                    inferred_seniority = ?,
                    inferred_track = ?,
                    inferred_employer_type = ?,
                    min_years_required = ?,
                    max_years_required = ?,
                    salary_min = ?,
                    salary_max = ?,
                    salary_currency = ?,
                    description_raw = ?,
                    description_text = ?,
                    tags_json = ?,
                    last_seen_at = ?,
                    last_run_id = COALESCE(?, last_run_id),
                    is_active = 1
                WHERE id = ?
                """,
                (
                    merged_content_hash,
                    merged_title,
                    merged_location,
                    merged_dept,
                    merged_work_mode,
                    merged_seniority,
                    merged_track,
                    merged_employer,
                    merged_min_yrs,
                    merged_max_yrs,
                    merged_sal_min,
                    merged_sal_max,
                    merged_sal_curr,
                    merged_desc_raw,
                    merged_desc_text,
                    json.dumps(merged_tags),
                    now_iso,
                    run_id,
                    job_id,
                ),
            )
            return job_id, ("updated" if changed else "deduplicated")

    def has_external_id(self, source_name: str, external_id: str) -> bool:
        """Return ``True`` if a job with ``(source_name, external_id)`` is already stored."""
        row = self._conn.execute(
            """
            SELECT 1 FROM job_sources
            WHERE source_name = ? AND external_id = ?
            LIMIT 1
            """,
            (source_name, external_id),
        ).fetchone()
        return row is not None

    def get_job(self, job_id: int) -> NormalizedJob | None:
        """Fetch a single normalised job by primary key."""
        row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row_to_normalized_job(row) if row is not None else None

    def get_all_jobs(self, *, active_only: bool = True) -> list[NormalizedJob]:
        """Return all stored normalised jobs."""
        sql = "SELECT * FROM jobs"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY id ASC"
        rows = self._conn.execute(sql).fetchall()
        return [_row_to_normalized_job(r) for r in rows]

    def get_job_sources(self, job_id: int) -> list[str]:
        """Return deduplicated source names associated with a job."""
        rows = self._conn.execute(
            "SELECT source_name FROM job_sources "
            "WHERE job_id = ? ORDER BY first_seen_at ASC, source_name ASC",
            (job_id,),
        ).fetchall()
        return [str(r["source_name"]) for r in rows]

    # ------------------------------------------------------------------
    # Fitment Score Cache
    # ------------------------------------------------------------------
    def save_fitment(self, result: FitmentResult) -> None:
        """Insert or update cached fitment for ``(job_id, profile_hash, config_hash)``."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO fitment_scores (
                    job_id, profile_hash, scoring_config_hash, scored_at,
                    deterministic_score, final_score, grade, disqualified, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, profile_hash, scoring_config_hash) DO UPDATE SET
                    scored_at = excluded.scored_at,
                    deterministic_score = excluded.deterministic_score,
                    final_score = excluded.final_score,
                    grade = excluded.grade,
                    disqualified = excluded.disqualified,
                    result_json = excluded.result_json
                """,
                (
                    result.job_id,
                    result.profile_hash,
                    result.scoring_config_hash,
                    _dt_to_iso(result.scored_at) or utc_now().isoformat(),
                    result.deterministic_score,
                    result.final_score,
                    result.grade.value,
                    1 if result.disqualified else 0,
                    result.model_dump_json(),
                ),
            )

    def save_fitments(self, results: list[FitmentResult]) -> None:
        """Persist a batch of fitment results in a single transaction."""
        if not results:
            return
        with self._conn:
            self._conn.executemany(
                """
                INSERT INTO fitment_scores (
                    job_id, profile_hash, scoring_config_hash, scored_at,
                    deterministic_score, final_score, grade, disqualified, result_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id, profile_hash, scoring_config_hash) DO UPDATE SET
                    scored_at = excluded.scored_at,
                    deterministic_score = excluded.deterministic_score,
                    final_score = excluded.final_score,
                    grade = excluded.grade,
                    disqualified = excluded.disqualified,
                    result_json = excluded.result_json
                """,
                [
                    (
                        r.job_id,
                        r.profile_hash,
                        r.scoring_config_hash,
                        _dt_to_iso(r.scored_at) or utc_now().isoformat(),
                        r.deterministic_score,
                        r.final_score,
                        r.grade.value,
                        1 if r.disqualified else 0,
                        r.model_dump_json(),
                    )
                    for r in results
                ],
            )

    def get_fitment(
        self,
        job_id: int,
        profile_hash: str | None = None,
        scoring_config_hash: str | None = None,
    ) -> FitmentResult | None:
        """Fetch the cached fitment score for a job (latest match if hashes are omitted)."""
        clauses = ["job_id = ?"]
        params: list[Any] = [job_id]
        if profile_hash is not None:
            clauses.append("profile_hash = ?")
            params.append(profile_hash)
        if scoring_config_hash is not None:
            clauses.append("scoring_config_hash = ?")
            params.append(scoring_config_hash)
        sql = (
            "SELECT result_json FROM fitment_scores "
            f"WHERE {' AND '.join(clauses)} ORDER BY scored_at DESC LIMIT 1"
        )
        row = self._conn.execute(sql, params).fetchone()
        if row is None:
            return None
        return FitmentResult.model_validate_json(row["result_json"])

    def get_unscored_jobs(
        self,
        profile_hash: str,
        scoring_config_hash: str,
        *,
        rescore: bool = False,
    ) -> list[NormalizedJob]:
        """Return active jobs lacking a cached score for ``(profile_hash, scoring_config_hash)``."""
        if rescore:
            return self.get_all_jobs(active_only=True)
        rows = self._conn.execute(
            """
            SELECT j.* FROM jobs j
            WHERE j.is_active = 1
              AND NOT EXISTS (
                  SELECT 1 FROM fitment_scores fs
                  WHERE fs.job_id = j.id
                    AND fs.profile_hash = ?
                    AND fs.scoring_config_hash = ?
              )
            ORDER BY j.id ASC
            """,
            (profile_hash, scoring_config_hash),
        ).fetchall()
        return [_row_to_normalized_job(r) for r in rows]

    # ------------------------------------------------------------------
    # Triage Status & Notification Tracking
    # ------------------------------------------------------------------
    def update_job_status(
        self,
        job_id: int,
        status: JobStatus,
        notes: str | None = None,
        *,
        profile_hash: str | None = None,
    ) -> JobWithFitment:
        """Update candidate triage status and optional notes for a stored job."""
        existing_job = self.get_job(job_id)
        if existing_job is None:
            raise KeyError(f"Job ID {job_id} not found.")
        now_iso = utc_now().isoformat()
        with self._conn:
            row = self._conn.execute(
                "SELECT notes, notified_at FROM job_status WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            existing_notes = str(row["notes"]) if row is not None else ""
            existing_notified = row["notified_at"] if row is not None else None
            final_notes = existing_notes if notes is None else notes
            self._conn.execute(
                """
                INSERT INTO job_status (job_id, status, notes, updated_at, notified_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    status = excluded.status,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (job_id, status.value, final_notes, now_iso, existing_notified),
            )
        result = self.get_job_with_fitment(job_id, profile_hash=profile_hash)
        assert result is not None
        return result

    def mark_notified(
        self,
        job_ids: list[int],
        notified_at: datetime | None = None,
    ) -> None:
        """Record notification timestamp for a batch of job IDs to prevent duplicate alerts."""
        if not job_ids:
            return
        ts = _dt_to_iso(notified_at or utc_now())
        assert ts is not None
        with self._conn:
            for job_id in job_ids:
                self._conn.execute(
                    """
                    INSERT INTO job_status (job_id, status, notes, updated_at, notified_at)
                    VALUES (?, 'new', '', ?, ?)
                    ON CONFLICT(job_id) DO UPDATE SET
                        notified_at = excluded.notified_at
                    """,
                    (job_id, ts, ts),
                )

    # ------------------------------------------------------------------
    # Composite Queries & Statistics
    # ------------------------------------------------------------------
    def _latest_fitment_cte(self, profile_hash: str | None) -> tuple[str, list[Any]]:
        if profile_hash:
            cte = """
                WITH latest_fitment AS (
                    SELECT fs.*
                    FROM fitment_scores fs
                    JOIN (
                        SELECT job_id, MAX(scored_at) AS max_scored
                        FROM fitment_scores
                        WHERE profile_hash = ?
                        GROUP BY job_id
                    ) m ON fs.job_id = m.job_id AND fs.scored_at = m.max_scored
                    WHERE fs.profile_hash = ?
                )
            """
            return cte, [profile_hash, profile_hash]
        cte = """
            WITH latest_fitment AS (
                SELECT fs.*
                FROM fitment_scores fs
                JOIN (
                    SELECT job_id, MAX(scored_at) AS max_scored
                    FROM fitment_scores
                    GROUP BY job_id
                ) m ON fs.job_id = m.job_id AND fs.scored_at = m.max_scored
            )
        """
        return cte, []

    def get_job_with_fitment(
        self,
        job_id: int,
        profile_hash: str | None = None,
    ) -> JobWithFitment | None:
        """Return a composite ``JobWithFitment`` view for a single job ID."""
        job = self.get_job(job_id)
        if job is None:
            return None
        fitment = self.get_fitment(job_id, profile_hash=profile_hash)
        status_row = self._conn.execute(
            "SELECT status, notes, notified_at FROM job_status WHERE job_id = ?",
            (job_id,),
        ).fetchone()
        status = JobStatus(status_row["status"]) if status_row is not None else JobStatus.NEW
        notes = str(status_row["notes"]) if status_row is not None else ""
        notified_at = _iso_to_dt(status_row["notified_at"]) if status_row is not None else None
        sources = self.get_job_sources(job_id) or [job.source_name]
        return JobWithFitment(
            job=job,
            fitment=fitment,
            status=status,
            notes=notes,
            sources=sources,
            notified_at=notified_at,
        )

    def query_jobs(
        self,
        flt: JobQueryFilter | None = None,
    ) -> tuple[list[JobWithFitment], int]:
        """Query stored jobs with fitment scores, provenance, filtering, and pagination."""
        flt = flt or JobQueryFilter()
        cte, params = self._latest_fitment_cte(flt.profile_hash)

        where_clauses: list[str] = ["j.is_active = 1"]
        where_params: list[Any] = []

        if flt.min_score is not None:
            where_clauses.append("lf.final_score >= ?")
            where_params.append(flt.min_score)

        if flt.grades:
            placeholders = ", ".join("?" for _ in flt.grades)
            where_clauses.append(f"lf.grade IN ({placeholders})")
            where_params.extend(g.value for g in flt.grades)

        if flt.statuses:
            placeholders = ", ".join("?" for _ in flt.statuses)
            where_clauses.append(f"COALESCE(st.status, 'new') IN ({placeholders})")
            where_params.extend(s.value for s in flt.statuses)
        elif not flt.include_dismissed:
            where_clauses.append("COALESCE(st.status, 'new') != 'dismissed'")

        if flt.work_modes:
            placeholders = ", ".join("?" for _ in flt.work_modes)
            where_clauses.append(f"j.work_mode IN ({placeholders})")
            where_params.extend(m.value for m in flt.work_modes)

        if flt.source_name:
            where_clauses.append(
                "(LOWER(j.source_name) = LOWER(?) OR EXISTS ("
                "SELECT 1 FROM job_sources js "
                "WHERE js.job_id = j.id AND LOWER(js.source_name) = LOWER(?)))"
            )
            where_params.extend([flt.source_name, flt.source_name])

        if flt.query and flt.query.strip():
            needle = f"%{flt.query.strip().lower()}%"
            where_clauses.append(
                "(LOWER(j.title) LIKE ? OR LOWER(j.company) LIKE ? "
                "OR LOWER(j.location) LIKE ? OR LOWER(j.description_text) LIKE ? "
                "OR LOWER(j.tags_json) LIKE ?)"
            )
            where_params.extend([needle, needle, needle, needle, needle])

        if flt.new_only:
            latest_run = self.get_latest_crawl_run()
            if latest_run is not None and latest_run.run_id is not None:
                where_clauses.append("j.first_run_id = ?")
                where_params.append(latest_run.run_id)
            else:
                # No recorded crawl run yet: treat all active jobs with 'new' status as new
                where_clauses.append("COALESCE(st.status, 'new') = 'new'")

        base_from = """
            FROM jobs j
            LEFT JOIN latest_fitment lf ON lf.job_id = j.id
            LEFT JOIN job_status st ON st.job_id = j.id
        """
        where_sql = " WHERE " + " AND ".join(where_clauses)

        count_row = self._conn.execute(
            f"{cte} SELECT COUNT(DISTINCT j.id) AS cnt {base_from} {where_sql}",
            params + where_params,
        ).fetchone()
        total = int(count_row["cnt"]) if count_row is not None else 0

        select_sql = f"""
            {cte}
            SELECT
                j.*,
                lf.result_json AS fitment_json,
                COALESCE(st.status, 'new') AS triage_status,
                COALESCE(st.notes, '') AS triage_notes,
                st.notified_at AS triage_notified_at
            {base_from}
            {where_sql}
            GROUP BY j.id
            ORDER BY
                CASE WHEN lf.final_score IS NULL THEN 1 ELSE 0 END ASC,
                lf.final_score DESC,
                j.last_seen_at DESC,
                j.id DESC
            LIMIT ? OFFSET ?
        """
        rows = self._conn.execute(
            select_sql,
            params + where_params + [flt.limit, flt.offset],
        ).fetchall()

        job_ids = [int(r["id"]) for r in rows]
        sources_map: dict[int, list[str]] = {}
        if job_ids:
            placeholders = ", ".join("?" for _ in job_ids)
            src_rows = self._conn.execute(
                f"SELECT job_id, source_name FROM job_sources WHERE job_id IN ({placeholders}) "
                "ORDER BY first_seen_at ASC, source_name ASC",
                job_ids,
            ).fetchall()
            for sr in src_rows:
                sources_map.setdefault(int(sr["job_id"]), []).append(str(sr["source_name"]))

        items: list[JobWithFitment] = []
        for row in rows:
            job = _row_to_normalized_job(row)
            fitment = (
                FitmentResult.model_validate_json(row["fitment_json"])
                if row["fitment_json"]
                else None
            )
            assert job.id is not None
            items.append(
                JobWithFitment(
                    job=job,
                    fitment=fitment,
                    status=JobStatus(row["triage_status"]),
                    notes=str(row["triage_notes"] or ""),
                    sources=sources_map.get(job.id, [job.source_name]),
                    notified_at=_iso_to_dt(row["triage_notified_at"]),
                )
            )

        return items, total

    def get_unnotified_jobs(
        self,
        min_grade: FitGrade,
        profile_hash: str | None = None,
        *,
        new_only: bool = False,
        limit: int = 10,
    ) -> list[JobWithFitment]:
        """Return scored, unnotified, non-dismissed jobs meeting ``min_grade``."""
        allowed_grades = [g for g in FitGrade if g.meets_minimum(min_grade)]
        items, _ = self.query_jobs(
            JobQueryFilter(
                grades=allowed_grades,
                new_only=new_only,
                profile_hash=profile_hash,
                include_dismissed=False,
                limit=max(limit * 5, 100),
            )
        )
        unnotified = [item for item in items if item.notified_at is None]
        return unnotified[:limit]

    def get_stats(self, profile_hash: str | None = None) -> dict[str, Any]:
        """Return repository summary statistics matching ``/api/stats`` and ``status`` CLI."""
        total_row = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM jobs WHERE is_active = 1"
        ).fetchone()
        total_jobs = int(total_row["cnt"]) if total_row is not None else 0

        cte, params = self._latest_fitment_cte(profile_hash)
        grade_rows = self._conn.execute(
            f"""
            {cte}
            SELECT COALESCE(lf.grade, 'unscored') AS grade, COUNT(DISTINCT j.id) AS cnt
            FROM jobs j
            LEFT JOIN latest_fitment lf ON lf.job_id = j.id
            WHERE j.is_active = 1
            GROUP BY COALESCE(lf.grade, 'unscored')
            """,
            params,
        ).fetchall()
        by_grade: dict[str, int] = {"A": 0, "B": 0, "C": 0, "D": 0}
        for r in grade_rows:
            key = str(r["grade"])
            by_grade[key] = int(r["cnt"])

        status_rows = self._conn.execute(
            """
            SELECT COALESCE(st.status, 'new') AS status, COUNT(*) AS cnt
            FROM jobs j
            LEFT JOIN job_status st ON st.job_id = j.id
            WHERE j.is_active = 1
            GROUP BY COALESCE(st.status, 'new')
            """
        ).fetchall()
        by_status: dict[str, int] = {s.value: 0 for s in JobStatus}
        for r in status_rows:
            by_status[str(r["status"])] = int(r["cnt"])

        source_rows = self._conn.execute(
            """
            SELECT js.source_name AS source_name, COUNT(DISTINCT js.job_id) AS cnt
            FROM job_sources js
            JOIN jobs j ON j.id = js.job_id
            WHERE j.is_active = 1
            GROUP BY js.source_name
            ORDER BY cnt DESC, js.source_name ASC
            """
        ).fetchall()
        by_source: dict[str, int] = {str(r["source_name"]): int(r["cnt"]) for r in source_rows}

        last_run = self.get_latest_crawl_run()
        return {
            "total_jobs": total_jobs,
            "by_grade": by_grade,
            "by_status": by_status,
            "by_source": by_source,
            "last_run": last_run.model_dump(mode="json") if last_run is not None else None,
        }

    # ------------------------------------------------------------------
    # HTTP ETag / Last-Modified Cache
    # ------------------------------------------------------------------
    def get_http_cache(self, url: str) -> tuple[str | None, str | None]:
        """Return cached ``(etag, last_modified)`` headers for a URL."""
        row = self._conn.execute(
            "SELECT etag, last_modified FROM http_cache WHERE url = ?",
            (url,),
        ).fetchone()
        if row is None:
            return None, None
        return row["etag"], row["last_modified"]

    def set_http_cache(
        self,
        url: str,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> None:
        """Persist HTTP validator headers for conditional ``If-None-Match`` requests."""
        if not etag and not last_modified:
            return
        now_iso = utc_now().isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO http_cache (url, etag, last_modified, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    etag = COALESCE(excluded.etag, http_cache.etag),
                    last_modified = COALESCE(excluded.last_modified, http_cache.last_modified),
                    updated_at = excluded.updated_at
                """,
                (url, etag, last_modified, now_iso),
            )
