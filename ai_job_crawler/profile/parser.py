"""Multi-format resume and structured profile parsers (.pdf, .docx, .md, .txt, .yaml, .json).

This module imports only ``ai_job_crawler.models``, ``ai_job_crawler.profile.taxonomy``,
``ai_job_crawler.profile.extractor``, ``PyYAML``, ``pypdf``, ``python-docx``,
``pydantic``, and the Python standard library.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from zipfile import BadZipFile

import yaml
from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import ValidationError
from pypdf import PdfReader
from pypdf.errors import DependencyError, FileNotDecryptedError, PdfReadError, PdfStreamError

from ai_job_crawler.models import CandidateProfile
from ai_job_crawler.profile.extractor import (
    canonicalise_skill_entries,
    compute_profile_hash,
    extract_profile_from_text,
    merge_profiles,
    normalize_text,
)
from ai_job_crawler.profile.taxonomy import SkillTaxonomy


class ProfileParseError(ValueError):
    """Raised when a resume or structured profile cannot be read, decoded, or validated."""


SUPPORTED_RESUME_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".docx", ".md", ".markdown", ".txt"}
)
SUPPORTED_STRUCTURED_EXTENSIONS: frozenset[str] = frozenset({".yaml", ".yml", ".json"})
SUPPORTED_EXTENSIONS: frozenset[str] = (
    SUPPORTED_RESUME_EXTENSIONS | SUPPORTED_STRUCTURED_EXTENSIONS
)

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|mailto:|/)[^)]+\)")
_MD_BOLD_RE = re.compile(r"\*\*([^\n*]+?)\*\*")
_MD_UNDER_BOLD_RE = re.compile(r"__([^\n_]+?)__")
_MD_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")


def _decode_bytes(raw: bytes, path: Path) -> str:
    """Decode raw bytes via UTF-8 (with BOM) -> cp1252 -> latin-1 fallback chain."""
    if not raw:
        raise ProfileParseError(f"File is empty: '{path}'.")
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _clean_markdown(text: str) -> str:
    """Strip inline Markdown formatting while preserving headings and symbol-bearing skills."""
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _MD_BOLD_RE.sub(r"\1", cleaned)
    cleaned = _MD_UNDER_BOLD_RE.sub(r"\1", cleaned)
    cleaned = _MD_INLINE_CODE_RE.sub(r"\1", cleaned)
    return cleaned


def _read_pdf(path: Path) -> str:
    """Extract and normalise text from a PDF file via ``pypdf.PdfReader``."""
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                result = reader.decrypt("")
                if not result:
                    raise ProfileParseError(f"PDF '{path}' is encrypted and cannot be parsed.")
            except ProfileParseError:
                raise
            except (FileNotDecryptedError, DependencyError, Exception) as exc:
                raise ProfileParseError(
                    f"PDF '{path}' is encrypted and cannot be parsed: {exc}"
                ) from exc
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except ProfileParseError:
        raise
    except (
        PdfReadError,
        PdfStreamError,
        FileNotDecryptedError,
        DependencyError,
        ValueError,
        EOFError,
        KeyError,
        OSError,
    ) as exc:
        raise ProfileParseError(f"Failed to read PDF '{path}': {exc}") from exc

    joined = "\n\n".join(page for page in pages if page)
    normalised = normalize_text(joined)
    if not normalised:
        raise ProfileParseError(
            f"No extractable text found in PDF '{path}' (file may be empty or scanned images)."
        )
    return normalised


def _extract_table_lines(table: Table) -> list[str]:
    """Extract text from a Word table, deduplicating merged cells and handling nested tables."""
    lines: list[str] = []
    seen_tcs: set[Any] = set()

    for row in table.rows:
        row_cells: list[str] = []
        for cell in row.cells:
            tc = cell._tc
            if tc in seen_tcs:
                continue
            seen_tcs.add(tc)

            cell_parts: list[str] = []
            for para in cell.paragraphs:
                text = para.text.strip()
                if text:
                    cell_parts.append(text)
            for nested in cell.tables:
                cell_parts.extend(_extract_table_lines(nested))
            if cell_parts:
                row_cells.append("\n".join(cell_parts))

        if not row_cells:
            continue
        if len(row_cells) >= 2 and all("\n" not in cell and len(cell) <= 80 for cell in row_cells):
            lines.append(" | ".join(row_cells))
        else:
            lines.extend(row_cells)

    return lines


def _read_docx(path: Path) -> str:
    """Extract and normalise text from a DOCX document preserving paragraph and table order."""
    try:
        doc = Document(str(path))
    except (PackageNotFoundError, BadZipFile, KeyError, ValueError, OSError) as exc:
        raise ProfileParseError(f"Failed to read DOCX '{path}': {exc}") from exc

    body_lines: list[str] = []
    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para_text = Paragraph(child, doc).text.strip()
            if para_text:
                body_lines.append(para_text)
        elif isinstance(child, CT_Tbl):
            body_lines.extend(_extract_table_lines(Table(child, doc)))

    body_set = {line.strip().lower() for line in body_lines}
    header_lines: list[str] = []
    seen_headers: set[str] = set()
    for section in doc.sections:
        for para in section.header.paragraphs:
            text = para.text.strip()
            key = text.lower()
            if text and key not in body_set and key not in seen_headers:
                seen_headers.add(key)
                header_lines.append(text)

    combined = "\n".join([*header_lines, *body_lines])
    normalised = normalize_text(combined)
    if not normalised:
        raise ProfileParseError(f"No extractable text found in DOCX '{path}'.")
    return normalised


def parse_resume_file(path: Path | str) -> str:
    """Parse a resume file (``.pdf``, ``.docx``, ``.md``, ``.markdown``, ``.txt``) to clean text."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Resume file not found: '{file_path}'.")
    if not file_path.is_file():
        raise ProfileParseError(f"Path is not a regular file: '{file_path}'.")

    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_RESUME_EXTENSIONS:
        raise ProfileParseError(
            f"Unsupported resume format '{suffix}' for '{file_path}'. "
            f"Supported formats: {', '.join(sorted(SUPPORTED_RESUME_EXTENSIONS))}."
        )

    if suffix == ".pdf":
        return _read_pdf(file_path)
    if suffix == ".docx":
        return _read_docx(file_path)

    decoded = _decode_bytes(file_path.read_bytes(), file_path)
    if suffix in {".md", ".markdown"}:
        decoded = _clean_markdown(decoded)
    normalised = normalize_text(decoded)
    if not normalised:
        raise ProfileParseError(f"No extractable text found in '{file_path}'.")
    return normalised


