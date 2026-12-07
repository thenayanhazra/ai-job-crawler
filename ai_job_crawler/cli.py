"""Click + Rich command-line interface for AI Job Crawler (``job-crawler``)."""

from __future__ import annotations

from pathlib import Path
from typing import NoReturn

import click
from pydantic import ValidationError
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from ai_job_crawler import __version__
from ai_job_crawler.models import CandidateProfile
from ai_job_crawler.profile.extractor import dump_profile_yaml
from ai_job_crawler.profile.parser import (
    SUPPORTED_STRUCTURED_EXTENSIONS,
    ProfileParseError,
    load_profile,
    read_structured_profile_raw,
)
from ai_job_crawler.profile.taxonomy import SkillTaxonomy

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
        "# AI Job Crawler (privacy-safe defaults)\n"
        + "\n".join(_PRIVACY_GITIGNORE_ENTRIES)
        + "\n"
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
