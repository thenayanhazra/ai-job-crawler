"""Shared pytest fixtures and programmatic PDF/DOCX builders for unit tests.

Zero binary blobs are checked into git: genuine PDF 1.4 and DOCX files are built
programmatically in ``tmp_path`` for deterministic, offline parser verification.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from ai_job_crawler.profile.taxonomy import SkillTaxonomy

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"


def build_minimal_pdf(pages: list[list[str]]) -> bytes:
    """Build a standards-compliant PDF 1.4 byte stream readable by ``pypdf.PdfReader``."""

    def _escape(text: str) -> bytes:
        raw = text.encode("cp1252", errors="replace")
        return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

    if not pages:
        pages = [[]]

    objects: list[bytes] = []
    page_ids = [4 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{pid} 0 R" for pid in page_ids)

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("ascii"))
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )

    for i, lines in enumerate(pages):
        content_id = 5 + 2 * i
        if lines:
            parts = [b"BT", b"/F1 11 Tf", b"50 750 Td", b"14 TL"]
            for idx, line in enumerate(lines):
                if idx > 0:
                    parts.append(b"T*")
                parts.append(b"(" + _escape(line) + b") Tj")
            parts.append(b"ET")
            stream = b"\n".join(parts) + b"\n"
        else:
            stream = b"BT\nET\n"

        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode("ascii")
        )
        objects.append(
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream"
        )

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{obj_num} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")

    xref_offset = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
        .encode("ascii")
    )
    return bytes(buf)


def write_test_pdf(path: Path, pages: list[list[str]]) -> Path:
    """Write a genuine PDF 1.4 file to ``path`` and return it."""
    path.write_bytes(build_minimal_pdf(pages))
    return path


def write_test_pdf_from_text(path: Path, text: str, lines_per_page: int = 45) -> Path:
    """Split ``text`` across pages and write a genuine PDF 1.4 file."""
    all_lines = text.splitlines()
    pages = [
        all_lines[i : i + lines_per_page]
        for i in range(0, max(1, len(all_lines)), lines_per_page)
    ]
    return write_test_pdf(path, pages)


def write_test_docx(
    path: Path,
    *,
    header_text: str | None = None,
    paragraphs: list[str] | None = None,
    tables: list[list[list[str]]] | None = None,
    merge_first_row: bool = False,
    nested_table_cell: list[list[str]] | None = None,
) -> Path:
    """Create a genuine DOCX file containing optional header, paragraphs, and tables."""
    doc = Document()
    if header_text:
        doc.sections[0].header.paragraphs[0].text = header_text

    for para in paragraphs or []:
        doc.add_paragraph(para)

    for tbl_idx, rows in enumerate(tables or []):
        if not rows:
            continue
        col_count = max(len(r) for r in rows)
        table = doc.add_table(rows=len(rows), cols=col_count)
        for r_idx, row_vals in enumerate(rows):
            for c_idx, val in enumerate(row_vals):
                table.rows[r_idx].cells[c_idx].text = val
        if merge_first_row and col_count >= 2:
            merged = table.rows[0].cells[0].merge(table.rows[0].cells[1])
            merged.text = rows[0][0]
        if tbl_idx == 0 and nested_table_cell and len(rows) >= 1:
            target_cell = table.rows[-1].cells[-1]
            n_cols = max(len(r) for r in nested_table_cell)
            nested = target_cell.add_table(rows=len(nested_table_cell), cols=n_cols)
            for nr, nvals in enumerate(nested_table_cell):
                for nc, nval in enumerate(nvals):
                    nested.rows[nr].cells[nc].text = nval

    doc.save(str(path))
    return path


@pytest.fixture
def taxonomy() -> SkillTaxonomy:
    """Return the default bundled ``SkillTaxonomy`` instance."""
    return SkillTaxonomy.default()


@pytest.fixture
def sample_resume_path() -> Path:
    """Return the repository's sample Markdown resume path."""
    return EXAMPLES_DIR / "sample_resume.md"


@pytest.fixture
def example_profile_path() -> Path:
    """Return the repository's example YAML profile path."""
    return EXAMPLES_DIR / "profile.example.yaml"


@pytest.fixture
def example_crawler_config_path() -> Path:
    """Return the repository's example crawler YAML config path."""
    return EXAMPLES_DIR / "crawler.example.yaml"
