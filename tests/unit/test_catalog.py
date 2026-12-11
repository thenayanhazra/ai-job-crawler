"""Unit tests for static GitHub Pages catalog & taxonomy exporter."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from ai_job_crawler.catalog import export_static_catalog, export_taxonomy_json
from ai_job_crawler.cli import main
from ai_job_crawler.config import load_config
from ai_job_crawler.demo import run_demo
from ai_job_crawler.models import NormalizedJob, WorkMode
from ai_job_crawler.storage import JobRepository

_REPO_ROOT = Path(__file__).resolve().parents[2]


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

    # CLI `catalog-export` smoke test with --max-per-source
    runner = CliRunner()
    res = runner.invoke(
        main,
        [
            "catalog-export",
            "--db",
            str(demo.db_path),
            "--out-dir",
            str(tmp_path / "cli_out"),
            "--max-jobs",
            "500",
            "--max-per-source",
            "50",
        ],
    )
    assert res.exit_code == 0, res.output
    assert (tmp_path / "cli_out" / "catalog.json").exists()
    assert (tmp_path / "cli_out" / "taxonomy.json").exists()


def test_export_static_catalog_balances_high_volume_sources(tmp_path: Path) -> None:
    db_path = tmp_path / "balanced.db"
    repo = JobRepository(db_path)
    try:
        # Insert 10 roles from one huge board and 2 from a boutique board
        for idx in range(10):
            repo.upsert_job(
                NormalizedJob(
                    source_name="mega_board",
                    source_type="greenhouse",
                    external_id=f"mega-{idx}",
                    canonical_url=f"https://example.com/mega/{idx}",
                    content_hash=f"mega-hash-{idx}",
                    company="MegaCorp",
                    title=f"Staff Engineer {idx}",
                    work_mode=WorkMode.REMOTE,
                    description_text="Python Kubernetes AWS role.",
                )
            )
        for idx in range(2):
            repo.upsert_job(
                NormalizedJob(
                    source_name="boutique_ai",
                    source_type="ashby",
                    external_id=f"boutique-{idx}",
                    canonical_url=f"https://example.com/boutique/{idx}",
                    content_hash=f"boutique-hash-{idx}",
                    company="BoutiqueAI",
                    title=f"AI Security Architect {idx}",
                    work_mode=WorkMode.REMOTE,
                    description_text="AI security LLM governance role.",
                )
            )
    finally:
        repo.close()

    out_dir = tmp_path / "balanced_out"
    cat_path, _, count = export_static_catalog(db_path, out_dir, max_jobs=10, max_per_source=3)
    assert count == 5  # 3 capped from mega_board + 2 from boutique_ai
    payload = json.loads(cat_path.read_text(encoding="utf-8"))
    assert payload["sources"]["mega_board"] == 3
    assert payload["sources"]["boutique_ai"] == 2


def test_pages_catalog_yaml_validates_cleanly() -> None:
    cfg_path = _REPO_ROOT / "examples" / "pages_catalog.yaml"
    assert cfg_path.exists()
    cfg = load_config(cfg_path)
    enabled = [s for s in cfg.sources if s.enabled]
    assert len(enabled) >= 35
    source_types = {s.type for s in enabled}
    assert {"greenhouse", "ashby", "workable", "lever", "smartrecruiters"}.issubset(source_types)
