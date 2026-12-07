"""Tier 1 Happy-Path E2E Tests — Area 2: Multi-Source Crawling (7 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def test_crawl_ats_greenhouse_two_phase_and_etag(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-C1: Greenhouse two-phase list/detail crawl + ETag/If-None-Match 304 on re-crawl."""
    db = tmp_path / "jobs.db"
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{mock_server.base_url}/greenhouse",
                "fetch_full_list": False,
            }
        ],
    )

    c1 = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert c1.returncode == 0, f"stdout={c1.stdout}\nstderr={c1.stderr}"
    e2e.assert_no_traceback(c1)

    reqs1 = mock_server.requests
    list_hits = [r for r in reqs1 if r["path"].endswith("/jobs") and r["status_code"] == 200]
    detail_hits = [r for r in reqs1 if "/jobs/" in r["path"] and r["status_code"] == 200]
    assert len(list_hits) >= 1, f"Expected Greenhouse list request, saw: {reqs1}"
    assert len(detail_hits) >= 4, f"Expected two-phase detail fetches, saw: {detail_hits}"

    lst1 = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    assert lst1.returncode == 0
    jobs1 = e2e.extract_job_list(e2e.parse_json_stdout(lst1))
    assert len(jobs1) == 4

    # Re-crawl unchanged board: expect If-None-Match -> 304 and zero duplicate rows.
    before_count = len(mock_server.requests)
    c2 = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert c2.returncode == 0, c2.stderr
    reqs2 = mock_server.requests[before_count:]
    assert any(r["status_code"] == 304 and "if-none-match" in r["headers"] for r in reqs2), (
        f"Expected conditional 304 request on second crawl, saw: {reqs2}"
    )

    lst2 = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    assert lst2.returncode == 0
    assert len(e2e.extract_job_list(e2e.parse_json_stdout(lst2))) == 4


