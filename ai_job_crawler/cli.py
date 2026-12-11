"""Click + Rich command-line interface for AI Job Crawler (``job-crawler``)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import NoReturn

import click
import uvicorn
from pydantic import ValidationError
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from ai_job_crawler import __version__
from ai_job_crawler.catalog import export_static_catalog
from ai_job_crawler.config import AppConfig, load_config
from ai_job_crawler.crawler.engine import CrawlEngine
from ai_job_crawler.demo import run_demo
from ai_job_crawler.models import (
    CandidateProfile,
    CrawlRunSummary,
    FitGrade,
    JobQueryFilter,
    JobStatus,
    JobWithFitment,
    WorkMode,
)
from ai_job_crawler.notifications import send_notifications
from ai_job_crawler.profile.extractor import dump_profile_yaml
from ai_job_crawler.profile.parser import (
    SUPPORTED_STRUCTURED_EXTENSIONS,
    ProfileParseError,
    load_profile,
    read_structured_profile_raw,
)
from ai_job_crawler.profile.taxonomy import SkillTaxonomy
from ai_job_crawler.reporting import export_jobs
from ai_job_crawler.scoring import FitmentScorer, LLMReRanker
from ai_job_crawler.storage import JobRepository
from ai_job_crawler.web import create_app

console = Console()
err_console = Console(stderr=True)

_PRIVACY_GITIGNORE_ENTRIES: tuple[str, ...] = (
    "profile.yaml",
    "profile.yml",
    "profile.json",
    "crawler.yaml",
    "*.pdf",
    "*.docx",
    ".job_crawler/",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    ".env",
    "demo-output/",
)

STARTER_CRAWLER_YAML: str = """\
# AI Job Crawler — Starter Configuration
# Copy to `crawler.yaml` (or run `job-crawler init`) and customise for your job search.
# Secrets (LLM API keys, Slack/Discord webhook URLs) are read ONLY from environment variables.

profile_path: "profile.yaml"
resume_path: null
database_path: ".job_crawler/jobs.db"

crawl:
  user_agent: "AIJobCrawler/0.1 (+https://github.com/thenayanhazra/ai-job-crawler)"
  respect_robots: true
  requests_per_second: 1.0
  min_delay_seconds: 0.5
  timeout_seconds: 15.0
  max_retries: 2
  max_response_bytes: 5242880       # 5 MB response cap
  max_concurrent_sources: 4
  max_concurrency_per_host: 2
  allow_local_hosts: false          # Set true only for local mock test servers
  browser_enabled: false            # Opt-in Playwright rendering for JS-heavy career pages
  browser_timeout_seconds: 20.0

sources:
  # --- Tier 1: Verified Public ATS JSON APIs (high-signal company watchlist) ---
  - name: "anthropic"
    type: "greenhouse"
    enabled: true
    slug: "anthropic"
    fetch_full_list: false          # Two-phase summary + detail fetch (avoids 10+ MB payloads)

  - name: "cloudflare"
    type: "greenhouse"
    enabled: true
    slug: "cloudflare"
    fetch_full_list: false

  - name: "stripe"
    type: "greenhouse"
    enabled: true
    slug: "stripe"
    fetch_full_list: false

  - name: "palantir"
    type: "lever"
    enabled: true
    slug: "palantir"
    max_pages: 3

  - name: "openai"
    type: "ashby"
    enabled: true
    slug: "openai"

  - name: "cohere"
    type: "ashby"
    enabled: true
    slug: "cohere"

  - name: "perplexity"
    type: "ashby"
    enabled: true
    slug: "perplexity"

  - name: "linear"
    type: "ashby"
    enabled: true
    slug: "linear"

  - name: "huggingface"
    type: "workable"
    enabled: true
    slug: "huggingface"

  # --- Tier 2: Verified Public Aggregators & RSS Feeds (broad discovery) ---
  - name: "himalayas"
    type: "himalayas"
    enabled: true
    max_pages: 2

  - name: "jobicy"
    type: "jobicy"
    enabled: true
    max_pages: 2

  - name: "hn_who_is_hiring"
    type: "hn_algolia"
    enabled: true
    max_pages: 2

  - name: "weworkremotely"
    type: "rss"
    enabled: true
    url: "https://weworkremotely.com/remote-jobs.rss"

  - name: "remoteok"
    type: "remoteok"
    enabled: true

  - name: "arbeitnow"
    type: "arbeitnow"
    enabled: false                  # Opt-in Europe/Germany-focused feed (respects rate limits)
    max_pages: 1

  # --- Tier 3: Generic Career Page / Optional JS-Rendered Example ---
  # - name: "custom_careers"
  #   type: "generic"
  #   enabled: false
  #   url: "https://example.com/careers"
  #   render_js: false
  #   params:
  #     max_depth: 1

scoring:
  weights:
    skills: 0.35
    title: 0.20
    domain: 0.15
    similarity: 0.15
    constraints: 0.15
  grade_thresholds:
    A: 80.0
    B: 65.0
    C: 45.0
  custom_aliases: {}                # e.g., "ai gov": "ai governance"
  currency_rates_to_usd:
    USD: 1.0
    GBP: 1.27
    EUR: 1.08
    CAD: 0.73
    AUD: 0.65
    INR: 0.012

llm:
  enabled: false                    # Deterministic scoring runs with zero API keys by default
  provider: "openai"                # openai | anthropic | gemini | ollama
  model: "gpt-4.1-mini"
  api_key_env: "OPENAI_API_KEY"     # Environment variable name only — never paste secrets here
  base_url: null                    # Optional custom endpoint (e.g., http://localhost:11434/v1)
  top_k: 15
  blend_deterministic_weight: 0.70
  timeout_seconds: 30.0

notifications:
  slack_webhook_env: "SLACK_WEBHOOK_URL"
  discord_webhook_env: "DISCORD_WEBHOOK_URL"
  min_grade: "B"
  max_items: 10
"""

STARTER_PROFILE_YAML: str = """\
# AI Job Crawler — Example Candidate Profile
# Copy to `profile.yaml` (gitignored by default) or generate from your resume via:
#   job-crawler profile import /path/to/resume.pdf -o profile.yaml
# All fields are validated against CandidateProfile (`job-crawler profile validate`).

# --- Identity & positioning ---
name: "Alex Morgan"
headline: "Principal AI Security Architect & Security Leader"
summary: |
  Hands-on security leader and architect specialising in AI and agent security,
  evidence-backed threat modelling, and enterprise security governance. Equally
  comfortable translating AI risk for executive boards and shipping production
  security tooling in Python and Rust.

