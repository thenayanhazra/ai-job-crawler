"""Tier 1 Happy-Path E2E Tests — Area 3: Storage, Dedup & Incremental Tracking (5 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def test_dedup_stage1_canonical_url_strips_tracking_params(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-ST1: Stage 1 canonical URL dedup strips utm_*/gh_src/lever-source/ref across sources."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "rss_dedup",
                "type": "rss",
                "enabled": True,
                "url": f"{base}/rss/dedup.xml",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    # Greenhouse has 4 roles; RSS dedup links to the exact same canonical URL as 5001001.
    alpha_items = [i for i in items if "/shared/role-alpha" in i["canonical_url"]]
    assert len(alpha_items) == 1, f"Expected 1 deduplicated role-alpha, got {alpha_items}"
    canon_url = alpha_items[0]["canonical_url"]
    for param in ("utm_source", "utm_medium", "gh_src", "lever-source", "ref="):
        assert param not in canon_url, f"Tracking param {param!r} leaked into {canon_url!r}"


def test_dedup_stage2_source_external_id_updates_in_place(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-ST2: Re-crawling same (source_name, external_id) updates row in place without dupes."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            }
        ],
    )

    c1 = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert c1.returncode == 0, c1.stderr

    # Switch to v2: updates 5001001 title/URL/salary + adds 5001099 (total 5 unique jobs, not 8).
    mock_server.set_greenhouse_variant("anthropic", "v2")
    c2 = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert c2.returncode == 0, c2.stderr

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    assert len(items) == 5, f"Expected 5 jobs after in-place update + 1 new, got {len(items)}"
    updated = e2e.find_job_by_title(e2e.extract_job_list(e2e.parse_json_stdout(lst)), "Updated")
    assert "Staff AI Security Architect (Updated Role)" in updated["title"]


def test_dedup_stage3_content_hash_and_multi_source_provenance(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-ST3: Stage 3 content_hash collapses cross-source duplicate and preserves provenance."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "generic_repost",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/dup-content.html",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, res.stderr

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    raw_items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    items = [e2e.normalize_job_item(x) for x in raw_items]
    staff_roles = [i for i in items if i["title"] == "Staff AI Security Architect"]
    assert len(staff_roles) == 1, f"Expected Stage 3 content_hash dedup, got {staff_roles}"

    show = e2e.run_cli(["show", str(staff_roles[0]["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    assert show.returncode == 0, show.stderr
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    sources = set(detail.get("sources", []))
    assert {"anthropic", "generic_repost"}.issubset(sources), (
        f"Expected both provenance sources, got: {sources}"
    )


def test_incremental_new_only_tracking_across_runs(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-ST4: `list --new-only --json` surfaces only jobs first discovered in the latest run."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            }
        ],
    )

    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path).returncode == 0
    )

    mock_server.set_greenhouse_variant("anthropic", "v2")
    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path).returncode == 0
    )

    new_only = e2e.run_cli(
        ["list", "--db", str(db), "--new-only", "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert new_only.returncode == 0, new_only.stderr
    items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(new_only))
    ]
    assert len(items) == 1, (
        f"Expected exactly 1 new job in run 2, got {[i['title'] for i in items]}"
    )
    assert "Principal AI Red Team" in items[0]["title"]


def test_status_command_and_profile_hash_score_cache_invalidation(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-ST5: `status --json` reports accurate counts & profile edits invalidate score cache."""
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

    st = e2e.run_cli(["status", "--config", str(cfg), "--db", str(db), "--json"], cwd=tmp_path)
    assert st.returncode == 0, st.stderr
    st_json = e2e.parse_json_stdout(st)
    assert e2e.extract_total_jobs(st_json) == 4

    before_list = e2e.run_cli(
        ["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path
    )
    staff_before = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(before_list)),
        "Staff AI Security Architect",
    )
    score_before = float(staff_before["final_score"])

    # Edit profile to exclude Anthropic & switch to unrelated skills -> new profile_hash.
    prof_v2 = e2e.make_profile_yaml(
        tmp_path / "profile.yaml",
        overrides={
            "excluded_companies": ["Anthropic"],
            "skills": [{"name": "cobol", "proficiency": 1.0, "must_have": True}],
        },
    )
    rescore = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_v2), "--db", str(db)],
        cwd=tmp_path,
    )
    assert rescore.returncode == 0, rescore.stderr

    after_list = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    staff_after = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(after_list)),
        "Staff AI Security Architect",
    )
    assert float(staff_after["final_score"]) < score_before
    assert float(staff_after["final_score"]) <= 25.0
