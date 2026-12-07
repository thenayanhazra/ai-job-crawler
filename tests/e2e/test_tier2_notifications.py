"""Tier 2 Boundary, Negative & Security E2E Tests — Area 9: Notifications & CI (5 tests)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]

_HARDCODED_SECRET_PATTERNS = (
    re.compile(r"hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]+"),
    re.compile(r"discord\.com/api/webhooks/\d+/[A-Za-z0-9_-]{20,}"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b"),
)


def _seed_board(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace, slug: str = "anthropic"
) -> tuple[Path, Path]:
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
    return cfg, db


def test_notify_missing_webhook_env_vars_graceful(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-N1: `notify` with neither Slack nor Discord webhook env set sends 0 POSTs cleanly."""
    cfg, db = _seed_board(tmp_path, mock_server, e2e)

    # run_cli strips SLACK_WEBHOOK_URL and DISCORD_WEBHOOK_URL by default.
    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B"],
        cwd=tmp_path,
    )
    e2e.assert_no_traceback(res)
    assert len(mock_server.webhook_payloads) == 0
    assert (res.stdout + res.stderr).strip(), "Expected informative message when webhooks unset"


def test_notify_webhook_http_500_does_not_mark_notified(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-N2: Webhook HTTP 500 failure leaves jobs un-notified so recovery retry succeeds."""
    cfg, db = _seed_board(tmp_path, mock_server, e2e)

    fail_res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env={"SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/fail"},
    )
    e2e.assert_no_traceback(fail_res)
    assert any(w["status_code"] == 500 for w in mock_server.webhook_payloads)

    # Now switch to healthy Slack webhook: jobs must still be eligible because 500 didn't mark them.
    ok_res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env={"SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack"},
    )
    assert ok_res.returncode == 0, ok_res.stderr
    assert any(
        w["target"] == "slack" and w["status_code"] == 200 for w in mock_server.webhook_payloads
    )


def test_notify_no_qualifying_jobs_above_min_grade_sends_nothing(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-N3: DB containing only Grade C/D jobs + `--min-grade A` sends 0 webhook POSTs."""
    cfg, db = _seed_board(tmp_path, mock_server, e2e, slug="low-grade-only")

    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "A"],
        cwd=tmp_path,
        env={
            "SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack",
            "DISCORD_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/discord",
        },
    )
    assert res.returncode == 0, res.stderr
    e2e.assert_no_traceback(res)
    assert len(mock_server.webhook_payloads) == 0


def test_notify_invalid_min_grade_rejected_nonzero(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-N4: `job-crawler notify --min-grade Z` exits non-zero cleanly without sending."""
    cfg, db = _seed_board(tmp_path, mock_server, e2e)

    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "Z"],
        cwd=tmp_path,
        env={"SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack"},
    )
    assert res.returncode != 0
    e2e.assert_no_traceback(res)
    assert len(mock_server.webhook_payloads) == 0


def test_workflows_and_examples_contain_no_hardcoded_secrets(e2e: SimpleNamespace) -> None:
    """T2-N5: Scheduled workflow and example YAML configs have zero hardcoded tokens/webhooks."""
    root = e2e.repo_root()
    sched = root / ".github" / "workflows" / "scheduled-crawl.yml"
    assert sched.is_file(), f"Missing scheduled workflow: {sched}"
    sched_text = sched.read_text(encoding="utf-8")
    assert "secrets." in sched_text, "Expected ${{ secrets.* }} references in scheduled-crawl.yml"

    files_to_scan = [sched]
    examples_dir = root / "examples"
    if examples_dir.is_dir():
        files_to_scan.extend(sorted(examples_dir.glob("*.yaml")))
        files_to_scan.extend(sorted(examples_dir.glob("*.yml")))

    assert len(files_to_scan) >= 2, "Expected scheduled-crawl.yml plus starter examples/*.yaml"
    for path in files_to_scan:
        content = path.read_text(encoding="utf-8")
        for pat in _HARDCODED_SECRET_PATTERNS:
            assert not pat.search(content), (
                f"Potential hardcoded secret matching {pat.pattern!r} found in {path}"
            )
