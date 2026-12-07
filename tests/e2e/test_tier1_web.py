"""Tier 1 Happy-Path E2E Tests — Area 8: Local FastAPI Web Dashboard (6 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def _seed_dashboard_db(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> tuple[Path, Path, Path]:
    db = tmp_path / "jobs.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        profile_path=prof,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "palantir",
                "type": "lever",
                "enabled": True,
                "slug": "palantir",
                "api_base_url": f"{base}/lever",
            },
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
    return cfg, prof, db


def test_web_root_html_and_health_endpoint(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-W1: `GET /` returns 200 HTML dashboard and `GET /api/health` returns ok JSON."""
    _, _, db = _seed_dashboard_db(tmp_path, mock_server, e2e)

    with e2e.create_dashboard_client(db) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert "text/html" in root.headers.get("content-type", "").lower()
        assert "<html" in root.text.lower()

        health = client.get("/api/health")
        assert health.status_code == 200
        payload = health.json()
        assert payload.get("status") == "ok"
        assert payload.get("database")


def test_web_api_stats_summary(tmp_path: Path, mock_server: Any, e2e: SimpleNamespace) -> None:
    """T1-W2: `GET /api/stats` returns frozen keys matching seeded SQLite counts."""
    _, _, db = _seed_dashboard_db(tmp_path, mock_server, e2e)

    with e2e.create_dashboard_client(db) as client:
        resp = client.get("/api/stats")
        assert resp.status_code == 200
        stats = resp.json()
        for key in ("total_jobs", "by_grade", "by_status", "by_source", "last_run"):
            assert key in stats, f"Missing frozen /api/stats key {key!r}: {stats}"
        assert stats["total_jobs"] == 7
        assert sum(stats["by_grade"].values()) == 7
        assert stats["last_run"] is not None


def test_web_api_jobs_filtering_and_pagination(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-W3: `GET /api/jobs` honours filter query params and limit/offset pagination."""
    _, _, db = _seed_dashboard_db(tmp_path, mock_server, e2e)

    with e2e.create_dashboard_client(db) as client:
        all_resp = client.get("/api/jobs")
        assert all_resp.status_code == 200
        all_data = all_resp.json()
        assert isinstance(all_data["items"], list)
        assert all_data["total"] == 7

        filtered = client.get(
            "/api/jobs",
            params={"min_score": 65, "grade": "A,B", "work_mode": "remote", "source": "anthropic"},
        )
        assert filtered.status_code == 200
        f_items = [e2e.normalize_job_item(x) for x in filtered.json()["items"]]
        assert len(f_items) >= 1
        for item in f_items:
            assert float(item["final_score"]) >= 65.0
            assert item["grade"] in ("A", "B")
            assert item["work_mode"] == "remote"

        q_resp = client.get("/api/jobs", params={"q": "Principal Security Architect"})
        assert q_resp.status_code == 200
        assert len(q_resp.json()["items"]) == 1

        p1 = client.get("/api/jobs", params={"limit": 2, "offset": 0}).json()
        p2 = client.get("/api/jobs", params={"limit": 2, "offset": 2}).json()
        assert len(p1["items"]) == 2 and len(p2["items"]) == 2
        ids1 = {e2e.normalize_job_item(x)["id"] for x in p1["items"]}
        ids2 = {e2e.normalize_job_item(x)["id"] for x in p2["items"]}
        assert ids1.isdisjoint(ids2)


def test_web_api_job_detail_returns_full_job_with_fitment(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-W4: `GET /api/jobs/{job_id}` returns complete JobWithFitment payload."""
    _, _, db = _seed_dashboard_db(tmp_path, mock_server, e2e)

    with e2e.create_dashboard_client(db) as client:
        items = client.get("/api/jobs").json()["items"]
        staff = e2e.find_job_by_title(items, "Staff AI Security Architect")
        job_id = staff["id"]

        detail_resp = client.get(f"/api/jobs/{job_id}")
        assert detail_resp.status_code == 200
        payload = detail_resp.json()
        assert isinstance(payload.get("job"), dict)
        assert isinstance(payload.get("fitment"), dict)
        assert payload["job"]["title"] == "Staff AI Security Architect"
        assert payload["status"] == "new"
        assert "sources" in payload and isinstance(payload["sources"], list)


def test_web_api_patch_status_and_notes_persists(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-W5: `PATCH /api/jobs/{job_id}/status` persists status and notes to SQLite."""
    _, _, db = _seed_dashboard_db(tmp_path, mock_server, e2e)

    with e2e.create_dashboard_client(db) as client:
        items = client.get("/api/jobs").json()["items"]
        job_id = e2e.find_job_by_title(items, "Staff AI Security Architect")["id"]

        patch = client.patch(
            f"/api/jobs/{job_id}/status",
            json={"status": "saved", "notes": "Top target via dashboard"},
        )
        assert patch.status_code == 200
        patch_data = patch.json()
        assert patch_data.get("status") == "saved"

        refetch = client.get(f"/api/jobs/{job_id}")
        assert refetch.status_code == 200
        refetch_data = refetch.json()
        assert refetch_data["status"] == "saved"
        assert "Top target via dashboard" in (refetch_data.get("notes") or "")


def test_web_api_runs_lists_crawl_history(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-W6: `GET /api/runs` returns completed crawl run history."""
    _, _, db = _seed_dashboard_db(tmp_path, mock_server, e2e)

    with e2e.create_dashboard_client(db) as client:
        resp = client.get("/api/runs")
        assert resp.status_code == 200
        data = resp.json()
        assert "runs" in data and isinstance(data["runs"], list)
        assert len(data["runs"]) >= 1
        latest = data["runs"][0]
        assert latest.get("status") in ("completed", "partial")
        assert int(latest.get("jobs_fetched", 0)) >= 7