# --- Target roles & seniority altitude ---
target_titles:
  - "Head of AI Security"
  - "Principal AI Security Architect"
  - "Director of AI Security & Governance"
  - "Staff AI Security Engineer"
  - "Principal Security Architect"
excluded_titles:
  - "Junior Security Analyst"
  - "SOC Analyst Tier 1"
  - "Intern"
  - "Sales Engineer"
# Seniority: intern|junior|mid|senior|staff|principal|manager|director|executive|unknown
seniority: "principal"
track: "hybrid"                     # ic | management | hybrid | advisory | any | unknown
years_experience: 12.0

# --- Skills, credentials & proof points (weight core strengths higher) ---
skills:
  - name: "ai security"
    proficiency: 1.0
    must_have: true
  - name: "threat modelling"
    proficiency: 1.0
    must_have: false
  - name: "security architecture"
    proficiency: 1.0
    must_have: false
  - name: "ai governance"
    proficiency: 0.95
    must_have: false
  - name: "python"
    proficiency: 0.95
    must_have: false
  - name: "kubernetes"
    proficiency: 0.85
    must_have: false
  - name: "terraform"
    proficiency: 0.85
    must_have: false
  - name: "aws"
    proficiency: 0.85
    must_have: false
  - name: "rust"
    proficiency: 0.75
    must_have: false
  - name: "opa"
    proficiency: 0.80
    must_have: false
  - name: "application security"
    proficiency: 0.90
    must_have: false

certifications:
  - "CISM"
  - "CDPSE"
  - "TOGAF"

outcomes_and_projects:
  - >-
    Designed an enterprise AI security governance framework aligned to NIST AI RMF,
    ISO/IEC 42001, and the EU AI Act across 40+ production LLM services.
  - >-
    Built an automated adversarial testing harness for Model Context Protocol (MCP) tools
    and prompt-injection resilience, reducing pre-release review cycles by 60%.
  - >-
    Led threat modelling and cloud security architecture reviews across multi-region
    Kubernetes and Terraform estates.
  - >-
    Delivered quarterly board-level AI risk reporting backed by measurable Key Risk
    Indicators (KRIs).

# --- Domains & employer archetypes ---
domains:
  - name: "AI & Agent Security"
    keywords:
      - "llm security"
      - "agentic security"
      - "prompt injection"
      - "mcp"
      - "owasp llm"
      - "mitre atlas"
      - "ai red teaming"
    weight: 1.5
  - name: "Security Architecture & Threat Modelling"
    keywords:
      - "threat modelling"
      - "stride"
      - "security architecture"
      - "zero trust"
      - "cloud security"
    weight: 1.2
  - name: "AI Governance & Risk"
    keywords:
      - "nist ai rmf"
      - "iso 42001"
      - "eu ai act"
      - "governance"
      - "board risk"
    weight: 1.1

preferred_employer_types:
  - "ai_lab"
  - "tech_saas"
  - "security_vendor"
  - "enterprise"
avoided_employer_types:
  - "mssp"

# --- Work mode, locations & compensation ---
preferred_work_modes:
  - "remote"
  - "hybrid"
strict_remote: false
preferred_locations:
  - "Remote"
  - "United Kingdom"
  - "Europe"
  - "United States"
min_salary: 180000
salary_currency: "USD"

# --- Filters & dealbreakers ---
must_have_keywords: []
soft_exclusions:
  - "24/7 on-call rotation"
  - "extensive travel"
hard_dealbreakers:
  - "unpaid internship"
  - "commission only"
