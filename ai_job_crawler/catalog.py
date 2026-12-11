"""Static GitHub Pages catalog & skill-taxonomy exporter for the zero-CLI web GUI."""

from __future__ import annotations

import importlib.resources
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from ai_job_crawler.models import NormalizedJob
from ai_job_crawler.storage import JobRepository


def export_taxonomy_json(output_path: str | Path) -> Path:
    """Export the canonical bundled ``skill_taxonomy.yaml`` as compact JSON for the web GUI."""
    try:
        res = importlib.resources.files("ai_job_crawler").joinpath("data", "skill_taxonomy.yaml")
        raw_yaml = res.read_text(encoding="utf-8")
    except (FileNotFoundError, ModuleNotFoundError, TypeError):
        fallback = Path(__file__).resolve().parent / "data" / "skill_taxonomy.yaml"
        raw_yaml = fallback.read_text(encoding="utf-8")

    data = yaml.safe_load(raw_yaml)
    if not isinstance(data, dict):
        raise ValueError("Bundled skill_taxonomy.yaml must contain a YAML mapping.")

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    return dest


def _job_to_catalog_entry(job: NormalizedJob, sources: list[str]) -> dict[str, Any]:
    return {
        "id": job.id,
        "canonical_url": job.canonical_url,
        "source_name": job.source_name,
        "source_type": job.source_type,
        "sources": sources,
        "company": job.company,
        "title": job.title,
        "location": job.location,
        "department": job.department,
        "work_mode": job.work_mode.value,
        "inferred_seniority": job.inferred_seniority.value,
        "inferred_track": job.inferred_track.value,
        "inferred_employer_type": job.inferred_employer_type.value,
        "min_years_required": job.min_years_required,
        "max_years_required": job.max_years_required,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "description_text": job.description_text[:6000],
        "tags": job.tags[:15],
        "posted_at": job.posted_at.isoformat() if job.posted_at else None,
        "last_seen_at": job.last_seen_at.isoformat() if job.last_seen_at else None,
    }


def export_static_catalog(
    db_path: str | Path,
    out_dir: str | Path,
    *,
    max_jobs: int = 2500,
    max_per_source: int = 80,
    min_jobs_guard: int = 1,
) -> tuple[Path, Path, int]:
    """Export active SQLite jobs and canonical taxonomy to ``out_dir/{catalog,taxonomy}.json``.

    Applies a balanced ``max_per_source`` cap before enforcing ``max_jobs`` so
    high-volume boards do not crowd out smaller niche companies. If the database
    contains fewer than ``min_jobs_guard`` active jobs and an existing
    ``catalog.json`` is already present in ``out_dir``, preserves the existing
    catalog so transient upstream outages never blank out GitHub Pages.
    """
    dest_dir = Path(out_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    catalog_path = dest_dir / "catalog.json"
    taxonomy_path = export_taxonomy_json(dest_dir / "taxonomy.json")

    entries: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}

    if Path(db_path).exists():
        with JobRepository(db_path) as repo:
            jobs = repo.get_all_jobs(active_only=True)
            # Sort newest first and cap per source to guarantee company diversity
            jobs.sort(
                key=lambda j: (
                    j.posted_at.timestamp() if j.posted_at else 0.0,
                    j.last_seen_at.timestamp() if j.last_seen_at else 0.0,
                    j.id or 0,
                ),
                reverse=True,
            )
            per_primary_counts: dict[str, int] = {}
            for job in jobs:
                if len(entries) >= max_jobs:
                    break
                assert job.id is not None
                primary_count = per_primary_counts.get(job.source_name, 0)
                if max_per_source > 0 and primary_count >= max_per_source:
                    continue
                per_primary_counts[job.source_name] = primary_count + 1
                sources = repo.get_job_sources(job.id) or [job.source_name]
                entries.append(_job_to_catalog_entry(job, sources))
                for src in sources:
                    source_counts[src] = source_counts.get(src, 0) + 1

    if len(entries) < min_jobs_guard and catalog_path.exists():
        existing = json.loads(catalog_path.read_text(encoding="utf-8"))
        existing_count = len(existing.get("jobs", [])) if isinstance(existing, dict) else 0
        return catalog_path, taxonomy_path, existing_count

    payload = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "total_jobs": len(entries),
        "sources": dict(sorted(source_counts.items())),
        "jobs": entries,
    }
    catalog_path.write_text(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False),
        encoding="utf-8",
    )
    return catalog_path, taxonomy_path, len(entries)
