"""Local FastAPI triage dashboard package."""

from __future__ import annotations

from ai_job_crawler.web.app import StatusPatchRequest, create_app

__all__ = ["StatusPatchRequest", "create_app"]