excluded_companies: []
"""


def _fail(message: str, code: int = 1) -> NoReturn:
    """Print an error message to stderr and exit with a non-zero status code."""
    err_console.print(f"[bold red]Error:[/bold red] {message}")
    raise SystemExit(code)


def _update_gitignore(target_dir: Path) -> tuple[str, int]:
    """Create or idempotently append privacy-safe entries to ``.gitignore``."""
    gitignore_path = target_dir / ".gitignore"
    if gitignore_path.exists():
        existing_text = gitignore_path.read_text(encoding="utf-8")
        existing_lines = {line.strip() for line in existing_text.splitlines() if line.strip()}
        missing = [entry for entry in _PRIVACY_GITIGNORE_ENTRIES if entry not in existing_lines]
        if not missing:
            return "unchanged", 0
        prefix = "" if (not existing_text or existing_text.endswith("\n")) else "\n"
        block = f"{prefix}\n# AI Job Crawler (privacy-safe defaults)\n" + "\n".join(missing) + "\n"
        gitignore_path.write_text(existing_text + block, encoding="utf-8")
        return "updated", len(missing)

    content = (
        "# AI Job Crawler (privacy-safe defaults)\n" + "\n".join(_PRIVACY_GITIGNORE_ENTRIES) + "\n"
    )
    gitignore_path.write_text(content, encoding="utf-8")
    return "created", len(_PRIVACY_GITIGNORE_ENTRIES)


def _render_profile_summary(profile: CandidateProfile) -> None:
    """Render a structured Rich summary of a ``CandidateProfile``."""
    years_str = (
        f"{profile.years_experience:.1f} yrs" if profile.years_experience is not None else "—"
    )
    salary_str = (
        f"{profile.salary_currency} {profile.min_salary:,}+"
        if profile.min_salary is not None
        else "Not specified"
    )
    work_modes = ", ".join(m.value for m in profile.preferred_work_modes) or "any"
    if profile.strict_remote:
        work_modes += " (strict remote)"

    header_lines = [
        f"[bold]{profile.name}[/bold]",
        profile.headline or "[dim]No headline set[/dim]",
        "",
        f"[cyan]Seniority / Track:[/cyan] {profile.seniority.value} / {profile.track.value}  "
        f"[cyan]Experience:[/cyan] {years_str}",
        f"[cyan]Work Modes:[/cyan] {work_modes}  [cyan]Min Salary:[/cyan] {salary_str}",
        f"[cyan]Target Titles:[/cyan] {', '.join(profile.target_titles) or '—'}",
        f"[cyan]Certifications:[/cyan] {', '.join(profile.certifications) or '—'}",
        f"[cyan]Profile Hash:[/cyan] {profile.profile_hash}",
    ]
    console.print(Panel("\n".join(header_lines), title="Candidate Profile", border_style="blue"))

    if profile.skills:
        table = Table(title=f"Skills ({len(profile.skills)})", show_header=True)
        table.add_column("Skill", style="bold")
        table.add_column("Proficiency", justify="right")
        table.add_column("Must-Have", justify="center")
        for skill in profile.skills[:20]:
            table.add_row(
                skill.name,
                f"{skill.proficiency:.2f}",
                "Yes" if skill.must_have else "—",
            )
        if len(profile.skills) > 20:
            table.add_row(f"... (+{len(profile.skills) - 20} more)", "", "")
        console.print(table)

    if profile.domains:
        domain_lines = [
            f"- [bold]{d.name}[/bold] (weight {d.weight:.2f}): {', '.join(d.keywords[:8]) or '—'}"
            for d in profile.domains
        ]
        console.print(Panel("\n".join(domain_lines), title="Domains", border_style="green"))

    constraint_lines = [
        f"[cyan]Preferred Employers:[/cyan] "
        f"{', '.join(e.value for e in profile.preferred_employer_types) or '—'}",
        f"[cyan]Avoided Employers:[/cyan] "
        f"{', '.join(e.value for e in profile.avoided_employer_types) or '—'}",
        f"[cyan]Locations:[/cyan] {', '.join(profile.preferred_locations) or '—'}",
        f"[cyan]Soft Exclusions:[/cyan] {', '.join(profile.soft_exclusions) or '—'}",
        f"[cyan]Hard Dealbreakers:[/cyan] {', '.join(profile.hard_dealbreakers) or '—'}",
    ]
    console.print(Panel("\n".join(constraint_lines), title="Preferences & Guardrails"))


@click.group(context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(version=__version__, prog_name="job-crawler")
def main() -> None:
    """AI Job Crawler — deterministic-first job discovery and fitment engine."""


@main.command("init")
@click.option(
    "--dir",
    "target_dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("."),
    show_default=True,
    help="Directory in which to initialise starter configuration artefacts.",
)
@click.option(
    "--force",
    is_flag=True,
    default=False,
    help="Overwrite existing starter configuration files if present.",
)
def init_cmd(target_dir: Path, force: bool) -> None:
    """Initialise starter crawler.yaml, profile.example.yaml, and privacy-safe .gitignore."""
    target_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[str, str]] = []

    files_to_write = (
        ("crawler.yaml", STARTER_CRAWLER_YAML),
        ("profile.example.yaml", STARTER_PROFILE_YAML),
    )
    for filename, content in files_to_write:
        dest = target_dir / filename
        existed = dest.exists()
        if existed and not force:
            results.append((str(dest), "[yellow]skipped (already exists; use --force)[/yellow]"))
        else:
            dest.write_text(content, encoding="utf-8")
            action = "overwritten" if existed else "created"
            results.append((str(dest), f"[green]{action}[/green]"))

    gi_status, gi_count = _update_gitignore(target_dir)
    if gi_status == "created":
        gi_msg = f"[green]created ({gi_count} privacy rules)[/green]"
    elif gi_status == "updated":
        gi_msg = f"[green]appended {gi_count} missing privacy rules[/green]"
    else:
        gi_msg = "[dim]unchanged (privacy rules already present)[/dim]"
    results.append((str(target_dir / ".gitignore"), gi_msg))

    table = Table(title="AI Job Crawler Initialisation", show_header=True)
    table.add_column("Artefact", style="bold")
    table.add_column("Status")
    for path_str, status in results:
        table.add_row(path_str, status)
    console.print(table)
    console.print(
        "\n[bold]Next steps:[/bold]\n"
        "  1. Import your resume: "
        "[cyan]job-crawler profile import resume.pdf -o profile.yaml[/cyan]\n"
        "  2. Review and validate: "
        "[cyan]job-crawler profile validate --profile profile.yaml[/cyan]"
    )


@main.group("profile")
def profile_group() -> None:
    """Import, inspect, and validate candidate profiles."""


@profile_group.command("import")
@click.argument("resume_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "-o",
    "--output",
    "output_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=Path("profile.yaml"),
    show_default=True,
    help="Destination path for the generated profile YAML.",
)
@click.option(
    "--merge",
    "merge_path",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    default=None,
    help="Existing profile YAML/JSON whose explicit fields override resume-inferred data.",
)
def profile_import_cmd(
    resume_path: Path,
    output_path: Path,
    merge_path: Path | None,
) -> None:
    """Parse a resume (.pdf/.docx/.md/.txt) and write a structured profile.yaml."""
    try:
        taxonomy = SkillTaxonomy.default()
        loaded = load_profile(
            profile_path=merge_path,
            resume_path=resume_path,
            taxonomy=taxonomy,
        )
        rendered = dump_profile_yaml(loaded)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(rendered, encoding="utf-8")
    except (ProfileParseError, FileNotFoundError, ValidationError, OSError) as exc:
        _fail(str(exc))

    top_skills = ", ".join(s.name for s in loaded.skills[:10]) or "—"
    years_str = (
        f"{loaded.years_experience:.1f} years" if loaded.years_experience is not None else "—"
    )
    summary_lines = [
        f"[green]Profile written to:[/green] [bold]{output_path}[/bold]",
        f"[cyan]Name:[/cyan] {loaded.name}",
        f"[cyan]Seniority / Track:[/cyan] "
        f"{loaded.seniority.value} / {loaded.track.value} ({years_str})",
        f"[cyan]Skills Extracted ({len(loaded.skills)}):[/cyan] {top_skills}",
        f"[cyan]Certifications:[/cyan] {', '.join(loaded.certifications) or '—'}",
        f"[cyan]Domains:[/cyan] {', '.join(d.name for d in loaded.domains) or '—'}",
        f"[cyan]Profile Hash:[/cyan] {loaded.profile_hash[:12]}",
    ]
    console.print(Panel("\n".join(summary_lines), title="Profile Imported", border_style="green"))


@profile_group.command("show")
@click.option(
    "--profile",
    "profile_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to a YAML/JSON candidate profile.",
)
@click.option(
    "--resume",
    "resume_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to a resume file (.pdf, .docx, .md, .txt).",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Emit canonical profile JSON to stdout without formatting.",
)
def profile_show_cmd(
    profile_path: Path | None,
    resume_path: Path | None,
    as_json: bool,
) -> None:
    """Display a parsed and normalised candidate profile."""
    if profile_path is None and resume_path is None:
        profile_path = Path("profile.yaml")

    try:
        loaded = load_profile(profile_path=profile_path, resume_path=resume_path)
    except (ProfileParseError, FileNotFoundError, ValidationError, OSError) as exc:
        _fail(str(exc))

    if as_json:
        click.echo(loaded.model_dump_json(indent=2))
        return

    _render_profile_summary(loaded)


@profile_group.command("validate")
@click.option(
    "--profile",
    "profile_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=Path("profile.yaml"),
    show_default=True,
    help="Path to a YAML/JSON candidate profile to validate.",
)
def profile_validate_cmd(profile_path: Path) -> None:
    """Validate a candidate profile against the CandidateProfile schema."""
    warnings: list[str] = []
    try:
        if profile_path.suffix.lower() in SUPPORTED_STRUCTURED_EXTENSIONS:
            raw = read_structured_profile_raw(profile_path)
            unknown_keys = sorted(set(raw.keys()) - set(CandidateProfile.model_fields.keys()))
            if unknown_keys:
                warnings.append(f"Unrecognised top-level keys ignored: {', '.join(unknown_keys)}")
        loaded = load_profile(profile_path=profile_path)
    except (ProfileParseError, FileNotFoundError, ValidationError, OSError) as exc:
        _fail(str(exc))

    if not loaded.target_titles:
        warnings.append("No 'target_titles' specified; title fitment matching will be neutral.")
    if not loaded.skills:
        warnings.append("No 'skills' specified; skill fitment matching will have limited signal.")
    if not loaded.domains:
        warnings.append("No 'domains' specified; domain fitment matching will be neutral.")

    for warning in warnings:
        console.print(f"[yellow]Warning:[/yellow] {warning}")

    console.print(
        f"[bold green]Profile is valid:[/bold green] {profile_path} "
        f"(hash={loaded.profile_hash[:12]}, skills={len(loaded.skills)}, "
        f"titles={len(loaded.target_titles)}, domains={len(loaded.domains)})"
    )


# ---------------------------------------------------------------------------
# M5 Pipeline, Triage, Export, Notification, Dashboard & Demo Helpers
# ---------------------------------------------------------------------------


def _load_app_config(config_path: Path | None) -> tuple[AppConfig, Path | None]:
    """Load ``AppConfig`` if provided or if ``crawler.yaml`` exists in CWD."""
    if config_path is not None:
        if not config_path.exists():
            _fail(f"Configuration file not found: {config_path}")
        try:
            return load_config(config_path), config_path.resolve().parent
        except (ValueError, ValidationError, OSError) as exc:
            _fail(f"Invalid configuration '{config_path}': {exc}")

    default_cfg = Path("crawler.yaml")
    if default_cfg.exists():
        try:
            return load_config(default_cfg), default_cfg.resolve().parent
        except (ValueError, ValidationError, OSError) as exc:
            _fail(f"Invalid configuration '{default_cfg}': {exc}")

    return AppConfig(), None


def _resolve_path(raw: str | Path | None, base_dir: Path | None) -> Path | None:
    if raw is None:
        return None
    p = Path(raw)
    if p.is_absolute():
        return p
    if p.exists():
        return p
    if base_dir is not None:
        candidate = base_dir / p
        if candidate.exists():
            return candidate
        return candidate
    return p


def _resolve_db_path(db_override: Path | None, cfg: AppConfig, cfg_dir: Path | None) -> Path:
    if db_override is not None:
        return db_override
    raw = Path(cfg.database_path)
    if raw.is_absolute():
        return raw
    if cfg_dir is not None:
        return cfg_dir / raw
    return raw


def _resolve_profile(
    profile_override: Path | None,
    cfg: AppConfig,
    cfg_dir: Path | None,
    *,
    repo: JobRepository | None = None,
    required: bool = True,
) -> CandidateProfile | None:
    taxonomy = SkillTaxonomy.default(custom_aliases=cfg.scoring.custom_aliases or None)
    if profile_override is not None:
        if not profile_override.exists():
            _fail(f"Profile file not found: {profile_override}")
        try:
            return load_profile(profile_path=profile_override, taxonomy=taxonomy)
        except (ProfileParseError, ValidationError, OSError) as exc:
            _fail(str(exc))

    prof_path = _resolve_path(cfg.profile_path, cfg_dir)
    res_path = _resolve_path(cfg.resume_path, cfg_dir)
    prof_exists = prof_path is not None and prof_path.exists()
    res_exists = res_path is not None and res_path.exists()

    if prof_exists or res_exists:
        try:
            return load_profile(
                profile_path=prof_path if prof_exists else None,
                resume_path=res_path if res_exists else None,
                taxonomy=taxonomy,
            )
        except (ProfileParseError, ValidationError, OSError) as exc:
            _fail(str(exc))

    if repo is not None:
        stored = repo.get_latest_profile()
        if stored is not None:
            return stored

    if required:
        _fail(
            "No candidate profile found. Pass --profile <path>, configure 'profile_path' in "
            "crawler.yaml, or import a resume via `job-crawler profile import`."
        )
    return None


def _parse_enum_list(values: tuple[str, ...], enum_cls: type) -> list | None:
    if not values:
        return None
    parsed = []
    for raw in values:
        for tok in raw.split(","):
            cleaned = tok.strip()
            if not cleaned:
                continue
            try:
                parsed.append(enum_cls(cleaned))
            except ValueError as exc:
                valid = ", ".join(m.value for m in enum_cls)
                _fail(f"Invalid value '{cleaned}'. Expected one of: {valid}")
                raise exc
    return parsed or None


def _render_crawl_summary(summary: CrawlRunSummary, *, dry_run: bool = False) -> None:
    title = (
        "Crawl Summary (Dry Run)" if dry_run else f"Crawl Summary (Run #{summary.run_id or '—'})"
    )
    lines = [
        f"[cyan]Status:[/cyan] [bold]{summary.status}[/bold]",
        f"[cyan]Sources:[/cyan] {', '.join(summary.sources) or '—'}",
        f"[cyan]Fetched:[/cyan] {summary.jobs_fetched}  "
        f"[green]New:[/green] {summary.jobs_new}  "
        f"[blue]Updated:[/blue] {summary.jobs_updated}  "
        f"[dim]Deduplicated:[/dim] {summary.jobs_deduplicated}",
        f"[cyan]Errors:[/cyan] {len(summary.errors)}",
    ]
    border = "green" if not summary.errors else ("yellow" if summary.status == "partial" else "red")
    console.print(Panel("\n".join(lines), title=title, border_style=border))
    if summary.errors:
        err_tbl = Table(title="Isolated Source Errors", show_header=True)
        err_tbl.add_column("Source", style="bold")
        err_tbl.add_column("Type")
        err_tbl.add_column("Message")
        for err in summary.errors:
            err_tbl.add_row(err.source_name, err.error_type, err.message[:140])
        console.print(err_tbl)


def _render_jobs_table(
    items: list[JobWithFitment], total: int, title: str = "Matched Roles"
) -> None:
    if not items:
        console.print("[yellow]No matching roles found.[/yellow]")
        return
    table = Table(title=f"{title} (showing {len(items)} of {total})", show_header=True)
    table.add_column("ID", justify="right", style="dim")
    table.add_column("Grade", justify="center", style="bold")
    table.add_column("Score", justify="right")
    table.add_column("Role", style="bold")
    table.add_column("Company")
    table.add_column("Mode")
    table.add_column("Status")
    table.add_column("Sources", style="dim")

    grade_colours = {"A": "green", "B": "cyan", "C": "yellow", "D": "red"}
    for item in items:
        fit = item.fitment
        grade = fit.grade.value if fit else "—"
        col = grade_colours.get(grade, "white")
        score_str = f"{fit.final_score:.1f}" if fit else "—"
        table.add_row(
            str(item.job.id or "—"),
            f"[{col}]{grade}[/{col}]",
            score_str,
            item.job.title[:48],
            item.job.company[:24],
            item.job.work_mode.value,
            item.status.value,
            ",".join(item.sources)[:24],
        )
    console.print(table)


def _execute_score(
    repo: JobRepository,
    cfg: AppConfig,
    profile: CandidateProfile,
    *,
    rescore: bool = False,
    use_llm: bool | None = None,
    top_k: int | None = None,
) -> list[JobWithFitment]:
    repo.save_profile(profile)
    scorer = FitmentScorer(cfg.scoring)
    jobs_to_score = repo.get_unscored_jobs(
        profile.profile_hash,
        scorer.config_hash,
        rescore=rescore,
    )
    if jobs_to_score:
        all_jobs = repo.get_all_jobs(active_only=True)
        # Build shared corpus index across all active jobs for stable IDF
        full_scores = scorer.score_jobs(all_jobs, profile)
        target_ids = {j.id for j in jobs_to_score}
        selected_pairs = [
            (j, r) for j, r in zip(all_jobs, full_scores, strict=True) if j.id in target_ids
        ]

        llm_active = cfg.llm.enabled if use_llm is None else use_llm
        if llm_active and selected_pairs:
            reranker = LLMReRanker(cfg.llm, cfg.scoring)
            final_results = asyncio.run(reranker.rerank_top_k(selected_pairs, profile, top_k=top_k))
        else:
            final_results = [r for _, r in selected_pairs]

        repo.save_fitments(final_results)

    items, _ = repo.query_jobs(
        JobQueryFilter(
            profile_hash=profile.profile_hash,
            include_dismissed=True,
            limit=500,
        )
    )
    return items


# ---------------------------------------------------------------------------
# CLI Commands (M5 Full Contract)
# ---------------------------------------------------------------------------


@main.command("crawl")
@click.option(
    "--config",
    "config_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to crawler.yaml configuration file.",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Override SQLite database path.",
)
@click.option(
    "--source",
    "sources",
    multiple=True,
    help="Limit crawl to specific named source(s) (repeatable).",
)
@click.option(
    "--browser",
    "browser_enabled",
    is_flag=True,
    default=False,
    help="Enable Playwright headless browser rendering for generic JS pages.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Crawl and normalise roles without writing to SQLite.",
)
def crawl_cmd(
    config_path: Path | None,
    db_path: Path | None,
    sources: tuple[str, ...],
    browser_enabled: bool,
    dry_run: bool,
) -> None:
    """Crawl configured job sources, normalise postings, and deduplicate into SQLite."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    source_list = list(sources) if sources else None

    try:
        if dry_run:
            engine = CrawlEngine(cfg, repo=None)
            summary = asyncio.run(
                engine.run(
                    source_names=source_list,
                    browser_enabled=True if browser_enabled else None,
                    dry_run=True,
                )
            )
        else:
            with JobRepository(resolved_db) as repo:
                engine = CrawlEngine(cfg, repo=repo)
                summary = asyncio.run(
                    engine.run(
                        source_names=source_list,
                        browser_enabled=True if browser_enabled else None,
                        dry_run=False,
                    )
                )
    except ValueError as exc:
        _fail(str(exc))

    _render_crawl_summary(summary, dry_run=dry_run)