def _coerced_profile_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Apply friendly pre-validation coercion for hand-edited YAML/JSON profiles."""
    coerced = dict(raw)

    if isinstance(coerced.get("skills"), list):
        coerced["skills"] = [
            {"name": item} if isinstance(item, str) else item for item in coerced["skills"]
        ]
    if isinstance(coerced.get("domains"), list):
        coerced["domains"] = [
            {"name": item} if isinstance(item, str) else item for item in coerced["domains"]
        ]

    for enum_key in ("seniority", "track"):
        if isinstance(coerced.get(enum_key), str):
            coerced[enum_key] = coerced[enum_key].strip().lower()

    for list_enum_key in (
        "preferred_work_modes",
        "preferred_employer_types",
        "avoided_employer_types",
    ):
        val = coerced.get(list_enum_key)
        if isinstance(val, str):
            coerced[list_enum_key] = [val.strip().lower()]
        elif isinstance(val, list):
            coerced[list_enum_key] = [
                item.strip().lower() if isinstance(item, str) else item for item in val
            ]

    if isinstance(coerced.get("salary_currency"), str):
        coerced["salary_currency"] = coerced["salary_currency"].strip().upper()

    return coerced


def _format_validation_error(exc: ValidationError, path: Path) -> str:
    """Format a Pydantic ``ValidationError`` into a clear human-readable message."""
    lines = [f"Invalid profile schema in '{path}':"]
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()))
        msg = err.get("msg", "validation error")
        lines.append(f"  - {loc or '<root>'}: {msg}")
    return "\n".join(lines)


def read_structured_profile_raw(path: Path | str) -> dict[str, Any]:
    """Read and parse raw mapping data from a YAML or JSON profile file."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"Profile file not found: '{file_path}'.")
    if not file_path.is_file():
        raise ProfileParseError(f"Path is not a regular file: '{file_path}'.")

    suffix = file_path.suffix.lower()
    if suffix not in SUPPORTED_STRUCTURED_EXTENSIONS:
        raise ProfileParseError(
            f"Unsupported structured profile format '{suffix}' for '{file_path}'."
        )

    text = _decode_bytes(file_path.read_bytes(), file_path)
    try:
        raw = json.loads(text) if suffix == ".json" else yaml.safe_load(text)
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ProfileParseError(f"Failed to parse '{file_path}': {exc}") from exc

    if not isinstance(raw, dict):
        raise ProfileParseError(f"Profile file '{file_path}' must contain a mapping/object.")
    return raw


