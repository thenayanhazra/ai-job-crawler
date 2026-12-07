"""Pure-stdlib resume & profile fixture generators for offline E2E tests.

Generates genuine PDF 1.4 documents (byte-accurate 20-byte xref table),
genuine OOXML .docx ZIP packages (with [Content_Types].xml, _rels/.rels,
word/_rels/document.xml.rels, word/styles.xml, and word/document.xml),
plus Markdown, plain-text, YAML, JSON, and edge-case/corrupted fixtures.
"""

from __future__ import annotations

import io
import json
import zipfile
from xml.sax.saxutils import escape as xml_escape

GOLDEN_CANDIDATE_LINES: list[str] = [
    "Alex Rivera",
    "Staff AI Security Architect",
    "Remote (US / UK) | 10+ years of security engineering experience",
    "",
    "Summary",
    "Staff AI Security Architect with 10 years leading AI security architecture,",
    "LLM threat modelling, cloud security, and application security (AppSec)",
    "across foundation model labs and cloud-native SaaS platforms.",
    "",
    "Core Skills",
    "Python, Kubernetes (k8s), AWS, Terraform (tf), AI Security,",
    "Threat Modelling, AppSec, Docker, C++, CI/CD, Zero Trust",
    "",
    "Certifications",
    "CISSP, CISM",
    "",
    "Experience",
    "Staff AI Security Architect - Sentinel Cloud AI (2022 - Present)",
    "- Designed LLM prompt-injection defences and agentic security guardrails in Python.",
    "- Hardened multi-region AWS and Kubernetes (k8s) clusters using Terraform (tf).",
    "- Led enterprise threat modelling and application security (AppSec) reviews.",
    "",
    "Senior Security Engineer - Aegis Tech SaaS (2018 - 2022)",
    "- Built automated CI/CD security scanning pipelines and C++ runtime protections.",
    "- Partnered with engineering leadership on cloud security posture management.",
    "",
    "Security Engineer - Nimbus Systems (2016 - 2018)",
    "- Delivered container security, IAM hardening, and vulnerability management.",
]

GOLDEN_CANDIDATE_MARKDOWN: str = """# Alex Rivera
**Staff AI Security Architect** | Remote (US / UK) | 10+ years experience

## Summary
Staff AI Security Architect with 10 years leading AI security architecture,
LLM threat modelling, cloud security, and application security (AppSec)
across foundation model labs and cloud-native SaaS platforms.

## Skills
- Python
- Kubernetes (k8s)
- AWS
- Terraform (tf)
- AI Security
- Threat Modelling
- AppSec
- Docker
- C++
- CI/CD

## Certifications
- CISSP
- CISM

## Experience
### Staff AI Security Architect — Sentinel Cloud AI (2022–Present)
- Designed LLM prompt-injection defences and agentic security guardrails in Python.
- Hardened multi-region AWS and Kubernetes (k8s) clusters using Terraform (tf).
- Led enterprise threat modelling and application security (AppSec) reviews.

### Senior Security Engineer — Aegis Tech SaaS (2018–2022)
- Built automated CI/CD security scanning pipelines and C++ runtime protections.
- Partnered with engineering leadership on cloud security posture management.
"""

GOLDEN_CANDIDATE_TEXT: str = "\n".join(GOLDEN_CANDIDATE_LINES) + "\n"

GOLDEN_PROFILE_DICT: dict = {
    "name": "Alex Rivera",
    "headline": "Staff AI Security Architect",
    "summary": (
        "Staff AI Security Architect with 10 years leading AI security architecture, "
        "LLM threat modelling, cloud security, and application security."
    ),
    "target_titles": [
        "Staff AI Security Architect",
        "Principal Security Architect",
        "Staff AI Security Engineer",
        "Senior Cloud Security Architect",
    ],
    "excluded_titles": [
        "Junior Helpdesk Technician",
        "SOC Tier 1 Analyst",
    ],
    "seniority": "staff",
    "track": "ic",
    "years_experience": 10.0,
    "skills": [
        {"name": "python", "proficiency": 1.0, "must_have": True},
        {"name": "ai security", "proficiency": 1.0, "must_have": False},
        {"name": "threat modelling", "proficiency": 0.95, "must_have": False},
        {"name": "kubernetes", "proficiency": 0.9, "must_have": False},
        {"name": "aws", "proficiency": 0.9, "must_have": False},
        {"name": "terraform", "proficiency": 0.85, "must_have": False},
        {"name": "application security", "proficiency": 0.9, "must_have": False},
        {"name": "docker", "proficiency": 0.8, "must_have": False},
        {"name": "c++", "proficiency": 0.7, "must_have": False},
        {"name": "ci/cd", "proficiency": 0.85, "must_have": False},
    ],
    "certifications": ["CISSP", "CISM"],
    "outcomes_and_projects": [
        "Built enterprise LLM guardrail and prompt-injection evaluation framework",
        "Reduced cloud critical misconfigurations by 80% across AWS and Kubernetes",
    ],
    "domains": [
        {
            "name": "AI Security",
            "keywords": ["llm", "agentic", "prompt injection", "ai security", "guardrails"],
            "weight": 1.5,
        },
        {
            "name": "Cloud Security",
            "keywords": ["aws", "kubernetes", "zero trust", "terraform", "cloud security"],
            "weight": 1.2,
        },
    ],
    "preferred_employer_types": ["ai_lab", "tech_saas", "security_vendor"],
    "avoided_employer_types": ["mssp", "consultancy"],
    "preferred_work_modes": ["remote"],
    "strict_remote": False,
    "preferred_locations": ["Remote", "United States", "United Kingdom", "London", "Europe"],
    "min_salary": 190000,
    "salary_currency": "USD",
    "must_have_keywords": [],
    "soft_exclusions": ["travel 50%", "on-call rotation", "shift work"],
    "hard_dealbreakers": ["TS/SCI clearance"],
    "excluded_companies": ["BlockedCorp"],
}