@main.command("score")
@click.option(
    "--config",
    "config_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to crawler.yaml configuration file.",
)
@click.option(
    "--profile",
    "profile_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to candidate profile (.yaml/.json).",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Override SQLite database path.",
)
@click.option(
    "--rescore",
    is_flag=True,
    default=False,
    help="Force re-evaluation of already cached job scores.",
)
@click.option(
    "--llm",
    "use_llm",
    is_flag=True,
    default=False,
    help="Enable Stage 2 LLM re-ranking on top-K matches.",
)
@click.option(
    "--top-k",
    type=int,
    default=None,
    help="Override number of top deterministic matches sent to Stage 2 LLM.",
)
def score_cmd(
    config_path: Path | None,
    profile_path: Path | None,
    db_path: Path | None,
    rescore: bool,
    use_llm: bool,
    top_k: int | None,
) -> None:
    """Evaluate stored roles against your candidate profile (Stage 1 + optional Stage 2 LLM)."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)

    with JobRepository(resolved_db) as repo:
        profile = _resolve_profile(profile_path, cfg, cfg_dir, repo=repo, required=True)
        assert profile is not None
        llm_flag: bool | None = True if use_llm else None
        items = _execute_score(
            repo,
            cfg,
            profile,
            rescore=rescore,
            use_llm=llm_flag,
            top_k=top_k,
        )

    _render_jobs_table(items[:25], len(items), title=f"Fitment Results ({profile.name})")


@main.command("run")
@click.option(
    "--config",
    "config_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to crawler.yaml configuration file.",
)
@click.option(
    "--profile",
    "profile_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to candidate profile (.yaml/.json).",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Override SQLite database path.",
)
@click.option("--source", "sources", multiple=True, help="Restrict crawl to specific source(s).")
@click.option("--browser", "browser_enabled", is_flag=True, default=False)
@click.option("--llm", "use_llm", is_flag=True, default=False)
@click.option("--top-k", type=int, default=None)
@click.option(
    "--export-format",
    type=click.Choice(["html", "md", "json", "csv"], case_sensitive=False),
    default=None,
    help="Optional export format to generate after scoring.",
)
@click.option(
    "--export-output",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Destination path for --export-format.",
)
@click.option(
    "--notify",
    is_flag=True,
    default=False,
    help="Send webhook notifications for newly discovered high-fit matches.",
)
@click.option("--dry-run", is_flag=True, default=False)
def run_cmd(
    config_path: Path | None,
    profile_path: Path | None,
    db_path: Path | None,
    sources: tuple[str, ...],
    browser_enabled: bool,
    use_llm: bool,
    top_k: int | None,
    export_format: str | None,
    export_output: Path | None,
    notify: bool,
    dry_run: bool,
) -> None:
    """Execute full pipeline: crawl -> score -> optional export -> optional notify."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    source_list = list(sources) if sources else None

    if dry_run:
        engine = CrawlEngine(cfg, repo=None)
        try:
            summary = asyncio.run(
                engine.run(
                    source_names=source_list,
                    browser_enabled=True if browser_enabled else None,
                    dry_run=True,
                )
            )
        except ValueError as exc:
            _fail(str(exc))
        _render_crawl_summary(summary, dry_run=True)

        # In dry-run mode, evaluate existing DB jobs in memory (zero DB/webhook writes).
        if resolved_db.exists():
            with JobRepository(resolved_db) as repo:
                profile = _resolve_profile(profile_path, cfg, cfg_dir, repo=repo, required=False)
                stored_jobs = repo.get_all_jobs(active_only=True)
                if profile is not None and stored_jobs:
                    scorer = FitmentScorer(cfg.scoring)
                    stage1 = scorer.score_jobs(stored_jobs, profile)
                    llm_active = cfg.llm.enabled if not use_llm else True
                    if llm_active:
                        reranker = LLMReRanker(cfg.llm, cfg.scoring)
                        scored = asyncio.run(
                            reranker.rerank_top_k(
                                list(zip(stored_jobs, stage1, strict=True)),
                                profile,
                                top_k=top_k,
                            )
                        )
                    else:
                        scored = stage1
                    preview = [
                        JobWithFitment(job=j, fitment=r, sources=[j.source_name])
                        for j, r in zip(stored_jobs, scored, strict=True)
                    ]
                    preview.sort(
                        key=lambda x: x.fitment.final_score if x.fitment else 0.0,
                        reverse=True,
                    )
                    _render_jobs_table(preview[:20], len(preview), title="Dry-Run Fitment Preview")
                    if notify:
                        eligible = [
                            p
                            for p in preview
                            if p.fitment is not None
                            and p.fitment.grade.meets_minimum(cfg.notifications.min_grade)
                        ]
                        nres = asyncio.run(
                            send_notifications(eligible, cfg.notifications, repo=None, dry_run=True)
                        )
                        console.print(
                            f"[yellow]Dry-run notifications:[/yellow] {nres.eligible_count} "
                            "eligible role(s) (0 webhooks sent)."
                        )
        return

    with JobRepository(resolved_db) as repo:
        engine = CrawlEngine(cfg, repo=repo)
        try:
            summary = asyncio.run(
                engine.run(
                    source_names=source_list,
                    browser_enabled=True if browser_enabled else None,
                    dry_run=False,
                )
            )
        except ValueError as exc:
            _fail(str(exc))
        _render_crawl_summary(summary)

        profile = _resolve_profile(profile_path, cfg, cfg_dir, repo=repo, required=True)
        assert profile is not None
        llm_flag: bool | None = True if use_llm else None
        items = _execute_score(repo, cfg, profile, use_llm=llm_flag, top_k=top_k)
        _render_jobs_table(items[:20], len(items), title="Pipeline Fitment Summary")

        if export_format:
            out_path = export_output or Path(f"fitment-report.{export_format.lower()}")
            visible_items, _ = repo.query_jobs(
                JobQueryFilter(profile_hash=profile.profile_hash, limit=500)
            )
            written = export_jobs(visible_items, export_format, out_path, profile=profile)
            console.print(f"[green]Exported {export_format.upper()} report:[/green] {written}")

        if notify:
            eligible = repo.get_unnotified_jobs(
                cfg.notifications.min_grade,
                profile_hash=profile.profile_hash,
                new_only=False,
                limit=cfg.notifications.max_items,
            )
            nres = asyncio.run(send_notifications(eligible, cfg.notifications, repo=repo))
            console.print(
                f"[cyan]Notifications:[/cyan] eligible={nres.eligible_count}, "
                f"channels={nres.sent_channels or 'none'}"
            )


