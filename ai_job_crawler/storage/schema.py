"""SQLite WAL schema definitions and forward-only migration runner.

Imports only the Python standard library to keep the module dependency graph
strictly acyclic.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

CURRENT_SCHEMA_VERSION: int = 1

_MIGRATION_V1_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS schema_migrations (
        version INTEGER PRIMARY KEY,
        applied_at TEXT NOT NULL,
        description TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS profiles (
        profile_hash TEXT PRIMARY KEY,
        name TEXT NOT NULL DEFAULT 'Candidate',
        profile_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS crawl_runs (
        run_id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL,
        finished_at TEXT,
        sources_json TEXT NOT NULL DEFAULT '[]',
        jobs_fetched INTEGER NOT NULL DEFAULT 0,
        jobs_new INTEGER NOT NULL DEFAULT 0,
        jobs_updated INTEGER NOT NULL DEFAULT 0,
        jobs_deduplicated INTEGER NOT NULL DEFAULT 0,
        errors_json TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'running'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        canonical_url TEXT NOT NULL UNIQUE,
        content_hash TEXT NOT NULL,
        source_name TEXT NOT NULL,
        source_type TEXT NOT NULL,
        external_id TEXT,
        company TEXT NOT NULL,
        title TEXT NOT NULL,
        location TEXT NOT NULL DEFAULT '',
        department TEXT NOT NULL DEFAULT '',
        work_mode TEXT NOT NULL DEFAULT 'unknown',
        inferred_seniority TEXT NOT NULL DEFAULT 'unknown',
        inferred_track TEXT NOT NULL DEFAULT 'unknown',
        inferred_employer_type TEXT NOT NULL DEFAULT 'unknown',
        min_years_required INTEGER,
        max_years_required INTEGER,
        salary_min INTEGER,
        salary_max INTEGER,
        salary_currency TEXT,
        description_raw TEXT NOT NULL DEFAULT '',
        description_text TEXT NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL DEFAULT '[]',
        posted_at TEXT,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        first_run_id INTEGER REFERENCES crawl_runs(run_id) ON DELETE SET NULL,
        last_run_id INTEGER REFERENCES crawl_runs(run_id) ON DELETE SET NULL,
        is_active INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_sources (
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        source_name TEXT NOT NULL,
        source_type TEXT NOT NULL,
        external_id TEXT,
        source_url TEXT NOT NULL,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        PRIMARY KEY (job_id, source_name)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS fitment_scores (
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        profile_hash TEXT NOT NULL,
        scoring_config_hash TEXT NOT NULL,
        scored_at TEXT NOT NULL,
        deterministic_score REAL NOT NULL,
        final_score REAL NOT NULL,
        grade TEXT NOT NULL,
        disqualified INTEGER NOT NULL DEFAULT 0,
        result_json TEXT NOT NULL,
        PRIMARY KEY (job_id, profile_hash, scoring_config_hash)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_status (
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'new',
        notes TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        notified_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS http_cache (
        url TEXT PRIMARY KEY,
        etag TEXT,
        last_modified TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_jobs_content_hash ON jobs(content_hash)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_first_run ON jobs(first_run_id)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_last_run ON jobs(last_run_id)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_work_mode ON jobs(work_mode)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_source_ext ON jobs(source_name, external_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_sources_ext ON job_sources(source_name, external_id)",
    "CREATE INDEX IF NOT EXISTS idx_job_sources_url ON job_sources(source_url)",
    "CREATE INDEX IF NOT EXISTS idx_fitment_profile_score "
    "ON fitment_scores(profile_hash, final_score DESC)",
    "CREATE INDEX IF NOT EXISTS idx_job_status_status ON job_status(status)",
)

MIGRATIONS: tuple[tuple[int, str, tuple[str, ...]], ...] = (
    (
        1,
        "Initial AI Job Crawler schema (profiles, runs, jobs, provenance, fitment, triage, cache)",
        _MIGRATION_V1_STATEMENTS,
    ),
)


def connect_sqlite(db_path: str | Path) -> sqlite3.Connection:
    """Open a SQLite connection configured for WAL mode and foreign key enforcement."""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if path_str != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply all pending forward schema migrations idempotently and return the current version."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            applied_at TEXT NOT NULL,
            description TEXT NOT NULL
        )
        """
    )
    row = conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations").fetchone()
    current_version = int(row["v"]) if row is not None else 0

    for version, description, statements in MIGRATIONS:
        if version <= current_version:
            continue
        with conn:
            for stmt in statements:
                conn.execute(stmt)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (version, datetime.now(UTC).isoformat(), description),
            )
        current_version = version

    return current_version
