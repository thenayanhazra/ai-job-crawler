"""Unit tests for ai_job_crawler.profile.parser (.pdf, .docx, .md, .txt, .yaml, .json)."""

from __future__ import annotations

import ast
import json
import sys
import zipfile
from pathlib import Path

import pytest

from ai_job_crawler.models import SeniorityLevel, WorkMode
from ai_job_crawler.profile.parser import (
    ProfileParseError,
    load_profile,
    parse_resume_file,
    parse_structured_profile,
)
from tests.conftest import write_test_docx, write_test_pdf, write_test_pdf_from_text


def test_profile_package_import_hygiene() -> None:
    """ai_job_crawler/profile/* must only import allowed dependencies."""
    profile_dir = Path(__file__).resolve().parents[2] / "ai_job_crawler" / "profile"
    allowed_roots = set(sys.stdlib_module_names) | {
        "ai_job_crawler",
        "pydantic",
        "yaml",
        "pypdf",
        "docx",
    }
    allowed_internal = {
        "ai_job_crawler.models",
        "ai_job_crawler.config",
        "ai_job_crawler.profile",
        "ai_job_crawler.profile.taxonomy",
        "ai_job_crawler.profile.extractor",
        "ai_job_crawler.profile.parser",
    }

    for py_file in profile_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] in allowed_roots
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root in allowed_roots, f"Forbidden import {node.module} in {py_file.name}"
                if root == "ai_job_crawler":
                    assert node.module in allowed_internal, (
                        f"Forbidden internal import {node.module} in {py_file.name}"
                    )


def test_parse_genuine_pdf_single_and_multipage(tmp_path: Path) -> None:
    """Genuine PDF 1.4 files (single and multi-page) extract cleanly via pypdf."""
    pdf_path = write_test_pdf(
        tmp_path / "resume.pdf",
        [
            [
                "Samira Patel | Staff Security Engineer",
                "Summary",
                "10+ years securing cloud infrastructure (AWS, k8s) and Python services.",
            ],
            [
                "Technical Skills",
                "Python, Rust, Kubernetes, Terraform, C++, CI/CD",
                "Certifications",
                "CISSP, CKA",
            ],
        ],
    )
    text = parse_resume_file(pdf_path)
    assert "Samira Patel" in text
    assert "Kubernetes" in text
    assert "CISSP" in text

    profile = load_profile(resume_path=pdf_path)
    skill_names = {s.name for s in profile.skills}
    assert {"python", "rust", "kubernetes", "terraform", "c++", "ci/cd"}.issubset(skill_names)
    assert "CISSP" in profile.certifications
    assert profile.years_experience == pytest.approx(10.0)


def test_parse_pdf_rejects_corrupt_and_empty_text(tmp_path: Path) -> None:
    """Corrupt or image-only (empty-stream) PDFs raise ProfileParseError."""
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"%PDF-1.4\nnot actually a valid pdf stream")
    with pytest.raises(ProfileParseError):
        parse_resume_file(corrupt)

    empty_pdf = write_test_pdf(tmp_path / "scanned.pdf", [[]])
    with pytest.raises(ProfileParseError, match="No extractable text"):
        parse_resume_file(empty_pdf)


def test_parse_genuine_docx_preserves_order_and_deduplicates_merged_cells(tmp_path: Path) -> None:
    """DOCX reader extracts headers, paragraphs, tables, nested tables, and merged cells."""
    docx_path = write_test_docx(
        tmp_path / "resume.docx",
        header_text="Jordan Lee | Principal Cloud Security Architect",
        paragraphs=[
            "Summary",
            "Security architect with 9 years of experience in AWS and AI Security.",
            "Skills",
        ],
        tables=[
            [
                ["Core Skills Banner", "Core Skills Banner"],
                ["Python", "Kubernetes"],
                ["Terraform", "OPA"],
            ]
        ],
        merge_first_row=True,
        nested_table_cell=[["Nested: Rust", "CI/CD"]],
    )
    text = parse_resume_file(docx_path)
    assert "Jordan Lee" in text
    assert text.count("Core Skills Banner") == 1  # merged cell deduplicated!
    assert text.index("Skills") < text.index("Python | Kubernetes")
    assert "Nested: Rust" in text

    profile = load_profile(resume_path=docx_path)
    skills = {s.name for s in profile.skills}
    expected = {"python", "kubernetes", "terraform", "opa", "rust", "ci/cd", "aws", "ai security"}
    assert expected.issubset(skills)


def test_parse_docx_rejects_corrupt_archives(tmp_path: Path) -> None:
    """Non-zip or malformed DOCX archives raise ProfileParseError."""
    not_zip = tmp_path / "bad.docx"
    not_zip.write_bytes(b"plain text masquerading as docx")
    with pytest.raises(ProfileParseError):
        parse_resume_file(not_zip)

    empty_zip = tmp_path / "missing_doc.docx"
    with zipfile.ZipFile(empty_zip, "w") as zf:
        zf.writestr("dummy.txt", "hello")
    with pytest.raises(ProfileParseError):
        parse_resume_file(empty_zip)


