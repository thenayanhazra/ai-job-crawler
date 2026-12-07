"""Tier 2 Boundary, Negative & Security E2E Tests — Area 6: Triage & CLI Queries (5 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def _seed_scored_db(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> tuple[Path, Path, str]:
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
    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    job_id = str(
        e2e.find_job_by_title(
            e2e.extract_job_list(e2e.parse_json_stdout(lst)),
            "Staff AI Security Architect",
        )["id"]
    )
    return cfg, db, job_id


def test_mark_invalid_status_rejected_nonzero(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-TR1 [MISSION CORNER CASE]: `mark <id> invalid_status` fails and preserves DB state."""
    cfg, db, job_id = _seed_scored_db(tmp_path, mock_server, e2e)

    res = e2e.run_cli(
        ["mark", job_id, "invalid_status", "--config", str(cfg), "--db", str(db)],
        cwd=tmp_path,
    )
    assert res.returncode != 0
    e2e.assert_no_traceback(res)

    show = e2e.run_cli(["show", job_id, "--db", str(db), "--json"], cwd=tmp_path)
    assert show.returncode == 0
    assert e2e.normalize_job_item(e2e.parse_json_stdout(show))["status"] == "new"


def test_mark_nonexistent_job_id_exits_nonzero(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-TR2 [MISSION CORNER CASE]: `mark nonexistent-id-999 saved` exits non-zero cleanly."""
    cfg, db, _ = _seed_scored_db(tmp_path, mock_server, e2e)

    res = e2e.run_cli(
        ["mark", "nonexistent-id-999", "saved", "--config", str(cfg), "--db", str(db)],
        cwd=tmp_path,
    )
    assert res.returncode != 0
    e2e.assert_no_traceback(res)


def test_show_nonexistent_job_id_exits_nonzero(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-TR3 [MISSION CORNER CASE]: `show nonexistent-id-999` (and --json) exits non-zero."""
    cfg, db, _ = _seed_scored_db(tmp_path, mock_server, e2e)

    for extra in ([], ["--json"]):
        res = e2e.run_cli(
            ["show", "nonexistent-id-999", "--config", str(cfg), "--db", str(db), *extra],
            cwd=tmp_path,
        )
        assert res.returncode != 0
        e2e.assert_no_traceback(res)


def test_list_invalid_grade_or_work_mode_rejected(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-TR4: Invalid `--grade Z` and `--work-mode teleport` exit non-zero cleanly."""
    cfg, db, _ = _seed_scored_db(tmp_path, mock_server, e2e)

    r_grade = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--grade", "Z"],
        cwd=tmp_path,
    )
    assert r_grade.returncode != 0
    e2e.assert_no_traceback(r_grade)

    r_mode = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--work-mode", "teleport"],
        cwd=tmp_path,
    )
    assert r_mode.returncode != 0
    e2e.assert_no_traceback(r_mode)


def test_search_no_matches_and_sql_metacharacters_safe(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-TR5: Non-matching search returns []; SQL injection metacharacters are safely bound."""
    cfg, db, _ = _seed_scored_db(tmp_path, mock_server, e2e)

    r_none = e2e.run_cli(
        ["search", "no_such_role_xyz_999", "--config", str(cfg), "--db", str(db), "--json"],
        cwd=tmp_path,
    )
    assert r_none.returncode == 0, r_none.stderr
    assert e2e.extract_job_list(e2e.parse_json_stdout(r_none)) == []

    r_sqli = e2e.run_cli(
        ["search", "%' OR 1=1 --", "--config", str(cfg), "--db", str(db), "--json"],
        cwd=tmp_path,
    )
    assert r_sqli.returncode == 0, r_sqli.stderr
    e2e.assert_no_traceback(r_sqli)
    assert e2e.extract_job_list(e2e.parse_json_stdout(r_sqli)) == [], (
        "SQL metacharacter search leaked rows via unparameterised query!"
    )