@main.command("list")
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--min-score", type=float, default=None)
@click.option("--grade", "grades", multiple=True, help="Filter by grade(s), e.g. A or A,B.")
@click.option("--new-only", is_flag=True, default=False)
@click.option("--status", "statuses", multiple=True, help="Filter by triage status.")
@click.option("--work-mode", "work_modes", multiple=True, help="Filter by work mode.")
@click.option("--source", "source_name", type=str, default=None)
@click.option("--query", type=str, default=None)
@click.option("--include-dismissed", is_flag=True, default=False)
@click.option("--limit", type=int, default=50, show_default=True)
@click.option("--json", "as_json", is_flag=True, default=False)
def list_cmd(
    config_path: Path | None,
    db_path: Path | None,
    min_score: float | None,
    grades: tuple[str, ...],
    new_only: bool,
    statuses: tuple[str, ...],
    work_modes: tuple[str, ...],
    source_name: str | None,
    query: str | None,
    include_dismissed: bool,
    limit: int,
    as_json: bool,
) -> None:
    """List stored jobs ordered by fitment score."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    parsed_grades = _parse_enum_list(grades, FitGrade)
    parsed_statuses = _parse_enum_list(statuses, JobStatus)
    parsed_modes = _parse_enum_list(work_modes, WorkMode)

    with JobRepository(resolved_db) as repo:
        flt = JobQueryFilter(
            min_score=min_score,
            grades=parsed_grades,
            statuses=parsed_statuses,
            work_modes=parsed_modes,
            source_name=source_name,
            query=query,
            new_only=new_only,
            include_dismissed=include_dismissed,
            limit=limit,
        )
        items, total = repo.query_jobs(flt)

    if as_json:
        click.echo(
            json.dumps(
                {"total": total, "items": [item.model_dump(mode="json") for item in items]},
                indent=2,
            )
        )
        return

    _render_jobs_table(items, total)


@main.command("search")
@click.argument("query", type=str)
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--min-score", type=float, default=None)
@click.option("--grade", "grades", multiple=True)
@click.option("--limit", type=int, default=50, show_default=True)
@click.option("--json", "as_json", is_flag=True, default=False)
def search_cmd(
    query: str,
    config_path: Path | None,
    db_path: Path | None,
    min_score: float | None,
    grades: tuple[str, ...],
    limit: int,
    as_json: bool,
) -> None:
    """Search stored jobs by keyword across titles, companies, locations, tags, and JDs."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    parsed_grades = _parse_enum_list(grades, FitGrade)

    with JobRepository(resolved_db) as repo:
        items, total = repo.query_jobs(
            JobQueryFilter(
                query=query,
                min_score=min_score,
                grades=parsed_grades,
                limit=limit,
            )
        )

    if as_json:
        click.echo(
            json.dumps(
                {"total": total, "items": [item.model_dump(mode="json") for item in items]},
                indent=2,
            )
        )
        return

    _render_jobs_table(items, total, title=f"Search: '{query}'")


