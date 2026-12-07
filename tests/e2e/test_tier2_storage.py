"""Tier 2 Boundary, Negative & Security E2E Tests — Area 3: Storage & Dedup (5 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def test_empty_database_cli_commands_graceful(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T2-ST1: `list`, `search`, `status`, and `score` handle an empty database cleanly."""
    db = tmp_path / "empty.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    cfg = e2e.make_crawler_config(tmp_path / "crawler.yaml", db_path=db, profile_path=prof)

    r_list = e2e.run_cli(["list", "--config", str(cfg), "--db", str(db), "--json"], cwd=tmp_path)
    assert r_list.returncode == 0, r_list.stderr
    e2e.assert_no_traceback(r_list)
    assert e2e.extract_job_list(e2e.parse_json_stdout(r_list)) == []

    r_search = e2e.run_cli(
        ["search", "anything", "--config", str(cfg), "--db", str(db), "--json"], cwd=tmp_path
    )
    assert r_search.returncode == 0, r_search.stderr
    assert e2e.extract_job_list(e2e.parse_json_stdout(r_search)) == []

    r_status = e2e.run_cli(
        ["status", "--config", str(cfg), "--db", str(db), "--json"], cwd=tmp_path
    )
    assert r_status.returncode == 0, r_status.stderr
    assert e2e.extract_total_jobs(e2e.parse_json_stdout(r_status)) == 0

    r_score = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db)], cwd=tmp_path
    )
    assert r_score.returncode == 0, r_score.stderr
    e2e.assert_no_traceback(r_score)


def test_invalid_database_path_fails_cleanly(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T2-ST2: Passing an existing directory as `--db` exits non-zero cleanly without traceback."""
    dir_as_db = tmp_path / "not_a_file_db"
    dir_as_db.mkdir()

    res = e2e.run_cli(["status", "--db", str(dir_as_db)], cwd=tmp_path)
    assert res.returncode != 0
    e2e.assert_no_traceback(res)


def test_url_canonicalisation_fragments_trailing_slash_param_order(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-ST3: URLs differing by #fragment, trailing slash, host case, or tracking params dedup."""
    db = tmp_path / "jobs.db"
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "url_variants",
                "type": "rss",
                "enabled": True,
                "url": f"{mock_server.base_url}/rss/url-variants.xml",
            }
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, res.stderr

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    assert len(items) == 1, f"Expected 1 canonicalised job, got {len(items)}: {items}"
    canon = items[0]["canonical_url"]
    assert "#" not in canon and "utm_" not in canon and "gh_src" not in canon


def test_missing_optional_job_fields_persist_with_safe_defaults(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-ST4: Postings omitting salary, location, department, and posted_at store safe defaults."""
    db = tmp_path / "jobs.db"
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "minimal_page",
                "type": "generic",
                "enabled": True,
                "url": f"{mock_server.base_url}/generic/missing-fields.html",
            }
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, res.stderr
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    assert len(items) == 1
    assert items[0]["salary_min"] is None
    assert items[0]["salary_max"] is None
    assert items[0]["work_mode"] in ("unknown", "")


def test_cross_profile_score_isolation_no_stale_bleed(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-ST5: Scoring with Profile A then Profile B isolates cached scores by profile_hash."""
    db = tmp_path / "jobs.db"
    prof_a = e2e.make_profile_yaml(tmp_path / "profile_a.yaml")
    prof_b = e2e.make_profile_yaml(
        tmp_path / "profile_b.yaml",
        overrides={
            "name": "Mainframe Specialist",
            "target_titles": ["COBOL Mainframe Administrator"],
            "skills": [{"name": "cobol", "proficiency": 1.0, "must_have": True}],
            "certifications": [],
            "domains": [{"name": "Mainframe", "keywords": ["cobol", "z/os"], "weight": 1.5}],
            "excluded_companies": ["Anthropic"],
        },
    )

    cfg_a = e2e.make_crawler_config(
        tmp_path / "crawler_a.yaml",
        db_path=db,
        profile_path=prof_a,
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
    cfg_b = e2e.make_crawler_config(
        tmp_path / "crawler_b.yaml",
        db_path=db,
        profile_path=prof_b,
        sources=[],
    )

    assert (
        e2e.run_cli(["crawl", "--config", str(cfg_a), "--db", str(db)], cwd=tmp_path).returncode
        == 0
    )
    assert (
        e2e.run_cli(
            ["score", "--config", str(cfg_a), "--profile", str(prof_a), "--db", str(db)],
            cwd=tmp_path,
        ).returncode
        == 0
    )
    list_a = e2e.run_cli(
        ["list", "--config", str(cfg_a), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    score_a = float(
        e2e.find_job_by_title(
            e2e.extract_job_list(e2e.parse_json_stdout(list_a)),
            "Staff AI Security Architect",
        )["final_score"]
    )
    assert score_a >= 80.0

    # Now score with Profile B (excludes Anthropic + completely disjoint COBOL skill)
    assert (
        e2e.run_cli(
            ["score", "--config", str(cfg_b), "--profile", str(prof_b), "--db", str(db)],
            cwd=tmp_path,
        ).returncode
        == 0
    )
    list_b = e2e.run_cli(
        ["list", "--config", str(cfg_b), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    score_b = float(
        e2e.find_job_by_title(
            e2e.extract_job_list(e2e.parse_json_stdout(list_b)),
            "Staff AI Security Architect",
        )["final_score"]
    )
    assert score_b <= 25.0, f"Stale Profile A score leaked into Profile B query: {score_b}"