def test_crawl_ats_lever_ashby_workable_smartrecruiters(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-C2: Crawl Lever, Ashby, Workable, and SmartRecruiters mock ATS adapters."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "palantir",
                "type": "lever",
                "enabled": True,
                "slug": "palantir",
                "api_base_url": f"{base}/lever",
                "max_pages": 3,
                "params": {"limit": 2},
            },
            {
                "name": "openai",
                "type": "ashby",
                "enabled": True,
                "slug": "openai",
                "api_base_url": f"{base}/ashby",
            },
            {
                "name": "huggingface",
                "type": "workable",
                "enabled": True,
                "slug": "huggingface",
                "api_base_url": f"{base}/workable",
            },
            {
                "name": "acme-sr",
                "type": "smartrecruiters",
                "enabled": True,
                "slug": "acme-sr",
                "api_base_url": f"{base}/smartrecruiters",
                "max_pages": 3,
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    assert lst.returncode == 0
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    sources_seen = {i["source_name"] for i in items} | {
        s for i in items for s in i.get("sources", [])
    }
    for expected_src in ("palantir", "openai", "huggingface", "acme-sr"):
        assert expected_src in sources_seen, f"Missing source {expected_src!r} in {sources_seen}"

    titles = {i["title"] for i in items}
    assert "Principal Security Architect - AI Systems" in titles
    assert "Staff AI Security & Governance Architect" in titles
    assert "Senior Application & AI Security Engineer" in titles
    assert "Director of Cloud & AI Security" in titles


def test_crawl_aggregators_himalayas_jobicy_hn_remoteok_arbeitnow(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-C3: Crawl all 5 public aggregators and verify RemoteOK index 0 legal notice is skipped."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "himalayas",
                "type": "himalayas",
                "enabled": True,
                "api_base_url": f"{base}/himalayas",
                "url": f"{base}/himalayas/jobs/api",
                "max_pages": 3,
            },
            {
                "name": "jobicy",
                "type": "jobicy",
                "enabled": True,
                "api_base_url": f"{base}/jobicy",
                "url": f"{base}/jobicy/api/v2/remote-jobs",
            },
            {
                "name": "hn_hiring",
                "type": "hn_algolia",
                "enabled": True,
                "api_base_url": f"{base}/hn",
            },
            {
                "name": "remoteok",
                "type": "remoteok",
                "enabled": True,
                "api_base_url": f"{base}/remoteok",
                "url": f"{base}/remoteok/api",
            },
            {
                "name": "arbeitnow",
                "type": "arbeitnow",
                "enabled": True,
                "api_base_url": f"{base}/arbeitnow",
                "url": f"{base}/arbeitnow/api/job-board-api",
                "max_pages": 3,
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    assert lst.returncode == 0
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    sources_seen = {i["source_name"] for i in items} | {
        s for i in items for s in i.get("sources", [])
    }
    for expected_src in ("himalayas", "jobicy", "hn_hiring", "remoteok", "arbeitnow"):
        assert expected_src in sources_seen, (
            f"Missing aggregator {expected_src!r} in {sources_seen}"
        )

    # Verify RemoteOK legal notice object was skipped (not stored as a pseudo-job).
    for item in items:
        combined = f"{item['title']} {item['company']} {item['description_text']}".lower()
        assert "api terms of service" not in combined, (
            f"RemoteOK index-0 legal notice leaked into jobs table: {item}"
        )


def test_crawl_rss_and_atom_feeds(tmp_path: Path, mock_server: Any, e2e: SimpleNamespace) -> None:
    """T1-C4: Crawl RSS 2.0 and Atom 1.0 feeds via `type: rss`."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {"name": "rss_feed", "type": "rss", "enabled": True, "url": f"{base}/rss/valid.xml"},
            {"name": "atom_feed", "type": "rss", "enabled": True, "url": f"{base}/rss/atom.xml"},
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    assert len(items) == 3, f"Expected 2 RSS + 1 Atom jobs, got {len(items)}"
    joined_titles = " | ".join(i["title"] for i in items)
    assert "Application Security Engineer" in joined_titles
    assert "Principal AI Security Researcher" in joined_titles


def test_crawl_generic_jsonld_semantic_depth1_and_ats_upgrade(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-C5: Generic adapter handles JSON-LD, semantic HTML, depth-1 index, and ATS upgrade."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {
                "name": "gen_jsonld",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/jsonld.html",
            },
            {
                "name": "gen_semantic",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/semantic.html",
            },
            {
                "name": "gen_index",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/index.html",
                "params": {"max_depth": 1},
            },
            {
                "name": "gen_ats_upgrade",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/ats-upgrade.html",
                "api_base_url": f"{base}/greenhouse",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    titles = " | ".join(i["title"] for i in items)
    assert "Principal AI Security Architect (JSON-LD)" in titles
    assert "Lead Threat Modelling Engineer" in titles
    assert "Staff AI Security Engineer (Depth-1)" in titles
    assert "Senior Cloud Security Architect (Depth-1)" in titles


def test_crawl_source_filter_and_dry_run(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-C6: `--source` restricts fetch targets; `--dry-run` persists 0 job rows."""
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
                "name": "palantir",
                "type": "lever",
                "enabled": True,
                "slug": "palantir",
                "api_base_url": f"{base}/lever",
            },
        ],
    )

    dry = e2e.run_cli(
        ["crawl", "--config", str(cfg), "--db", str(db), "--source", "palantir", "--dry-run"],
        cwd=tmp_path,
    )
    assert dry.returncode == 0, f"stdout={dry.stdout}\nstderr={dry.stderr}"
    e2e.assert_no_traceback(dry)

    reqs = mock_server.requests
    assert any("/lever" in r["path"] for r in reqs), f"Expected lever hit, got {reqs}"
    assert not any("/greenhouse" in r["path"] for r in reqs), (
        f"--source palantir should not touch greenhouse: {reqs}"
    )

    # Dry run must not persist jobs.
    if db.exists():
        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
        if lst.returncode == 0 and lst.stdout.strip():
            assert len(e2e.extract_job_list(e2e.parse_json_stdout(lst))) == 0


@pytest.mark.playwright
def test_crawl_playwright_js_rendered_board(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-C7: Headless Playwright (`--browser` + `render_js: true`) extracts JS-injected jobs."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        crawl={"browser_enabled": True, "browser_timeout_seconds": 20.0},
        sources=[
            {
                "name": "quantumgrid_js",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/js-board.html",
                "render_js": True,
            }
        ],
    )

    res = e2e.run_cli(
        ["crawl", "--config", str(cfg), "--db", str(db), "--browser"],
        cwd=tmp_path,
        timeout=90,
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    assert lst.returncode == 0
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    assert any("Staff AI Platform Security Engineer" in i["title"] for i in items), (
        f"Expected JS-rendered title in DB, got: {[i['title'] for i in items]}"
    )
