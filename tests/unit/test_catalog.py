"""Unit tests for static GitHub Pages catalog & taxonomy exporter."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from ai_job_crawler.catalog import export_static_catalog, export_taxonomy_json
from ai_job_crawler.cli import main
from ai_job_crawler.demo import run_demo


def test_export_taxonomy_json_contains_canonical_skills(tmp_path: Path) -> None:
    out = export_taxonomy_json(tmp_path / "taxonomy.json")
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert "skills" in data and "python" in data["skills"]
    assert "certifications" in data and "CISM" in data["certifications"]


def test_export_static_catalog_and_empty_db_preservation(tmp_path: Path) -> None:
    demo = run_demo(tmp_path / "demo")
    out_dir = tmp_path / "site_data"

    cat_path, tax_path, count = export_static_catalog(demo.db_path, out_dir)
    assert cat_path.exists() and tax_path.exists()
    assert count == 7
    payload = json.loads(cat_path.read_text(encoding="utf-8"))
    assert payload["total_jobs"] == 7
    assert len(payload["jobs"]) == 7

    # Empty/missing DB must preserve existing catalog.json instead of wiping it
    _, _, preserved_count = export_static_catalog(tmp_path / "missing.db", out_dir)
    assert preserved_count == 7
    assert json.loads(cat_path.read_text(encoding="utf-8"))["total_jobs"] == 7

    # CLI `catalog-export` smoke test
    runner = CliRunner()
    res = runner.invoke(
        main,
        ["catalog-export", "--db", str(demo.db_path), "--out-dir", str(tmp_path / "cli_out")],
    )
    assert res.exit_code == 0, res.output
    assert (tmp_path / "cli_out" / "catalog.json").exists()
    assert (tmp_path / "cli_out" / "taxonomy.json").exists()
