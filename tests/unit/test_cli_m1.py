"""Unit tests for M1 CLI commands (--version, init, profile import/show/validate)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from ai_job_crawler import __version__
from ai_job_crawler.cli import STARTER_CRAWLER_YAML, STARTER_PROFILE_YAML, main
from ai_job_crawler.config import load_config
from ai_job_crawler.profile.parser import load_profile
from tests.conftest import write_test_docx, write_test_pdf_from_text


def test_cli_version() -> None:
    """job-crawler --version exits 0 and prints version string."""
    runner = CliRunner()
    result = runner.invoke(main, ["--version"])
    assert result.exit_code == 0
    assert __version__ in result.output


def test_starter_templates_match_examples_directory(
    example_crawler_config_path: Path,
    example_profile_path: Path,
) -> None:
    """Embedded CLI starter templates remain byte-identical to examples/*.yaml."""
    assert example_crawler_config_path.read_text(encoding="utf-8") == STARTER_CRAWLER_YAML
    assert example_profile_path.read_text(encoding="utf-8") == STARTER_PROFILE_YAML


def test_cli_init_idempotent_and_force(tmp_path: Path) -> None:
    """job-crawler init works from any directory, avoids duplicates, and respects --force."""
    runner = CliRunner()
    work_dir = tmp_path / "workspace"

    res1 = runner.invoke(main, ["init", "--dir", str(work_dir)])
    assert res1.exit_code == 0

    crawler_yaml = work_dir / "crawler.yaml"
    profile_example = work_dir / "profile.example.yaml"
    gitignore = work_dir / ".gitignore"
    assert crawler_yaml.exists()
    assert profile_example.exists()
    assert gitignore.exists()

    # Generated artefacts validate cleanly with real loaders
    cfg = load_config(crawler_yaml)
    assert len(cfg.sources) >= 10
    prof = load_profile(profile_path=profile_example)
    assert prof.name == "Alex Morgan"

    # Mutate crawler.yaml and re-run without --force -> preserved & .gitignore not duplicated
    crawler_yaml.write_text("profile_path: custom.yaml\n", encoding="utf-8")
    gi_before = gitignore.read_text(encoding="utf-8")
    res2 = runner.invoke(main, ["init", "--dir", str(work_dir)])
    assert res2.exit_code == 0
    assert crawler_yaml.read_text(encoding="utf-8") == "profile_path: custom.yaml\n"
    assert gitignore.read_text(encoding="utf-8") == gi_before

    # Re-run with --force -> overwrites starter files
    res3 = runner.invoke(main, ["init", "--dir", str(work_dir), "--force"])
    assert res3.exit_code == 0
    assert "anthropic" in crawler_yaml.read_text(encoding="utf-8")


def test_cli_profile_import_md_pdf_docx_and_merge(
    tmp_path: Path,
    sample_resume_path: Path,
) -> None:
    """job-crawler profile import parses MD, PDF, and DOCX resumes and supports --merge."""
    runner = CliRunner()

    # 1. Markdown import
    md_out = tmp_path / "from_md.yaml"
    res_md = runner.invoke(main, ["profile", "import", str(sample_resume_path), "-o", str(md_out)])
    assert res_md.exit_code == 0
    loaded_md = load_profile(profile_path=md_out)
    assert loaded_md.name == "Alex Morgan"
    assert any(s.name == "ai security" for s in loaded_md.skills)

    # 2. PDF import with --merge override
    pdf_resume = write_test_pdf_from_text(
        tmp_path / "resume.pdf",
        sample_resume_path.read_text(encoding="utf-8"),
    )
    override = tmp_path / "existing.yaml"
    override.write_text("min_salary: 225000\nstrict_remote: true\n", encoding="utf-8")
    pdf_out = tmp_path / "from_pdf.yaml"
    res_pdf = runner.invoke(
        main,
        ["profile", "import", str(pdf_resume), "-o", str(pdf_out), "--merge", str(override)],
    )
    assert res_pdf.exit_code == 0
    loaded_pdf = load_profile(profile_path=pdf_out)
    assert loaded_pdf.min_salary == 225000
    assert loaded_pdf.strict_remote is True

    # 3. DOCX import
    docx_resume = write_test_docx(
        tmp_path / "resume.docx",
        header_text="Devon Reid | Staff Platform Engineer",
        paragraphs=["Skills"],
        tables=[[["Python", "Kubernetes"], ["Terraform", "AWS"]]],
    )
    docx_out = tmp_path / "from_docx.yaml"
    res_docx = runner.invoke(main, ["profile", "import", str(docx_resume), "-o", str(docx_out)])
    assert res_docx.exit_code == 0
    loaded_docx = load_profile(profile_path=docx_out)
    assert {"python", "kubernetes", "terraform", "aws"}.issubset(
        {s.name for s in loaded_docx.skills}
    )


def test_cli_profile_show_json_and_rich(
    example_profile_path: Path,
    sample_resume_path: Path,
) -> None:
    """profile show --json outputs pure valid JSON without ANSI escapes or wrapping."""
    runner = CliRunner()

    res_json = runner.invoke(
        main, ["profile", "show", "--profile", str(example_profile_path), "--json"]
    )
    assert res_json.exit_code == 0
    parsed = json.loads(res_json.output)
    assert parsed["name"] == "Alex Morgan"
    assert parsed["seniority"] == "principal"
    assert len(parsed["profile_hash"]) == 64

    res_resume = runner.invoke(main, ["profile", "show", "--resume", str(sample_resume_path)])
    assert res_resume.exit_code == 0
    assert "Alex Morgan" in res_resume.output


def test_cli_profile_validate_valid_and_invalid(
    tmp_path: Path,
    example_profile_path: Path,
) -> None:
    """profile validate exits 0 for valid profiles and non-zero for invalid/missing files."""
    runner = CliRunner()

    ok = runner.invoke(main, ["profile", "validate", "--profile", str(example_profile_path)])
    assert ok.exit_code == 0
    assert "Profile is valid" in ok.output

    bad_file = tmp_path / "bad_profile.yaml"
    bad_file.write_text("seniority: invalid_level\nmin_salary: -100\n", encoding="utf-8")
    bad = runner.invoke(main, ["profile", "validate", "--profile", str(bad_file)])
    assert bad.exit_code == 1

    missing = runner.invoke(main, ["profile", "validate", "--profile", str(tmp_path / "nope.yaml")])
    assert missing.exit_code == 1
