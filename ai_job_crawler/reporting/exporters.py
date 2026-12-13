"""Interactive HTML, Markdown digest, JSON, and CSV report exporters."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ai_job_crawler.models import CandidateProfile, JobWithFitment

ExportFormat = Literal["html", "md", "markdown", "json", "csv"]

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


_CSV_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def _neutralise_csv_cell(value: object) -> str:
    """Prefix leading spreadsheet formula trigger characters with a single quote."""
    text = "" if value is None else str(value)
    if text and text.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _escape_markdown_cell(value: object) -> str:
    """Escape pipes and closing brackets so Markdown tables and links cannot break."""
    text = "" if value is None else str(value)
    return " ".join(text.splitlines()).replace("|", "\\|").replace("]", "\\]")


def _jinja_env(*, autoescape_html: bool) -> Environment:
    env = Environment(
        loader=FileSystemLoader(str(_TEMPLATES_DIR)),
        autoescape=select_autoescape(["html", "xml", "j2"]) if autoescape_html else False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["md_escape"] = _escape_markdown_cell
    return env


def _grade_counts(items: list[JobWithFitment]) -> dict[str, int]:
    counts = {"A": 0, "B": 0, "C": 0, "D": 0}
    for item in items:
        if item.fitment is not None:
            key = item.fitment.grade.value
            counts[key] = counts.get(key, 0) + 1
    return counts


def render_html(
    items: list[JobWithFitment],
    *,
    profile: CandidateProfile | None = None,
) -> str:
    """Render a self-contained interactive HTML fitment report."""
    env = _jinja_env(autoescape_html=True)
    template = env.get_template("report.html.j2")
    sources = sorted({src for item in items for src in item.sources})
    return template.render(
        items=items,
        profile=profile,
        grade_counts=_grade_counts(items),
        sources=sources,
        generated_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    )


def render_markdown(
    items: list[JobWithFitment],
    *,
    profile: CandidateProfile | None = None,
) -> str:
    """Render a structured Markdown fitment digest."""
    env = _jinja_env(autoescape_html=False)
    template = env.get_template("digest.md.j2")
    return template.render(
        items=items,
        profile=profile,
        grade_counts=_grade_counts(items),
        generated_at=datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
    )


def render_json(
    items: list[JobWithFitment],
    *,
    profile: CandidateProfile | None = None,
) -> str:
    """Render structured JSON export of jobs, fitment breakdowns, and provenance."""
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "profile": {
            "name": profile.name,
            "headline": profile.headline,
            "profile_hash": profile.profile_hash,
        }
        if profile is not None
        else None,
        "count": len(items),
        "grade_counts": _grade_counts(items),
        "items": [item.model_dump(mode="json") for item in items],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def render_csv(items: list[JobWithFitment]) -> str:
    """Render a flat CSV job tracker suitable for spreadsheets."""
    buf = io.StringIO()
    fieldnames = [
        "id",
        "grade",
        "final_score",
        "deterministic_score",
        "disqualified",
        "status",
        "title",
        "company",
        "work_mode",
        "location",
        "salary_min",
        "salary_max",
        "salary_currency",
        "sources",
        "matched_skills",
        "missing_skills",
        "notes",
        "url",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for item in items:
        fit = item.fitment
        row = {
            "id": item.job.id or "",
            "grade": fit.grade.value if fit else "",
            "final_score": f"{fit.final_score:.2f}" if fit else "",
            "deterministic_score": f"{fit.deterministic_score:.2f}" if fit else "",
            "disqualified": str(fit.disqualified) if fit else "",
            "status": item.status.value,
            "title": item.job.title,
            "company": item.job.company,
            "work_mode": item.job.work_mode.value,
            "location": item.job.location,
            "salary_min": item.job.salary_min if item.job.salary_min is not None else "",
            "salary_max": item.job.salary_max if item.job.salary_max is not None else "",
            "salary_currency": item.job.salary_currency or "",
            "sources": ";".join(item.sources),
            "matched_skills": ";".join(m.skill for m in fit.matched_skills) if fit else "",
            "missing_skills": ";".join(fit.missing_skills) if fit else "",
            "notes": item.notes,
            "url": item.job.canonical_url,
        }
        writer.writerow({k: _neutralise_csv_cell(v) for k, v in row.items()})
    return buf.getvalue()


def export_jobs(
    items: list[JobWithFitment],
    fmt: str,
    output_path: str | Path,
    *,
    profile: CandidateProfile | None = None,
) -> Path:
    """Render and write matched jobs to ``output_path`` in ``html|md|json|csv`` format."""
    norm_fmt = fmt.strip().lower()
    if norm_fmt == "html":
        content = render_html(items, profile=profile)
    elif norm_fmt in {"md", "markdown"}:
        content = render_markdown(items, profile=profile)
    elif norm_fmt == "json":
        content = render_json(items, profile=profile)
    elif norm_fmt == "csv":
        content = render_csv(items)
    else:
        raise ValueError(f"Unsupported export format '{fmt}'. Use html, md, json, or csv.")

    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    return dest
