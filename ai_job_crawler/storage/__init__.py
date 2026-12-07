"""SQLite WAL storage schema, migrations, and repository."""

from __future__ import annotations

from ai_job_crawler.storage.repository import JobRepository, UpsertOutcome
from ai_job_crawler.storage.schema import CURRENT_SCHEMA_VERSION, apply_migrations, connect_sqlite

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "JobRepository",
    "UpsertOutcome",
    "apply_migrations",
    "connect_sqlite",
]
