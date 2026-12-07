"""Tier 2 Boundary, Negative & Security E2E Tests — Area 1: Profile & Init (6 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def test_profile_import_empty_and_corrupted_resumes(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T2-P1 [MISSION CORNER CASE]: Empty/corrupted .md/.txt/.pdf/.docx fail cleanly."""
    empty_md = tmp_path / "empty.md"
    empty_md.write_text("", encoding="utf-8")
    empty_txt = tmp_path / "empty.txt"
    empty_txt.write_text("   \n\t  ", encoding="utf-8")
    bad_pdf = tmp_path / "corrupted.pdf"
    bad_pdf.write_bytes(e2e.fixtures.build_corrupted_pdf())
    bad_docx = tmp_path / "corrupted.docx"
    bad_docx.write_bytes(e2e.fixtures.build_corrupted_docx())

    for idx, src in enumerate((empty_md, empty_txt, bad_pdf, bad_docx)):
        out = tmp_path / f"out_{idx}.yaml"
        res = e2e.run_cli(["profile", "import", str(src), "-o", str(out)], cwd=tmp_path)
        assert res.returncode != 0, f"Expected non-zero exit for invalid resume {src.name}"
        e2e.assert_no_traceback(res)


def test_profile_import_missing_file_and_unsupported_extension(
    tmp_path: Path, e2e: SimpleNamespace
) -> None:
    """T2-P2: Nonexistent resume path and unsupported extension (.png) exit non-zero cleanly."""
    missing = tmp_path / "does_not_exist.pdf"
    r1 = e2e.run_cli(
        ["profile", "import", str(missing), "-o", str(tmp_path / "a.yaml")],
        cwd=tmp_path,
    )
    assert r1.returncode != 0
    e2e.assert_no_traceback(r1)

    png_file = tmp_path / "avatar.png"
    png_file.write_bytes(b"\x89PNG\r\n\x1a\nfakeimage")
    r2 = e2e.run_cli(
        ["profile", "import", str(png_file), "-o", str(tmp_path / "b.yaml")],
        cwd=tmp_path,
    )
    assert r2.returncode != 0
    e2e.assert_no_traceback(r2)


def test_profile_validate_invalid_yaml_and_schema_violations(
    tmp_path: Path, e2e: SimpleNamespace
) -> None:
    """T2-P3 [MISSION CORNER CASE]: Malformed YAML, bad proficiency, bad enum, negative salary."""
    bad_yaml = tmp_path / "syntax.yaml"
    bad_yaml.write_text("name: [unclosed\n  skills: : broken", encoding="utf-8")

    low_prof = e2e.make_profile_yaml(
        tmp_path / "low_prof.yaml",
        overrides={"skills": [{"name": "python", "proficiency": 0.0, "must_have": False}]},
    )
    high_prof = e2e.make_profile_yaml(
        tmp_path / "high_prof.yaml",
        overrides={"skills": [{"name": "python", "proficiency": 1.5, "must_have": False}]},
    )
    bad_enum = e2e.make_profile_yaml(
        tmp_path / "bad_enum.yaml",
        overrides={"preferred_work_modes": ["teleport"]},
    )
    neg_salary = e2e.make_profile_yaml(
        tmp_path / "neg_salary.yaml",
        overrides={"min_salary": -5000},
    )

    for candidate in (bad_yaml, low_prof, high_prof, bad_enum, neg_salary):
        res = e2e.run_cli(["profile", "validate", "--profile", str(candidate)], cwd=tmp_path)
        assert res.returncode != 0, f"Expected validation failure for {candidate.name}"
        e2e.assert_no_traceback(res)


def test_taxonomy_short_token_no_false_positives_go_c_r(
    tmp_path: Path, e2e: SimpleNamespace
) -> None:
    """T2-P4 [MISSION CORNER CASE]: English prose words must not false-positive as go/c/r."""
    trap_md = tmp_path / "trap.md"
    trap_md.write_text(e2e.fixtures.SHORT_TOKEN_TRAP_RESUME, encoding="utf-8")
    out_yaml = tmp_path / "trap_profile.yaml"

    imp = e2e.run_cli(["profile", "import", str(trap_md), "-o", str(out_yaml)], cwd=tmp_path)
    assert imp.returncode == 0, imp.stderr
    show = e2e.run_cli(["profile", "show", "--profile", str(out_yaml), "--json"], cwd=tmp_path)
    assert show.returncode == 0, show.stderr

    skills = e2e.extract_skill_names(e2e.parse_json_stdout(show))
    assert "python" in skills and "aws" in skills
    for forbidden in ("go", "golang", "c", "r"):
        assert forbidden not in skills, (
            f"False-positive short-token skill {forbidden!r} extracted from prose: {skills}"
        )


def test_taxonomy_symbol_skills_cpp_cicd_dotnet_boundary_match(
    tmp_path: Path, e2e: SimpleNamespace
) -> None:
    """T2-P5 [MISSION CORNER CASE]: Symbol skills C++, CI/CD, and .NET extract cleanly."""
    sym_md = tmp_path / "symbols.md"
    sym_md.write_text(e2e.fixtures.SYMBOL_SKILLS_RESUME, encoding="utf-8")
    out_yaml = tmp_path / "sym_profile.yaml"

    imp = e2e.run_cli(["profile", "import", str(sym_md), "-o", str(out_yaml)], cwd=tmp_path)
    assert imp.returncode == 0, imp.stderr
    show = e2e.run_cli(["profile", "show", "--profile", str(out_yaml), "--json"], cwd=tmp_path)
    assert show.returncode == 0, show.stderr

    skills = e2e.extract_skill_names(e2e.parse_json_stdout(show))
    assert "c++" in skills, f"Expected 'c++' in {skills}"
    assert "ci/cd" in skills, f"Expected 'ci/cd' in {skills}"
    assert any(s in skills for s in (".net", "dotnet")), f"Expected '.net' in {skills}"


def test_init_preserves_existing_config_unless_force(tmp_path: Path, e2e: SimpleNamespace) -> None:
    """T2-P6: `init` preserves existing crawler.yaml without `--force` and overwrites with it."""
    ws = tmp_path / "ws"
    ws.mkdir()
    crawler_yaml = ws / "crawler.yaml"
    sentinel = "# CUSTOM_USER_SENTINEL\nprofile_path: custom.yaml\n"
    crawler_yaml.write_text(sentinel, encoding="utf-8")

    r_keep = e2e.run_cli(["init", "--dir", str(ws)], cwd=tmp_path)
    assert r_keep.returncode == 0, r_keep.stderr
    assert "CUSTOM_USER_SENTINEL" in crawler_yaml.read_text(encoding="utf-8")

    r_force = e2e.run_cli(["init", "--dir", str(ws), "--force"], cwd=tmp_path)
    assert r_force.returncode == 0, r_force.stderr
    assert "CUSTOM_USER_SENTINEL" not in crawler_yaml.read_text(encoding="utf-8")
    parsed = e2e.load_yaml_file(crawler_yaml)
    assert isinstance(parsed, dict) and "sources" in parsed
