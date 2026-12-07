"""Integration tests for Demo, CLI commands, Exporters, FastAPI Dashboard, and Webhooks."""

from __future__ import annotations

import csv
import http.server
import io
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from ai_job_crawler.cli import main
from ai_job_crawler.config import NotificationConfig
from ai_job_crawler.demo import run_demo
from ai_job_crawler.models import FitGrade
from ai_job_crawler.notifications import send_notifications
from ai_job_crawler.storage import JobRepository
from ai_job_crawler.web import create_app


def test_demo_exports_and_cli_triage_workflow(tmp_path: Path) -> None:
    runner = CliRunner()
    out_dir = tmp_path / "demo_out"

    res = runner.invoke(main, ["demo", "--out-dir", str(out_dir)])
    assert res.exit_code == 0, res.output

    db_path = out_dir / "demo_jobs.db"
    html_path = out_dir / "report.html"
    md_path = out_dir / "digest.md"
    json_path = out_dir / "jobs.json"
    csv_path = out_dir / "jobs.csv"

    for p in (db_path, html_path, md_path, json_path, csv_path):
        assert p.exists() and p.stat().st_size > 0

    # HTML must be self-contained (zero external CDN links)
    html_text = html_path.read_text(encoding="utf-8")
    assert "cdn.jsdelivr" not in html_text
    assert "unpkg.com" not in html_text
    assert "https://fonts." not in html_text
    assert "<script>" in html_text

    # JSON & CSV validity
    parsed_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed_json["count"] == 7  # 8 raw jobs minus 1 cross-source duplicate
    rows = list(csv.DictReader(io.StringIO(csv_path.read_text(encoding="utf-8"))))
    assert len(rows) == 7

    # CLI list --json, search, show, mark, status
    list_res = runner.invoke(main, ["list", "--db", str(db_path), "--grade", "A,B", "--json"])
    assert list_res.exit_code == 0, list_res.output
    listed = json.loads(list_res.output)
    assert listed["total"] >= 2
    first_id = listed["items"][0]["job"]["id"]

    show_res = runner.invoke(main, ["show", str(first_id), "--db", str(db_path), "--json"])
    assert show_res.exit_code == 0, show_res.output
    shown = json.loads(show_res.output)
    assert shown["job"]["id"] == first_id
    assert shown["fitment"]["grade"] in {"A", "B"}

    mark_res = runner.invoke(
        main,
        ["mark", str(first_id), "saved", "--note", "Top priority", "--db", str(db_path)],
    )
    assert mark_res.exit_code == 0, mark_res.output

    search_res = runner.invoke(main, ["search", "Anthropic", "--db", str(db_path), "--json"])
    assert search_res.exit_code == 0, search_res.output
    assert json.loads(search_res.output)["total"] == 1

    status_res = runner.invoke(main, ["status", "--db", str(db_path), "--json"])
    assert status_res.exit_code == 0, status_res.output
    st = json.loads(status_res.output)
    assert st["total_jobs"] == 7
    assert st["by_status"]["saved"] == 1


def test_fastapi_dashboard_crud_and_triage(tmp_path: Path) -> None:
    demo = run_demo(tmp_path / "web_demo")
    app = create_app(demo.db_path)
    client = TestClient(app)

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "AI Job Crawler" in r_root.text

    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    r_stats = client.get("/api/stats")
    assert r_stats.status_code == 200
    assert r_stats.json()["total_jobs"] == 7

    r_jobs = client.get("/api/jobs?grade=A,B")
    assert r_jobs.status_code == 200
    data = r_jobs.json()
    assert data["total"] >= 2
    jid = data["items"][0]["job"]["id"]

    r_one = client.get(f"/api/jobs/{jid}")
    assert r_one.status_code == 200
    assert r_one.json()["job"]["id"] == jid

    r_patch = client.patch(
        f"/api/jobs/{jid}/status",
        json={"status": "interviewing", "notes": "Recruiter call booked"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["status"] == "interviewing"
    assert r_patch.json()["notes"] == "Recruiter call booked"

    assert client.get("/api/jobs/999999").status_code == 404
    assert client.patch("/api/jobs/999999/status", json={"status": "saved"}).status_code == 404
    assert client.patch(f"/api/jobs/{jid}/status", json={"status": "invalid"}).status_code == 422

    r_runs = client.get("/api/runs")
    assert r_runs.status_code == 200
    assert len(r_runs.json()["runs"]) == 1


class _WebhookHandler(http.server.BaseHTTPRequestHandler):
    received: list[tuple[str, dict[str, Any]]] = []

    def log_message(self, format: str, *args: Any) -> None:
        del format, args

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.__class__.received.append((self.path, body))
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")


@pytest.mark.asyncio
async def test_webhook_notifications_and_dedup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _WebhookHandler.received = []
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _WebhookHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        monkeypatch.setenv("SLACK_WEBHOOK_URL", f"{base}/slack")
        monkeypatch.setenv("DISCORD_WEBHOOK_URL", f"{base}/discord")

        demo = run_demo(tmp_path / "notif_demo")
        cfg = NotificationConfig(min_grade=FitGrade.B, max_items=5)

        with JobRepository(demo.db_path) as repo:
            eligible = repo.get_unnotified_jobs(FitGrade.B, limit=5)
            assert len(eligible) >= 2

            # Dry run posts nothing and does not mark notified
            dry = await send_notifications(eligible, cfg, repo=repo, dry_run=True)
            assert dry.dry_run is True
            assert "slack" in dry.payloads and "discord" in dry.payloads
            assert len(_WebhookHandler.received) == 0

            # Real send posts to both Slack and Discord and marks notified
            sent = await send_notifications(eligible, cfg, repo=repo, dry_run=False)
            assert set(sent.sent_channels) == {"slack", "discord"}
            assert len(_WebhookHandler.received) == 2

            # Subsequent query finds zero unnotified items (dedup works)
            assert repo.get_unnotified_jobs(FitGrade.B, limit=5) == []
    finally:
        httpd.shutdown()
        httpd.server_close()