@main.command("show")
@click.argument("job_id", type=int)
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--json", "as_json", is_flag=True, default=False)
def show_cmd(
    job_id: int,
    config_path: Path | None,
    db_path: Path | None,
    as_json: bool,
) -> None:
    """Display detailed fitment breakdown, evidence, skills, and LLM review for a job."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)

    with JobRepository(resolved_db) as repo:
        item = repo.get_job_with_fitment(job_id)

    if item is None:
        _fail(f"Job ID {job_id} not found.")

    if as_json:
        click.echo(item.model_dump_json(indent=2))
        return

    job = item.job
    fit = item.fitment
    header = [
        f"[bold]{job.title}[/bold] — {job.company}",
        f"[cyan]URL:[/cyan] {job.canonical_url}",
        f"[cyan]Location / Mode:[/cyan] {job.location or 'Unspecified'} ({job.work_mode.value})",
        f"[cyan]Seniority / Track / Employer:[/cyan] {job.inferred_seniority.value} / "
        f"{job.inferred_track.value} / {job.inferred_employer_type.value}",
        f"[cyan]Sources:[/cyan] {', '.join(item.sources)}  "
        f"[cyan]Status:[/cyan] {item.status.value}",
    ]
    if item.notes:
        header.append(f"[cyan]Notes:[/cyan] {item.notes}")
    if fit is not None:
        header.append(
            f"[cyan]Fitment:[/cyan] [bold]Grade {fit.grade.value}[/bold] "
            f"({fit.final_score:.1f}/100; deterministic {fit.deterministic_score:.1f})"
        )
        header.append(f"\n{fit.summary}")
    console.print(Panel("\n".join(header), title=f"Job #{job.id}", border_style="blue"))

    if fit is not None and fit.dimensions:
        dtbl = Table(title="Dimension Breakdown", show_header=True)
        dtbl.add_column("Dimension", style="bold")
        dtbl.add_column("Score", justify="right")
        dtbl.add_column("Weight", justify="right")
        dtbl.add_column("Evidence")
        for dname, dim in fit.dimensions.items():
            dtbl.add_row(
                dname,
                f"{dim.score:.1f}/100",
                f"{dim.weight * 100:.0f}%",
                " | ".join(dim.evidence),
            )
        console.print(dtbl)

        if fit.matched_skills:
            console.print(
                "[green]Matched skills:[/green] "
                + ", ".join(f"{m.skill} ({m.matched_in})" for m in fit.matched_skills)
            )
        if fit.missing_skills:
            console.print("[red]Missing skills:[/red] " + ", ".join(fit.missing_skills))
        if fit.disqualification_reasons:
            console.print(
                "[bold red]Disqualifications:[/bold red] " + "; ".join(fit.disqualification_reasons)
            )
        if fit.llm_analysis is not None:
            llm = fit.llm_analysis
            llm_lines = [
                f"[bold]{llm.provider}/{llm.model}[/bold] — Score {llm.llm_score:.1f}/100",
                llm.rationale,
            ]
            if llm.talking_points:
                llm_lines.append("[cyan]Talking points:[/cyan] " + "; ".join(llm.talking_points))
            if llm.resume_tailoring_tips:
                llm_lines.append(
                    "[cyan]Tailoring tips:[/cyan] " + "; ".join(llm.resume_tailoring_tips)
                )
            if llm.red_flags:
                llm_lines.append("[yellow]Red flags:[/yellow] " + "; ".join(llm.red_flags))
            console.print(Panel("\n".join(llm_lines), title="Stage 2 LLM Review"))


@main.command("mark")
@click.argument("job_id", type=int)
@click.argument(
    "status",
    type=click.Choice(
        ["new", "saved", "applied", "interviewing", "dismissed"], case_sensitive=False
    ),
)
@click.option("--note", "note", type=str, default=None, help="Optional triage note to save.")
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
def mark_cmd(
    job_id: int,
    status: str,
    note: str | None,
    config_path: Path | None,
    db_path: Path | None,
) -> None:
    """Update candidate triage status and optional note for a job."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)

    with JobRepository(resolved_db) as repo:
        try:
            updated = repo.update_job_status(job_id, JobStatus(status.lower()), notes=note)
        except KeyError:
            _fail(f"Job ID {job_id} not found.")

    console.print(
        f"[green]Updated job #{updated.job.id}[/green] ({updated.job.title} at "
        f"{updated.job.company}) -> status=[bold]{updated.status.value}[/bold]"
        + (f" | note='{updated.notes}'" if updated.notes else "")
    )


