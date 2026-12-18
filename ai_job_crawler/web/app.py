"""Local FastAPI web dashboard and REST API for browsing and triaging matched roles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel

from ai_job_crawler import __version__
from ai_job_crawler.models import FitGrade, JobQueryFilter, JobStatus, WorkMode
from ai_job_crawler.storage import JobRepository

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


class StatusPatchRequest(BaseModel):
    """Request body for ``PATCH /api/jobs/{job_id}/status``."""

    status: JobStatus
    notes: str | None = None


def create_app(db_path: str | Path, profile_hash: str | None = None) -> FastAPI:
    """Create the local FastAPI triage dashboard application backed by SQLite."""
    resolved_db = Path(db_path)
    app = FastAPI(
        title="AI Job Crawler Dashboard",
        description="Local-only job discovery and fitment triage dashboard.",
        version=__version__,
    )

    jinja = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml", "j2"]),
    )

    def _open_repo() -> JobRepository:
        return JobRepository(resolved_db)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html_content = jinja.get_template("dashboard.html.j2").render()
        return HTMLResponse(content=html_content)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        with _open_repo():
            return {"status": "ok", "database": str(resolved_db)}

    @app.get("/api/stats")
    def stats() -> dict[str, Any]:
        with _open_repo() as repo:
            return repo.get_stats(profile_hash=profile_hash)

    @app.get("/api/jobs")
    def list_jobs(
        min_score: float | None = Query(default=None, ge=0.0, le=100.0),
        grade: str | None = Query(default=None),
        status: str | None = Query(default=None),
        work_mode: str | None = Query(default=None),
        source: str | None = Query(default=None),
        q: str | None = Query(default=None),
        include_dismissed: bool = Query(default=False),
        limit: int = Query(default=100, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        try:
            grades = (
                [FitGrade(tok.strip()) for tok in grade.split(",") if tok.strip()]
                if grade
                else None
            )
            statuses = (
                [JobStatus(tok.strip()) for tok in status.split(",") if tok.strip()]
                if status
                else None
            )
            work_modes = (
                [WorkMode(tok.strip()) for tok in work_mode.split(",") if tok.strip()]
                if work_mode
                else None
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        flt = JobQueryFilter(
            min_score=min_score,
            grades=grades,
            statuses=statuses,
            work_modes=work_modes,
            source_name=source,
            query=q,
            profile_hash=profile_hash,
            include_dismissed=include_dismissed,
            limit=limit,
            offset=offset,
        )
        with _open_repo() as repo:
            items, total = repo.query_jobs(flt)
        return {
            "items": [item.model_dump(mode="json") for item in items],
            "total": total,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + len(items)) < total,
        }

    def _parse_job_id_or_404(job_id: str) -> int:
        try:
            parsed = int(job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found.") from exc
        if parsed <= 0:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found.")
        return parsed

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        numeric_id = _parse_job_id_or_404(job_id)
        with _open_repo() as repo:
            item = repo.get_job_with_fitment(numeric_id, profile_hash=profile_hash)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found.")
        return item.model_dump(mode="json")

    @app.patch("/api/jobs/{job_id}/status")
    def patch_job_status(job_id: str, payload: StatusPatchRequest) -> dict[str, Any]:
        numeric_id = _parse_job_id_or_404(job_id)
        with _open_repo() as repo:
            try:
                updated = repo.update_job_status(
                    numeric_id,
                    payload.status,
                    notes=payload.notes,
                    profile_hash=profile_hash,
                )
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=f"Job {job_id} not found.") from exc
        return updated.model_dump(mode="json")

    @app.get("/api/runs")
    def list_runs(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
        with _open_repo() as repo:
            runs = repo.get_crawl_runs(limit=limit)
        return {"runs": [run.model_dump(mode="json") for run in runs]}

    return app
