"""Tier 1 Happy-Path E2E Tests — Area 7: Exporters & Zero-Network Demo (5 tests)."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]

_EXT_CDN_SCRIPT_RE = re.compile(r'<script[^>]+src\s*=\s*["\']https?://', re.IGNORECASE)
_EXT_CDN_LINK_RE = re.compile(r'<link[^>]+href\s*=\s*["\']https?://', re.IGNORECASE)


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


def test_export_html_self_contained_interactive(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-E1: HTML export is self-contained (inline CSS/JS, search/filter UI, zero external CDN)."""
    cfg, prof, db = _seed_scored_db(tmp_path, mock_server, e2e)
    out_html = tmp_path / "report.html"

    res = e2e.run_cli(
        [
            "export",
            "--format",
            "html",
            "--output",
            str(out_html),
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)
    assert out_html.is_file()

    content = out_html.read_text(encoding="utf-8")
    assert "<style" in content.lower(), "Expected inline <style> in self-contained HTML"
    assert "<script" in content.lower(), "Expected inline <script> for interactive filtering"
    assert not _EXT_CDN_SCRIPT_RE.search(content), "HTML export must not load external CDN scripts"
    assert not _EXT_CDN_LINK_RE.search(content), (
        "HTML export must not load external CDN stylesheets"
    )
    assert "Staff AI Security Architect" in content
    assert any(tok in content.lower() for tok in ("<input", "<select", "filter", "search"))


def test_export_markdown_digest(tmp_path: Path, mock_server: Any, e2e: SimpleNamespace) -> None:
    """T1-E2: Markdown export produces readable digest with headings, grades, scores, and links."""
    cfg, prof, db = _seed_scored_db(tmp_path, mock_server, e2e)
    out_md = tmp_path / "digest.md"

    res = e2e.run_cli(
        [
            "export",
            "--format",
            "md",
            "--output",
            str(out_md),
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, res.stderr
    e2e.assert_no_traceback(res)
    assert out_md.is_file()

    md = out_md.read_text(encoding="utf-8")
    assert "#" in md, "Expected Markdown headings"
    assert "Staff AI Security Architect" in md
    assert "Anthropic" in md
    assert "http://127.0.0.1:" in md


def test_export_json_structured_schema(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-E3: JSON export emits valid structured JSON with titles, companies, scores & grades."""
    cfg, prof, db = _seed_scored_db(tmp_path, mock_server, e2e)
    out_json = tmp_path / "jobs.json"

    res = e2e.run_cli(
        [
            "export",
            "--format",
            "json",
            "--output",
            str(out_json),
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, res.stderr
    assert out_json.is_file()

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(payload)]
    assert len(items) == 4
    staff = e2e.find_job_by_title(e2e.extract_job_list(payload), "Staff AI Security Architect")
    assert staff["company"] == "Anthropic"
    assert staff["grade"] == "A"
    assert float(staff["final_score"]) >= 80.0


def test_export_csv_rfc4180_and_filtered_export(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-E4: Filtered CSV export (`--grade A,B --min-score 65`) writes valid RFC 4180 CSV."""
    cfg, prof, db = _seed_scored_db(tmp_path, mock_server, e2e)
    out_csv = tmp_path / "tracker.csv"

    res = e2e.run_cli(
        [
            "export",
            "--format",
            "csv",
            "--output",
            str(out_csv),
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--grade",
            "A,B",
            "--min-score",
            "65",
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, res.stderr
    assert out_csv.is_file()

    with out_csv.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) >= 2
    for row in rows:
        lower = {k.strip().lower(): v for k, v in row.items() if k is not None}
        grade = lower.get("grade", "").strip().upper()
        assert grade in ("A", "B"), f"Filtered CSV included unexpected grade row: {lower}"
        score_raw = lower.get("final_score") or lower.get("score") or "0"
        assert float(score_raw) >= 65.0
        title = lower.get("title", "")
        assert "Helpdesk" not in title


def test_demo_command_zero_network_end_to_end(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-E5: `job-crawler demo --out-dir` runs 100% offline producing DB + HTML/MD/JSON/CSV."""
    out_dir = tmp_path / "demo-out"
    res = e2e.run_cli(["demo", "--out-dir", str(out_dir)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)
    assert out_dir.is_dir()

    html_files = list(out_dir.rglob("*.html"))
    md_files = list(out_dir.rglob("*.md"))
    json_files = list(out_dir.rglob("*.json"))
    csv_files = list(out_dir.rglob("*.csv"))
    db_files = list(out_dir.rglob("*.db"))

    assert html_files and html_files[0].stat().st_size > 200
    assert md_files and md_files[0].stat().st_size > 50
    assert json_files and json_files[0].stat().st_size > 50
    assert csv_files and csv_files[0].stat().st_size > 50
    assert db_files and db_files[0].stat().st_size > 0

    # Verify HTML has zero external CDN dependencies
    html_text = html_files[0].read_text(encoding="utf-8")
    assert not _EXT_CDN_SCRIPT_RE.search(html_text)
    assert not _EXT_CDN_LINK_RE.search(html_text)

    # Verify JSON contains multiple graded jobs
    data = json.loads(json_files[0].read_text(encoding="utf-8"))
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(data)]
    assert len(items) >= 3
    grades = {i["grade"] for i in items if i["grade"]}
    assert len(grades) >= 2, f"Expected multiple grade tiers in demo output, got {grades}"