def parse_structured_profile(
    path: Path | str,
    taxonomy: SkillTaxonomy | None = None,
) -> tuple[CandidateProfile, set[str]]:
    """Parse and validate a YAML or JSON profile file, returning ``(profile, explicit_fields)``."""
    file_path = Path(path)
    raw = read_structured_profile_raw(file_path)
    explicit_fields = set(raw.keys()) & set(CandidateProfile.model_fields.keys())
    coerced = _coerced_profile_payload(raw)

    try:
        profile = CandidateProfile.model_validate(coerced)
    except ValidationError as exc:
        raise ProfileParseError(_format_validation_error(exc, file_path)) from exc

    tax = taxonomy or SkillTaxonomy.default()
    profile.skills = canonicalise_skill_entries(profile.skills, tax)
    profile.profile_hash = compute_profile_hash(profile)
    return profile, explicit_fields


def load_profile(
    profile_path: Path | str | None = None,
    resume_path: Path | str | None = None,
    taxonomy: SkillTaxonomy | None = None,
) -> CandidateProfile:
    """Load a ``CandidateProfile`` from a structured profile, a resume, or both merged."""
    if profile_path is None and resume_path is None:
        raise ProfileParseError("At least one of 'profile_path' or 'resume_path' must be provided.")

    tax = taxonomy or SkillTaxonomy.default()
    prof_path = Path(profile_path) if profile_path is not None else None
    res_path = Path(resume_path) if resume_path is not None else None

    if prof_path is not None:
        if not prof_path.exists():
            raise FileNotFoundError(f"Profile file not found: '{prof_path}'.")
        if not prof_path.is_file():
            raise ProfileParseError(f"Profile path is not a file: '{prof_path}'.")

    if res_path is not None:
        if not res_path.exists():
            raise FileNotFoundError(f"Resume file not found: '{res_path}'.")
        if not res_path.is_file():
            raise ProfileParseError(f"Resume path is not a file: '{res_path}'.")

    # Flow 1: Resume only
    if prof_path is None and res_path is not None:
        text = parse_resume_file(res_path)
        return extract_profile_from_text(text, taxonomy=tax)

    # Flow 2: Profile only (with convenience fallback if a resume file is passed to profile_path)
    assert prof_path is not None
    if res_path is None:
        suffix = prof_path.suffix.lower()
        if suffix in SUPPORTED_STRUCTURED_EXTENSIONS:
            profile, _ = parse_structured_profile(prof_path, taxonomy=tax)
            return profile
        if suffix in SUPPORTED_RESUME_EXTENSIONS:
            text = parse_resume_file(prof_path)
            return extract_profile_from_text(text, taxonomy=tax)
        raise ProfileParseError(
            f"Unsupported profile format '{suffix}' for '{prof_path}'. "
            f"Supported formats: {', '.join(sorted(SUPPORTED_EXTENSIONS))}."
        )

    # Flow 3: Dual (Resume + structured override)
    resume_text = parse_resume_file(res_path)
    inferred = extract_profile_from_text(resume_text, taxonomy=tax)
    explicit, explicit_fields = parse_structured_profile(prof_path, taxonomy=tax)
    return merge_profiles(inferred, explicit, explicit_fields=explicit_fields, taxonomy=tax)
