"""Tier 1 Happy-Path E2E Tests — Area 1: Init & Profile Ingestion (6 tests)."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def test_cli_version_and_help(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-P1: Verify --version outputs semver and --help lists all 14 frozen commands."""
    ver = e2e.run_cli(["--version"], cwd=tmp_path)
    assert ver.returncode == 0, f"stderr={ver.stderr}"
    e2e.assert_no_traceback(ver)
    assert re.search(r"\d+\.\d+\.\d+", ver.stdout + ver.stderr), (
        f"Expected semver in --version output: {ver.stdout!r}"
    )

    hlp = e2e.run_cli(["--help"], cwd=tmp_path)
    assert hlp.returncode == 0, f"stderr={hlp.stderr}"
    e2e.assert_no_traceback(hlp)
    expected_commands = (
        "init",
        "profile",
        "crawl",
        "score",
        "run",
        "list",
        "search",
        "show",
        "mark",
        "export",
        "notify",
        "serve",
        "status",
        "demo",
    )
    for cmd in expected_commands:
        assert cmd in hlp.stdout, f"Missing command {cmd!r} in --help output"


def test_init_scaffolds_workspace_and_gitignore(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-P2: `init --dir` scaffolds valid YAML configs and privacy-safe .gitignore."""
    target = tmp_path / "workspace"
    res = e2e.run_cli(["init", "--dir", str(target)], cwd=tmp_path)
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    crawler_yaml = target / "crawler.yaml"
    profile_example = target / "profile.example.yaml"
    gitignore = target / ".gitignore"

    assert crawler_yaml.is_file(), "Expected crawler.yaml to be created"
    assert profile_example.is_file(), "Expected profile.example.yaml to be created"
    assert gitignore.is_file(), "Expected .gitignore to be created"

    crawler_data = e2e.load_yaml_file(crawler_yaml)
    profile_data = e2e.load_yaml_file(profile_example)
    assert isinstance(crawler_data, dict) and "sources" in crawler_data
    assert isinstance(profile_data, dict) and ("skills" in profile_data or "name" in profile_data)

    gi_text = gitignore.read_text(encoding="utf-8")
    for pattern in ("profile.yaml", ".job_crawler", "*.db", ".env"):
        assert pattern in gi_text, f"Expected privacy rule {pattern!r} in .gitignore"


def test_profile_import_markdown_and_txt(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-P3: `profile import` parses .md and .txt resumes with alias normalisation."""
    md_resume = tmp_path / "resume.md"
    txt_resume = tmp_path / "resume.txt"
    md_resume.write_text(e2e.fixtures.GOLDEN_CANDIDATE_MARKDOWN, encoding="utf-8")
    txt_resume.write_text(e2e.fixtures.GOLDEN_CANDIDATE_TEXT, encoding="utf-8")

    md_out = tmp_path / "profile_md.yaml"
    txt_out = tmp_path / "profile_txt.yaml"

    for src, dst in ((md_resume, md_out), (txt_resume, txt_out)):
        res = e2e.run_cli(["profile", "import", str(src), "-o", str(dst)], cwd=tmp_path)
        assert res.returncode == 0, f"Import failed for {src.name}: {res.stderr}"
        e2e.assert_no_traceback(res)
        assert dst.is_file()

        show = e2e.run_cli(["profile", "show", "--profile", str(dst), "--json"], cwd=tmp_path)
        assert show.returncode == 0, show.stderr
        prof = e2e.parse_json_stdout(show)
        skills = e2e.extract_skill_names(prof)
        for expected in ("python", "kubernetes", "aws", "terraform"):
            assert expected in skills, f"Expected normalised skill {expected!r} in {skills}"
        assert any("application security" in s or "appsec" in s for s in skills), (
            f"Expected appsec normalised skill in {skills}"
        )
        certs = {c.upper() for c in prof.get("certifications", [])}
        assert "CISSP" in certs and "CISM" in certs


def test_profile_import_pdf_and_docx(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-P4: `profile import` extracts skills and certifications from real .pdf & .docx files."""
    pdf_path = tmp_path / "candidate.pdf"
    docx_path = tmp_path / "candidate.docx"
    pdf_path.write_bytes(e2e.fixtures.build_minimal_pdf())
    docx_path.write_bytes(e2e.fixtures.build_minimal_docx())

    for src, label in ((pdf_path, "pdf"), (docx_path, "docx")):
        out_yaml = tmp_path / f"profile_{label}.yaml"
        res = e2e.run_cli(["profile", "import", str(src), "--output", str(out_yaml)], cwd=tmp_path)
        assert res.returncode == 0, f"{label} import failed: {res.stdout}\n{res.stderr}"
        e2e.assert_no_traceback(res)
        assert out_yaml.is_file()

        show = e2e.run_cli(["profile", "show", "--profile", str(out_yaml), "--json"], cwd=tmp_path)
        assert show.returncode == 0, show.stderr
        prof = e2e.parse_json_stdout(show)
        skills = e2e.extract_skill_names(prof)
        assert {"python", "kubernetes", "aws", "terraform"}.issubset(skills), (
            f"{label} missing expected skills: {skills}"
        )
        certs = {c.upper() for c in prof.get("certifications", [])}
        assert "CISSP" in certs


def test_profile_import_merge_overrides_and_validate(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-P5: `--merge` preserves explicit YAML overrides and passes `profile validate`."""
    md_resume = tmp_path / "resume.md"
    md_resume.write_text(e2e.fixtures.GOLDEN_CANDIDATE_MARKDOWN, encoding="utf-8")

    existing_yaml = e2e.make_profile_yaml(
        tmp_path / "existing.yaml",
        overrides={
            "target_titles": ["VP of AI Security"],
            "min_salary": 260000,
            "strict_remote": True,
            "hard_dealbreakers": ["Polygraph clearance"],
        },
    )
    merged_yaml = tmp_path / "merged.yaml"

    res = e2e.run_cli(
        [
            "profile",
            "import",
            str(md_resume),
            "--merge",
            str(existing_yaml),
            "-o",
            str(merged_yaml),
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, f"Merge failed: {res.stderr}"
    e2e.assert_no_traceback(res)

    val = e2e.run_cli(["profile", "validate", "--profile", str(merged_yaml)], cwd=tmp_path)
    assert val.returncode == 0, f"Validate failed: {val.stdout}\n{val.stderr}"
    e2e.assert_no_traceback(val)

    show = e2e.run_cli(["profile", "show", "--profile", str(merged_yaml), "--json"], cwd=tmp_path)
    assert show.returncode == 0, show.stderr
    prof = e2e.parse_json_stdout(show)
    assert "VP of AI Security" in prof.get("target_titles", [])
    assert prof.get("min_salary") == 260000
    assert prof.get("strict_remote") is True
    assert "Polygraph clearance" in prof.get("hard_dealbreakers", [])


def test_profile_show_json_and_deterministic_hash(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T1-P6: `profile show --json` produces stable 64-char SHA-256 hash that reacts to edits."""
    prof_yaml = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    prof_json = tmp_path / "profile.json"
    prof_json.write_text(e2e.fixtures.build_golden_json_profile(), encoding="utf-8")

    r1 = e2e.run_cli(["profile", "show", "--profile", str(prof_yaml), "--json"], cwd=tmp_path)
    r2 = e2e.run_cli(["profile", "show", "--profile", str(prof_yaml), "--json"], cwd=tmp_path)
    rj = e2e.run_cli(["profile", "show", "--profile", str(prof_json), "--json"], cwd=tmp_path)
    assert r1.returncode == 0 and r2.returncode == 0 and rj.returncode == 0

    h1 = e2e.parse_json_stdout(r1).get("profile_hash", "")
    h2 = e2e.parse_json_stdout(r2).get("profile_hash", "")
    hj = e2e.parse_json_stdout(rj).get("profile_hash", "")
    assert _SHA256_RE.match(h1), f"Invalid SHA-256 hash: {h1!r}"
    assert h1 == h2 == hj

    edited_yaml = e2e.make_profile_yaml(
        tmp_path / "profile_edited.yaml",
        overrides={"target_titles": ["Chief AI Security Officer"]},
    )
    r3 = e2e.run_cli(["profile", "show", "--profile", str(edited_yaml), "--json"], cwd=tmp_path)
    assert r3.returncode == 0
    h3 = e2e.parse_json_stdout(r3).get("profile_hash", "")
    assert _SHA256_RE.match(h3) and h3 != h1