@main.command("export")
@click.option(
    "--format",
    "fmt",
    required=True,
    type=click.Choice(["html", "md", "json", "csv"], case_sensitive=False),
    help="Output report format.",
)
@click.option(
    "--output",
    "output_path",
    required=True,
    type=click.Path(dir_okay=False, path_type=Path),
    help="Destination file path.",
)
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option(
    "--profile", "profile_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--min-score", type=float, default=None)
@click.option("--grade", "grades", multiple=True)
@click.option("--status", "statuses", multiple=True)
@click.option("--new-only", is_flag=True, default=False)
def export_cmd(
    fmt: str,
    output_path: Path,
    config_path: Path | None,
    profile_path: Path | None,
    db_path: Path | None,
    min_score: float | None,
    grades: tuple[str, ...],
    statuses: tuple[str, ...],
    new_only: bool,
) -> None:
    """Export matched roles to interactive HTML, Markdown digest, JSON, or CSV."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    parsed_grades = _parse_enum_list(grades, FitGrade)
    parsed_statuses = _parse_enum_list(statuses, JobStatus)

    with JobRepository(resolved_db) as repo:
        profile = _resolve_profile(profile_path, cfg, cfg_dir, repo=repo, required=False)
        items, _ = repo.query_jobs(
            JobQueryFilter(
                min_score=min_score,
                grades=parsed_grades,
                statuses=parsed_statuses,
                new_only=new_only,
                profile_hash=profile.profile_hash if profile else None,
                limit=5000,
            )
        )

    written = export_jobs(items, fmt, output_path, profile=profile)
    console.print(f"[green]Exported {len(items)} role(s) to {written} ({fmt.upper()}).[/green]")


@main.command("notify")
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option(
    "--min-grade",
    type=click.Choice(["A", "B", "C", "D"], case_sensitive=False),
    default=None,
)
@click.option("--new-only", is_flag=True, default=False)
@click.option("--dry-run", is_flag=True, default=False)
def notify_cmd(
    config_path: Path | None,
    db_path: Path | None,
    min_grade: str | None,
    new_only: bool,
    dry_run: bool,
) -> None:
    """Send Slack/Discord webhook notifications for unnotified high-fit roles."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    threshold = FitGrade(min_grade.upper()) if min_grade else cfg.notifications.min_grade

    with JobRepository(resolved_db) as repo:
        eligible = repo.get_unnotified_jobs(
            threshold,
            new_only=new_only,
            limit=cfg.notifications.max_items,
        )
        nres = asyncio.run(
            send_notifications(eligible, cfg.notifications, repo=repo, dry_run=dry_run)
        )

    if dry_run:
        console.print(
            f"[yellow]Dry run:[/yellow] {nres.eligible_count} eligible role(s) "
            f"(min grade {threshold.value})."
        )
        if nres.payloads:
            click.echo(json.dumps(nres.payloads, indent=2))
        return

    if nres.errors and not nres.sent_channels:
        _fail("; ".join(nres.errors))

    console.print(
        f"[green]Notified {len(nres.notified_job_ids)} role(s)[/green] via "
        f"{', '.join(nres.sent_channels) or 'none'}."
    )


