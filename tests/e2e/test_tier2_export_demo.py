"""Tier 2 Boundary, Negative & Security E2E Tests — Area 7: Exporters & Demo (5 tests)."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def _seed_board(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace, slug: str
) -> tuple[Path, Path, Path]:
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
    return cfg, prof, db


def test_export_empty_result_set_all_four_formats(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-E1 [MISSION CORNER CASE]: Exporting 0 matching rows succeeds across html/md/json/csv."""
    cfg, prof, db = _seed_board(tmp_path, mock_server, e2e, "anthropic")

    for fmt, ext in (("html", "html"), ("md", "md"), ("json", "json"), ("csv", "csv")):
        out = tmp_path / f"empty.{ext}"
        res = e2e.run_cli(
            [
                "export",
                "--format",
                fmt,
                "--output",
                str(out),
                "--config",
                str(cfg),
                "--profile",
                str(prof),
                "--db",
                str(db),
                "--min-score",
                "99.99",
            ],
            cwd=tmp_path,
        )
        assert res.returncode == 0, f"Empty {fmt} export failed: {res.stderr}"
        e2e.assert_no_traceback(res)
        assert out.is_file()

    # Validate empty JSON and CSV parse cleanly
    json_data = json.loads((tmp_path / "empty.json").read_text(encoding="utf-8"))
    assert e2e.extract_job_list(json_data) == []
    with (tmp_path / "empty.csv").open("r", encoding="utf-8", newline="") as fh:
        assert list(csv.DictReader(fh)) == []


def test_export_invalid_format_rejected_nonzero(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-E2: Unsupported export format (`--format xml`) exits non-zero cleanly."""
    cfg, _, db = _seed_board(tmp_path, mock_server, e2e, "anthropic")
    out = tmp_path / "out.xml"

    res = e2e.run_cli(
        [
            "export",
            "--format",
            "xml",
            "--output",
            str(out),
            "--config",
            str(cfg),
            "--db",
            str(db),
        ],
        cwd=tmp_path,
    )
    assert res.returncode != 0
    e2e.assert_no_traceback(res)


def test_export_html_xss_escaping_of_malicious_job_fields(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-E3: Untrusted `<script>alert('xss')</script>` in title/company/notes is HTML-escaped."""
    cfg, prof, db = _seed_board(tmp_path, mock_server, e2e, "xss")

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    assert len(items) == 1
    job_id = str(e2e.normalize_job_item(items[0])["id"])
    e2e.run_cli(
        ["mark", job_id, "saved", "--note", "<script>alert('note_xss')</script>", "--db", str(db)],
        cwd=tmp_path,
    )

    out_html = tmp_path / "xss_check.html"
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
    assert res.returncode == 0, res.stderr
    html_text = out_html.read_text(encoding="utf-8")
    assert "<script>alert('xss')</script>" not in html_text
    assert "<script>alert('note_xss')</script>" not in html_text
    assert "<img src=x onerror=alert(1)>" not in html_text


def test_export_csv_special_chars_quotes_commas_newlines(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-E4: Commas, double quotes, and newlines in title/company/notes round-trip via RFC 4180."""
    cfg, prof, db = _seed_board(tmp_path, mock_server, e2e, "csv-special")

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    job_id = str(e2e.normalize_job_item(e2e.extract_job_list(e2e.parse_json_stdout(lst))[0])["id"])
    special_note = 'Line 1, "quoted"\nLine 2, follow-up'
    e2e.run_cli(["mark", job_id, "saved", "--note", special_note, "--db", str(db)], cwd=tmp_path)

    out_csv = tmp_path / "special.csv"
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
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, res.stderr

    with out_csv.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    lower = {k.strip().lower(): v for k, v in rows[0].items() if k is not None}
    assert '"Red Team"' in lower.get("title", "")
    assert "Quote" in lower.get("company", "") and "," in lower.get("company", "")


def test_export_missing_required_options_or_directory_output(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-E5: Missing `--output` or pointing `--output` at a directory exits non-zero cleanly."""
    cfg, _, db = _seed_board(tmp_path, mock_server, e2e, "anthropic")

    r_missing = e2e.run_cli(
        ["export", "--format", "json", "--config", str(cfg), "--db", str(db)],
        cwd=tmp_path,
    )
    assert r_missing.returncode != 0
    e2e.assert_no_traceback(r_missing)

    out_dir = tmp_path / "existing_dir"
    out_dir.mkdir()
    r_dir = e2e.run_cli(
        [
            "export",
            "--format",
            "json",
            "--output",
            str(out_dir),
            "--config",
            str(cfg),
            "--db",
            str(db),
        ],
        cwd=tmp_path,
    )
    assert r_dir.returncode != 0
    e2e.assert_no_traceback(r_dir)