def test_parse_markdown_and_txt_encodings(tmp_path: Path, sample_resume_path: Path) -> None:
    """Markdown inline cleanup and UTF-8 BOM / cp1252 smart-quote decoding work cleanly."""
    md_text = parse_resume_file(sample_resume_path)
    assert "Alex Morgan" in md_text
    assert "**Core:**" not in md_text  # bold stripped
    assert "C++" in md_text  # symbol-bearing skill preserved

    # UTF-8 with BOM + cp1252 smart quotes
    cp1252_txt = tmp_path / "resume_cp1252.txt"
    cp1252_txt.write_bytes(
        "Taylor Swift-Dev\r\nSkills: Python, \x93AI Security\x94 \x96 AWS\r\n".encode("latin-1")
    )
    decoded = parse_resume_file(cp1252_txt)
    assert '"AI Security" - AWS' in decoded

    bom_txt = tmp_path / "resume_bom.txt"
    bom_txt.write_bytes("\ufeffRiley Chen\nSkills: Rust, Docker\n".encode("utf-8"))
    assert parse_resume_file(bom_txt).startswith("Riley Chen")


def test_parse_structured_yaml_json_and_errors(tmp_path: Path) -> None:
    """YAML and JSON profiles handle shorthand skills, mixed-case enums, alias dedup, and errors."""
    yml = tmp_path / "profile.yaml"
    yml.write_text(
        """
name: "Casey Kim"
seniority: "Principal"
track: "Hybrid"
preferred_work_modes: "Remote"
salary_currency: "gbp"
skills:
  - "k8s"
  - name: "Kubernetes"
    proficiency: 0.95
    must_have: true
  - "Python"
""",
        encoding="utf-8",
    )
    profile, explicit_fields = parse_structured_profile(yml)
    assert profile.seniority == SeniorityLevel.PRINCIPAL
    assert profile.preferred_work_modes == [WorkMode.REMOTE]
    assert profile.salary_currency == "GBP"
    assert "skills" in explicit_fields
    k8s = [s for s in profile.skills if s.name == "kubernetes"]
    assert len(k8s) == 1
    assert k8s[0].proficiency == 1.0  # max(default 1.0 from "k8s", 0.95)
    assert k8s[0].must_have is True

    jsn = tmp_path / "profile.json"
    jsn.write_text(
        json.dumps({"name": "Dana Park", "skills": ["tf", "aws"], "min_salary": 160000}),
        encoding="utf-8",
    )
    json_prof, _ = parse_structured_profile(jsn)
    assert {s.name for s in json_prof.skills} == {"terraform", "aws"}
    assert json_prof.min_salary == 160000

    # Error cases
    with pytest.raises(FileNotFoundError):
        load_profile(profile_path=tmp_path / "missing.yaml")
    with pytest.raises(ProfileParseError):
        load_profile(profile_path=tmp_path)
    with pytest.raises(ProfileParseError):
        load_profile()

    unsupported = tmp_path / "resume.rtf"
    unsupported.write_text("rtf content", encoding="utf-8")
    with pytest.raises(ProfileParseError, match="Unsupported"):
        parse_resume_file(unsupported)

    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    with pytest.raises(ProfileParseError, match="empty"):
        parse_resume_file(empty)

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("name: [unclosed", encoding="utf-8")
    with pytest.raises(ProfileParseError):
        parse_structured_profile(bad_yaml)

    bad_schema = tmp_path / "invalid_schema.yaml"
    bad_schema.write_text("min_salary: -50\nseniority: wizard\n", encoding="utf-8")
    with pytest.raises(ProfileParseError, match="Invalid profile schema"):
        parse_structured_profile(bad_schema)


def test_load_profile_dual_mode_and_examples(
    tmp_path: Path,
    sample_resume_path: Path,
    example_profile_path: Path,
) -> None:
    """Dual loading merges explicit YAML over resume; repository examples load cleanly."""
    example_prof = load_profile(profile_path=example_profile_path)
    assert example_prof.name == "Alex Morgan"
    assert len(example_prof.profile_hash) == 64

    pdf_resume = write_test_pdf_from_text(
        tmp_path / "sample.pdf",
        sample_resume_path.read_text(encoding="utf-8"),
    )
    override_yaml = tmp_path / "override.yaml"
    override_yaml.write_text(
        """
min_salary: 210000
strict_remote: true
hard_dealbreakers:
  - "on-site only"
""",
        encoding="utf-8",
    )
    merged = load_profile(profile_path=override_yaml, resume_path=pdf_resume)
    assert merged.min_salary == 210000
    assert merged.strict_remote is True
    assert merged.hard_dealbreakers == ["on-site only"]
    # Resume-inferred fields preserved when omitted in override YAML
    assert merged.raw_resume_text != ""
    assert any(s.name == "ai security" for s in merged.skills)
