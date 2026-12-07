"""Tier 2 Boundary, Negative & Security E2E Tests — Area 2: Crawler Security (7 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def test_robots_txt_disallow_enforced(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C1 [MISSION CORNER CASE]: /disallowed/jobs.html not fetched with respect_robots=true."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        crawl={"respect_robots": True},
        sources=[
            {
                "name": "disallowed_src",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/disallowed/jobs.html",
            }
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    e2e.assert_no_traceback(res)

    disallowed_hits = [r for r in mock_server.requests if r["path"] == "/disallowed/jobs.html"]
    assert len(disallowed_hits) == 0, f"robots.txt Disallow was violated: {disallowed_hits}"

    if db.exists():
        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
        if lst.returncode == 0 and lst.stdout.strip():
            assert len(e2e.extract_job_list(e2e.parse_json_stdout(lst))) == 0


def test_ssrf_blocks_private_loopback_when_allow_local_hosts_false(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C2 [MISSION CORNER CASE]: SSRF guard blocks 127.0.0.1 and file:/// when local off."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        crawl={"allow_local_hosts": False},
        sources=[
            {
                "name": "loopback_src",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/jsonld.html",
            },
            {
                "name": "file_scheme_src",
                "type": "rss",
                "enabled": True,
                "url": "file:///etc/passwd",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    e2e.assert_no_traceback(res)
    assert len(mock_server.requests) == 0, (
        f"SSRF guard allowed loopback request with allow_local_hosts=false: {mock_server.requests}"
    )

    if db.exists():
        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
        if lst.returncode == 0 and lst.stdout.strip():
            assert len(e2e.extract_job_list(e2e.parse_json_stdout(lst))) == 0


def test_rss_xxe_payload_rejected_safely(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C3 [MISSION CORNER CASE]: Malicious XXE DTD & billion-laughs RSS rejected safely."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {"name": "xxe_feed", "type": "rss", "enabled": True, "url": f"{base}/rss/xxe.xml"},
            {
                "name": "bomb_feed",
                "type": "rss",
                "enabled": True,
                "url": f"{base}/rss/billion-laughs.xml",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    e2e.assert_no_traceback(res)
    assert "root:x:0:0" not in (res.stdout + res.stderr)

    if db.exists():
        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
        if lst.returncode == 0 and lst.stdout.strip():
            items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
            assert len(items) == 0
            assert "root:x:0:0" not in lst.stdout


def test_oversized_response_above_5mb_cap_rejected(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C4 [MISSION CORNER CASE]: >5.5 MB responses exceeding max_response_bytes abort cleanly."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        crawl={"max_response_bytes": 5242880},
        sources=[
            {
                "name": "oversized_cl",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/oversized",
            },
            {
                "name": "oversized_stream",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/oversized-chunked",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path, timeout=45)
    e2e.assert_no_traceback(res)

    if db.exists():
        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
        if lst.returncode == 0 and lst.stdout.strip():
            assert len(e2e.extract_job_list(e2e.parse_json_stdout(lst))) == 0


def test_anti_bot_403_429_cloudflare_captcha_login_wall_circuit_breaker(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C5 [MISSION CORNER CASE]: Anti-bot/CAPTCHA/login-wall triggers graceful backoff/errors."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        crawl={"max_retries": 1, "timeout_seconds": 10.0},
        sources=[
            {"name": "b403", "type": "generic", "enabled": True, "url": f"{base}/blocked/403"},
            {"name": "b429", "type": "generic", "enabled": True, "url": f"{base}/blocked/429"},
            {
                "name": "bcf",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/cloudflare",
            },
            {
                "name": "bcaptcha",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/captcha",
            },
            {
                "name": "blogin",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/login-wall",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path, timeout=45)
    e2e.assert_no_traceback(res)

    # Zero fake jobs extracted from challenge or login pages.
    if db.exists():
        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
        if lst.returncode == 0 and lst.stdout.strip():
            assert len(e2e.extract_job_list(e2e.parse_json_stdout(lst))) == 0


def test_source_error_isolation_healthy_source_still_succeeds(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C6: Failing XXE/blocked sources are isolated while healthy ATS source persists jobs."""
    db = tmp_path / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        sources=[
            {"name": "bad_xxe", "type": "rss", "enabled": True, "url": f"{base}/rss/xxe.xml"},
            {"name": "bad_cf", "type": "generic", "enabled": True, "url": f"{base}/blocked/403"},
            {
                "name": "healthy_gh",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
        ],
    )

    res = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert res.returncode == 0, f"Mixed crawl should not crash: {res.stdout}\n{res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    assert lst.returncode == 0
    items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    assert len(items) == 4, f"Expected all 4 healthy Greenhouse jobs persisted, got {len(items)}"


def test_invalid_crawler_yaml_or_unknown_source_exits_nonzero(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-C7 [MISSION CORNER CASE]: Broken YAML, bad adapter type, or unknown --source fails."""
    db = tmp_path / "jobs.db"

    broken = tmp_path / "broken.yaml"
    broken.write_text("sources: [\n  - name: broken\n", encoding="utf-8")
    r1 = e2e.run_cli(["crawl", "--config", str(broken), "--db", str(db)], cwd=tmp_path)
    assert r1.returncode != 0
    e2e.assert_no_traceback(r1)

    bad_type = e2e.make_crawler_config(
        tmp_path / "bad_type.yaml",
        db_path=db,
        sources=[{"name": "weird", "type": "nonexistent_adapter", "enabled": True}],
    )
    r2 = e2e.run_cli(["crawl", "--config", str(bad_type), "--db", str(db)], cwd=tmp_path)
    assert r2.returncode != 0
    e2e.assert_no_traceback(r2)

    valid_cfg = e2e.make_crawler_config(
        tmp_path / "valid.yaml",
        db_path=db,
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
    r3 = e2e.run_cli(
        ["crawl", "--config", str(valid_cfg), "--db", str(db), "--source", "does_not_exist"],
        cwd=tmp_path,
    )
    assert r3.returncode != 0
    e2e.assert_no_traceback(r3)