SHORT_TOKEN_TRAP_RESUME: str = """# Jordan Blake
Security Operations Coordinator

## Summary
A good communicator with strong care for security governance, category analysis,
system architecture reviews, clear incident report writing, and root-cause error
triage across Google Workspace environments.

## Skills
- Python
- AWS
- Docker
"""

SYMBOL_SKILLS_RESUME: str = """# Taylor Morgan
Principal Platform Security Engineer

## Skills
- C++
- CI/CD
- .NET
- k8s
- tf
- appsec
- Python

## Certifications
- CISSP
"""


def _sanitise_pdf_text(text: str) -> str:
    """Convert common Unicode punctuation to WinAnsi-safe ASCII and escape PDF parens."""
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "-",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    ascii_safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return ascii_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_minimal_pdf(lines: list[str] | None = None) -> bytes:
    """Build a valid multi-page PDF 1.4 binary with exact 20-byte xref entries."""
    source_lines = GOLDEN_CANDIDATE_LINES if lines is None else lines
    lines_per_page = 45
    if not source_lines:
        chunks: list[list[str]] = [[]]
    else:
        chunks = [
            source_lines[i : i + lines_per_page]
            for i in range(0, len(source_lines), lines_per_page)
        ]

    # Object numbering:
    # 1: Catalog
    # 2: Pages
    # 3: Font (Helvetica / WinAnsiEncoding)
    # For each page idx k (0..N-1):
    #   page_obj_id = 4 + 2*k
    #   content_obj_id = 5 + 2*k
    num_pages = len(chunks)
    page_ids = [4 + 2 * k for k in range(num_pages)]
    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)

    objects: list[tuple[int, bytes]] = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, f"<< /Type /Pages /Kids [{kids_str}] /Count {num_pages} >>".encode("ascii")),
        (
            3,
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        ),
    ]

    for k, page_lines in enumerate(chunks):
        page_id = 4 + 2 * k
        content_id = 5 + 2 * k
        stream_parts = ["BT", "/F1 11 Tf", "72 740 Td", "14 TL"]
        for line in page_lines:
            escaped = _sanitise_pdf_text(line)
            stream_parts.append(f"({escaped}) Tj")
            stream_parts.append("T*")
        stream_parts.append("ET")
        stream_bytes = ("\n".join(stream_parts) + "\n").encode("latin-1")

        page_dict = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
        content_obj = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream"
        )
        objects.append((page_id, page_dict))
        objects.append((content_id, content_obj))

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")

    offsets: dict[int, int] = {}
    for obj_id, body in objects:
        offsets[obj_id] = buf.tell()
        buf.write(f"{obj_id} 0 obj\n".encode("ascii"))
        buf.write(body)
        buf.write(b"\nendobj\n")

    xref_offset = buf.tell()
    total_objs = len(objects) + 1
    buf.write(f"xref\n0 {total_objs}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for obj_id in range(1, total_objs):
        buf.write(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))

    buf.write(
        (
            f"trailer\n<< /Size {total_objs} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return buf.getvalue()


def build_empty_pdf() -> bytes:
    """Return a structurally valid 1-page PDF containing zero text."""
    return build_minimal_pdf([])


def build_corrupted_pdf() -> bytes:
    """Return truncated/corrupted bytes masquerading as a PDF."""
    return b"%PDF-1.4\n%%CORRUPTED_BINARY_GARBAGE\x00\xff\xfe\x01\x02"


_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml"
    ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml"
    ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

_ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
    Target="word/document.xml"/>
</Relationships>
"""

_DOC_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1"
    Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles"
    Target="styles.xml"/>
</Relationships>
"""

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/>
    <w:basedOn w:val="Normal"/>
  </w:style>
</w:styles>
"""


def build_minimal_docx(
    paragraphs: list[str] | None = None,
    tables: list[list[list[str]]] | None = None,
) -> bytes:
    """Build a valid OOXML .docx archive using pure Python stdlib zipfile."""
    para_list = GOLDEN_CANDIDATE_LINES if paragraphs is None else paragraphs

    body_parts: list[str] = []
    for text in para_list:
        escaped = xml_escape(text)
        body_parts.append(
            f'<w:p><w:pPr><w:pStyle w:val="Normal"/></w:pPr>'
            f'<w:r><w:t xml:space="preserve">{escaped}</w:t></w:r></w:p>'
        )

    if tables:
        for table in tables:
            row_xml: list[str] = []
            for row in table:
                cell_xml = [
                    f'<w:tc><w:p><w:r><w:t xml:space="preserve">{xml_escape(cell)}'
                    f"</w:t></w:r></w:p></w:tc>"
                    for cell in row
                ]
                row_xml.append(f"<w:tr>{''.join(cell_xml)}</w:tr>")
            body_parts.append(f"<w:tbl>{''.join(row_xml)}</w:tbl>")

    body_parts.append("<w:sectPr/>")
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}</w:body>"
        "</w:document>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _ROOT_RELS_XML)
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS_XML)
        zf.writestr("word/styles.xml", _STYLES_XML)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()


def build_empty_docx() -> bytes:
    """Return a structurally valid OOXML .docx with an empty body."""
    return build_minimal_docx([])


def build_corrupted_docx() -> bytes:
    """Return invalid ZIP bytes masquerading as a .docx file."""
    return b"PK\x03\x04corrupted_not_a_valid_ooxml_zip_archive\x00\xff"


def build_golden_json_profile() -> str:
    """Return the canonical golden CandidateProfile serialised as JSON."""
    return json.dumps(GOLDEN_PROFILE_DICT, indent=2) + "\n"
