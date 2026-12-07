"""Tier 2 Boundary, Negative & Security E2E Tests — Area 8: FastAPI Web Dashboard (6 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def _seed_board(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace, slug: str = "anthropic"
) -> Path:
    db = tmp_path / "jobs.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        profile_path=prof,
        sources=[
            {
                "name": slug,
                "type": "greenhouse",
                "enabled": True,
                "slug": slug,
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
        ],
    )
    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path).returncode == 0
    )
    assert (
        e2e.run_cli(
            ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db)],
            cwd=tmp_path,
        ).returncode
        == 0
    )
    return db


def test_web_get_nonexistent_job_returns_404(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-W1 [MISSION CORNER CASE]: `GET /api/jobs/nonexistent-404` returns HTTP 404."""
    db = _seed_board(tmp_path, mock_server, e2e)
    with e2e.create_dashboard_client(db) as client:
        resp = client.get("/api/jobs/nonexistent-404")
        assert resp.status_code == 404


def test_web_patch_nonexistent_job_returns_404(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-W2 [MISSION CORNER CASE]: `PATCH /api/jobs/nonexistent-404/status` returns HTTP 404."""
    db = _seed_board(tmp_path, mock_server, e2e)
    with e2e.create_dashboard_client(db) as client:
        resp = client.patch("/api/jobs/nonexistent-404/status", json={"status": "saved"})
        assert resp.status_code == 404


def test_web_patch_invalid_status_or_malformed_payload_returns_422(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-W3 [MISSION CORNER CASE]: Invalid status, missing status, or malformed JSON -> 422."""
    db = _seed_board(tmp_path, mock_server, e2e)
    with e2e.create_dashboard_client(db) as client:
        job_id = e2e.normalize_job_item(client.get("/api/jobs").json()["items"][0])["id"]

        r_bogus = client.patch(f"/api/jobs/{job_id}/status", json={"status": "bogus_status"})
        assert r_bogus.status_code == 422

        r_missing = client.patch(f"/api/jobs/{job_id}/status", json={"notes": "missing status"})
        assert r_missing.status_code == 422

        r_malformed = client.patch(
            f"/api/jobs/{job_id}/status",
            content=b"{not valid json",
            headers={"content-type": "application/json"},
        )
        assert r_malformed.status_code == 422


def test_web_get_jobs_invalid_query_params_returns_422(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-W4 [MISSION CORNER CASE]: Non-numeric min_score or limit query params return HTTP 422."""
    db = _seed_board(tmp_path, mock_server, e2e)
    with e2e.create_dashboard_client(db) as client:
        assert client.get("/api/jobs", params={"min_score": "abc"}).status_code == 422
        assert client.get("/api/jobs", params={"limit": "not_an_int"}).status_code == 422
        assert client.get("/api/jobs", params={"offset": "bad"}).status_code == 422


def test_web_empty_db_endpoints_return_200_zero_counts(
    tmp_path: Path, e2e: SimpleNamespace
) -> None:
    """T2-W5: Empty DB serves `/`, `/api/health`, `/api/stats`, `/api/jobs`, `/api/runs` 200."""
    empty_db = tmp_path / "empty.db"
    # Initialise empty DB via CLI status so migrations are applied cleanly.
    e2e.run_cli(["status", "--db", str(empty_db)], cwd=tmp_path)

    with e2e.create_dashboard_client(empty_db) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").status_code == 200

        stats = client.get("/api/stats")
        assert stats.status_code == 200
        assert stats.json()["total_jobs"] == 0

        jobs = client.get("/api/jobs")
        assert jobs.status_code == 200
        assert jobs.json()["items"] == []
        assert jobs.json()["total"] == 0

        runs = client.get("/api/runs")
        assert runs.status_code == 200
        assert runs.json()["runs"] == []


def test_web_dashboard_html_escapes_untrusted_job_content(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-W6: Untrusted `<img src=x onerror=alert(1)>` in title/notes never renders unescaped."""
    db = _seed_board(tmp_path, mock_server, e2e, slug="xss")
    with e2e.create_dashboard_client(db) as client:
        job_id = e2e.normalize_job_item(client.get("/api/jobs").json()["items"][0])["id"]
        client.patch(
            f"/api/jobs/{job_id}/status",
            json={"status": "saved", "notes": "<img src=x onerror=alert(1)>"},
        )

        root = client.get("/")
        assert root.status_code == 200
        assert "<img src=x onerror=alert(1)>" not in root.text
        assert "<script>alert('xss')</script>" not in root.text