@main.command("serve")
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--host", type=str, default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=8080, show_default=True)
def serve_cmd(
    config_path: Path | None,
    db_path: Path | None,
    host: str,
    port: int,
) -> None:
    """Launch the local FastAPI triage dashboard bound to localhost."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    app = create_app(resolved_db)
    console.print(f"[green]Starting local dashboard at http://{host}:{port}[/green]")
    uvicorn.run(app, host=host, port=port, log_level="info")


@main.command("status")
@click.option(
    "--config", "config_path", type=click.Path(dir_okay=False, path_type=Path), default=None
)
@click.option("--db", "db_path", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--json", "as_json", is_flag=True, default=False)
def status_cmd(
    config_path: Path | None,
    db_path: Path | None,
    as_json: bool,
) -> None:
    """Display database counts, grade distribution, triage summary, and last crawl run."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)

    with JobRepository(resolved_db) as repo:
        stats = repo.get_stats()

    if as_json:
        click.echo(json.dumps(stats, indent=2))
        return

    grades = stats["by_grade"]
    statuses = stats["by_status"]
    lines = [
        f"[cyan]Database:[/cyan] {resolved_db}",
        f"[cyan]Total Active Jobs:[/cyan] [bold]{stats['total_jobs']}[/bold]",
        f"[cyan]Grades:[/cyan] A={grades.get('A', 0)} · B={grades.get('B', 0)} · "
        f"C={grades.get('C', 0)} · D={grades.get('D', 0)}",
        f"[cyan]Triage:[/cyan] new={statuses.get('new', 0)} · saved={statuses.get('saved', 0)} · "
        f"applied={statuses.get('applied', 0)} · interviewing={statuses.get('interviewing', 0)} · "
        f"dismissed={statuses.get('dismissed', 0)}",
    ]
    if stats["last_run"]:
        lr = stats["last_run"]
        lines.append(
            f"[cyan]Last Crawl Run:[/cyan] #{lr['run_id']} ({lr['status']}, "
            f"fetched={lr['jobs_fetched']}, new={lr['jobs_new']}, errors={len(lr['errors'])})"
        )
    console.print(Panel("\n".join(lines), title="AI Job Crawler Status", border_style="blue"))


@main.command("demo")
@click.option(
    "--out-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("./demo-output"),
    show_default=True,
    help="Output directory for demo SQLite DB and HTML/MD/JSON/CSV reports.",
)
def demo_cmd(out_dir: Path) -> None:
    """Run a zero-network, zero-API-key end-to-end showcase on bundled fixtures."""
    res = run_demo(out_dir)
    _render_crawl_summary(res.summary)
    _render_jobs_table(res.items, len(res.items), title=f"Offline Demo ({res.profile.name})")
    artefact_lines = [
        f"[cyan]SQLite DB:[/cyan] {res.db_path}",
        *(f"[cyan]{k.upper()}:[/cyan] {path}" for k, path in res.exported_files.items()),
    ]
    console.print(Panel("\n".join(artefact_lines), title="Demo Artefacts", border_style="green"))


@main.command("catalog-export")
@click.option(
    "--config",
    "config_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Path to crawler.yaml configuration file.",
)
@click.option(
    "--db",
    "db_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Override SQLite database path.",
)
@click.option(
    "--out-dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("site/data"),
    show_default=True,
    help="Destination directory for static catalog.json and taxonomy.json.",
)
@click.option(
    "--max-jobs",
    type=int,
    default=2500,
    show_default=True,
    help="Maximum active roles to include in static catalog.json.",
)
@click.option(
    "--max-per-source",
    type=int,
    default=80,
    show_default=True,
    help="Maximum roles per source to preserve company diversity (0 = unlimited).",
)
def catalog_export_cmd(
    config_path: Path | None,
    db_path: Path | None,
    out_dir: Path,
    max_jobs: int,
    max_per_source: int,
) -> None:
    """Export active SQLite jobs and canonical taxonomy for the static GitHub Pages GUI."""
    cfg, cfg_dir = _load_app_config(config_path)
    resolved_db = _resolve_db_path(db_path, cfg, cfg_dir)
    catalog_path, taxonomy_path, count = export_static_catalog(
        resolved_db,
        out_dir,
        max_jobs=max_jobs,
        max_per_source=max_per_source,
    )
    console.print(
        f"[green]Exported static web catalog:[/green] {catalog_path} ({count} roles) "
        f"and {taxonomy_path}."
    )
