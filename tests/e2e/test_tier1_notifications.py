"""Tier 1 Happy-Path E2E Tests — Area 9: Notifications & GitHub Actions Workflows (5 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def _seed_scored_db(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> tuple[Path, Path, Path]:
    db = tmp_path / "jobs.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml")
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
    return cfg, prof, db


def test_notify_slack_block_kit_payload(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-N1: `notify --min-grade B` sends valid Slack Block Kit JSON for Grade A/B matches."""
    cfg, _, db = _seed_scored_db(tmp_path, mock_server, e2e)

    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B"],
        cwd=tmp_path,
        env={"SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack"},
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    slack_posts = [w for w in mock_server.webhook_payloads if w["target"] == "slack"]
    assert len(slack_posts) >= 1, (
        f"Expected Slack webhook POST, saw: {mock_server.webhook_payloads}"
    )
    payload = slack_posts[0]["payload"]
    assert isinstance(payload, dict)
    assert "blocks" in payload and isinstance(payload["blocks"], list) and payload["blocks"]
    serialized = str(payload)
    assert "Staff AI Security Architect" in serialized
    assert "Junior Helpdesk Technician" not in serialized


def test_notify_discord_embed_payload(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-N2: `notify --min-grade B` sends valid Discord Embed JSON (`embeds[]`)."""
    cfg, _, db = _seed_scored_db(tmp_path, mock_server, e2e)

    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B"],
        cwd=tmp_path,
        env={"DISCORD_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/discord"},
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    discord_posts = [w for w in mock_server.webhook_payloads if w["target"] == "discord"]
    assert len(discord_posts) >= 1
    payload = discord_posts[0]["payload"]
    assert isinstance(payload, dict)
    embeds = payload.get("embeds")
    assert isinstance(embeds, list) and 1 <= len(embeds) <= 10
    serialized = str(embeds)
    assert "Staff AI Security Architect" in serialized
    assert "Junior Helpdesk Technician" not in serialized


def test_notify_dry_run_sends_zero_http_requests(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-N3: `notify --dry-run` previews matches, sends 0 POSTs, and leaves notified_at unset."""
    cfg, _, db = _seed_scored_db(tmp_path, mock_server, e2e)

    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B", "--dry-run"],
        cwd=tmp_path,
        env={
            "SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack",
            "DISCORD_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/discord",
        },
    )
    assert res.returncode == 0, res.stderr
    e2e.assert_no_traceback(res)
    assert len(mock_server.webhook_payloads) == 0
    assert res.stdout.strip(), "Expected dry-run preview text in stdout"

    # Follow-up real notify --new-only must still deliver because dry-run didn't mark notified_at.
    real = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env={"SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack"},
    )
    assert real.returncode == 0, real.stderr
    assert len(mock_server.webhook_payloads) >= 1


def test_notify_new_only_deduplicates_already_notified_jobs(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-N4: Repeated `notify --new-only` sends 0 duplicate webhook calls for notified jobs."""
    cfg, _, db = _seed_scored_db(tmp_path, mock_server, e2e)
    env = {"SLACK_WEBHOOK_URL": f"{mock_server.base_url}/webhooks/slack"}

    first = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env=env,
    )
    assert first.returncode == 0, first.stderr
    count_after_first = len(mock_server.webhook_payloads)
    assert count_after_first >= 1

    second = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env=env,
    )
    assert second.returncode == 0, second.stderr
    assert len(mock_server.webhook_payloads) == count_after_first, (
        "Second `notify --new-only` should not send duplicate notifications"
    )


def test_github_actions_workflows_valid_yaml_structure(e2e: SimpleNamespace) -> None:
    """T1-N5: Validate `.github/workflows/ci.yml` and `scheduled-crawl.yml` YAML contracts."""
    workflows_dir = e2e.repo_root() / ".github" / "workflows"
    ci_path = workflows_dir / "ci.yml"
    sched_path = workflows_dir / "scheduled-crawl.yml"

    assert ci_path.is_file(), f"Missing CI workflow: {ci_path}"
    assert sched_path.is_file(), f"Missing scheduled workflow: {sched_path}"

    ci_text = ci_path.read_text(encoding="utf-8")
    ci_data = e2e.load_yaml_text(ci_text)
    assert isinstance(ci_data, dict) and "jobs" in ci_data
    on_block = ci_data.get("on", ci_data.get(True))
    assert on_block is not None
    assert "3.11" in ci_text and "3.12" in ci_text
    assert "ruff" in ci_text and "pytest" in ci_text

    sched_text = sched_path.read_text(encoding="utf-8")
    sched_data = e2e.load_yaml_text(sched_text)
    assert isinstance(sched_data, dict) and "jobs" in sched_data
    assert "workflow_dispatch" in sched_text
    assert "schedule" in sched_text
    assert "job-crawler" in sched_text
    assert "upload-artifact" in sched_text
