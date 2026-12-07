"""Tier 1 Happy-Path E2E Tests — Area 6: Triage Workflow & CLI Queries (5 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def _seed_scored_multi_source(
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


def test_list_filters_score_grade_work_mode_source_and_limit(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-TR1: `list --json` enforces min-score, grade, work-mode, source, limit & desc order."""
    cfg, _, db = _seed_scored_multi_source(tmp_path, mock_server, e2e)

    # Min score + grade filter + descending order
    r_grade = e2e.run_cli(
        [
            "list",
            "--config",
            str(cfg),
            "--db",
            str(db),
            "--min-score",
            "65",
            "--grade",
            "A,B",
            "--json",
        ],
        cwd=tmp_path,
    )
    assert r_grade.returncode == 0, r_grade.stderr
    items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(r_grade))
    ]
    assert len(items) >= 2
    scores = [float(i["final_score"]) for i in items]
    assert scores == sorted(scores, reverse=True), f"Expected desc order, got {scores}"
    for item in items:
        assert float(item["final_score"]) >= 65.0
        assert item["grade"] in ("A", "B")

    # Work-mode + source + limit
    r_sub = e2e.run_cli(
        [
            "list",
            "--config",
            str(cfg),
            "--db",
            str(db),
            "--work-mode",
            "remote",
            "--source",
            "palantir",
            "--limit",
            "1",
            "--json",
        ],
        cwd=tmp_path,
    )
    assert r_sub.returncode == 0, r_sub.stderr
    sub_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(r_sub))
    ]
    assert len(sub_items) == 1
    assert sub_items[0]["work_mode"] == "remote"


def test_search_and_list_query_substring_matching(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-TR2: `search <QUERY>` and `list --query <TEXT>` return only matching postings."""
    cfg, _, db = _seed_scored_multi_source(tmp_path, mock_server, e2e)

    r_search = e2e.run_cli(
        ["search", "Principal Security Architect", "--config", str(cfg), "--db", str(db), "--json"],
        cwd=tmp_path,
    )
    assert r_search.returncode == 0, r_search.stderr
    found = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(r_search))
    ]
    assert len(found) == 1
    assert "Principal Security Architect" in found[0]["title"]

    r_query = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--query", "Helpdesk", "--json"],
        cwd=tmp_path,
    )
    assert r_query.returncode == 0, r_query.stderr
    q_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(r_query))
    ]
    assert len(q_items) == 1
    assert "Helpdesk" in q_items[0]["title"]


def test_show_job_detail_json_and_rich_panel(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-TR3: `show <JOB_ID>` renders both structured JSON and readable Rich terminal output."""
    cfg, _, db = _seed_scored_multi_source(tmp_path, mock_server, e2e)

    lst = e2e.run_cli(["list", "--db", str(db), "--json"], cwd=tmp_path)
    staff = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    job_id = str(staff["id"])

    r_json = e2e.run_cli(
        ["show", job_id, "--config", str(cfg), "--db", str(db), "--json"], cwd=tmp_path
    )
    assert r_json.returncode == 0, r_json.stderr
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(r_json))
    assert detail["title"] == "Staff AI Security Architect"
    assert detail["fitment"] is not None and detail["dimensions"]
    assert detail["status"] == "new"

    r_rich = e2e.run_cli(["show", job_id, "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert r_rich.returncode == 0, r_rich.stderr
    e2e.assert_no_traceback(r_rich)
    assert "Staff AI Security Architect" in r_rich.stdout


def test_mark_lifecycle_transitions_and_notes_persistence(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-TR4: `mark` transitions saved -> applied -> interviewing -> new with persistent notes."""
    cfg, _, db = _seed_scored_multi_source(tmp_path, mock_server, e2e)

    lst = e2e.run_cli(["list", "--db", str(db), "--json"], cwd=tmp_path)
    job_id = str(
        e2e.find_job_by_title(
            e2e.extract_job_list(e2e.parse_json_stdout(lst)),
            "Staff AI Security Architect",
        )["id"]
    )

    transitions = [
        ("saved", "Strong AI security fit - prepare portfolio"),
        ("applied", "Submitted via Greenhouse referral"),
        ("interviewing", "Technical architecture round scheduled"),
        ("new", "Reset for verification"),
    ]
    for status, note in transitions:
        m = e2e.run_cli(
            ["mark", job_id, status, "--note", note, "--config", str(cfg), "--db", str(db)],
            cwd=tmp_path,
        )
        assert m.returncode == 0, f"mark {status} failed: {m.stderr}"
        e2e.assert_no_traceback(m)

        show = e2e.run_cli(["show", job_id, "--db", str(db), "--json"], cwd=tmp_path)
        detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
        assert detail["status"] == status
        assert note in detail["notes"]

        by_status = e2e.run_cli(
            ["list", "--db", str(db), "--status", status, "--json"],
            cwd=tmp_path,
        )
        ids = [
            str(e2e.normalize_job_item(x)["id"])
            for x in e2e.extract_job_list(e2e.parse_json_stdout(by_status))
        ]
        assert job_id in ids


def test_mark_dismissed_excluded_by_default_included_with_flag(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-TR5: Dismissed jobs are hidden from default `list` and surfaced via flags."""
    cfg, _, db = _seed_scored_multi_source(tmp_path, mock_server, e2e)

    lst = e2e.run_cli(["list", "--db", str(db), "--json"], cwd=tmp_path)
    helpdesk = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Junior Helpdesk Technician",
    )
    job_id = str(helpdesk["id"])

    m = e2e.run_cli(
        ["mark", job_id, "dismissed", "--note", "Clearance dealbreaker", "--db", str(db)],
        cwd=tmp_path,
    )
    assert m.returncode == 0, m.stderr

    default_list = e2e.run_cli(["list", "--db", str(db), "--json"], cwd=tmp_path)
    default_ids = {
        str(e2e.normalize_job_item(x)["id"])
        for x in e2e.extract_job_list(e2e.parse_json_stdout(default_list))
    }
    assert job_id not in default_ids

    inc_list = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    inc_ids = {
        str(e2e.normalize_job_item(x)["id"])
        for x in e2e.extract_job_list(e2e.parse_json_stdout(inc_list))
    }
    assert job_id in inc_ids

    st_list = e2e.run_cli(
        ["list", "--db", str(db), "--status", "dismissed", "--json"], cwd=tmp_path
    )
    st_ids = {
        str(e2e.normalize_job_item(x)["id"])
        for x in e2e.extract_job_list(e2e.parse_json_stdout(st_list))
    }
    assert job_id in st_ids
