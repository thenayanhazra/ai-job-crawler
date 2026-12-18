# AI Job Crawler

[![CI](https://github.com/thenayanhazra/ai-job-crawler/actions/workflows/ci.yml/badge.svg)](https://github.com/thenayanhazra/ai-job-crawler/actions/workflows/ci.yml)
[![GitHub Pages](https://github.com/thenayanhazra/ai-job-crawler/actions/workflows/pages.yml/badge.svg)](https://thenayanhazra.github.io/ai-job-crawler/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Deterministic-first multi-source job crawler and hybrid fitment scoring engine that discovers roles across public ATS boards, remote aggregators, RSS feeds, and career pages — then ranks every opening against your resume and structured candidate profile.

> **Zero-Install Web GUI (GitHub Pages):** Try it directly in your browser at **[https://thenayanhazra.github.io/ai-job-crawler/](https://thenayanhazra.github.io/ai-job-crawler/)** — drop or paste your resume (`.pdf`, `.docx`, `.md`, `.txt`, `.json`, `.yaml`, LinkedIn text) with **100% local in-browser parsing** (your CV never leaves your device) to rank a live catalog across **39 verified AI, Security, Cloud & FinTech boards** refreshed every 12 hours via GitHub Actions. Includes **OS-aware Dark Mode**, **Score Any Custom JD** scratchpad, **live 5-dimension weight sliders**, **multi-profile presets**, **URL deep-link filters** (`?q=...&remote=true&grade=A&domain=...&source=...&preset=...` with one-click Copy Filter Link), **Tailored Resume Brief** (deterministic matched strengths, bullet angles, skill gaps, and one-click Markdown copy — optionally upgradable with BYOK AI), **Application Pipeline Kanban board** (`Saved → Applied → Interviewing`), **keyboard triage shortcuts** (`j`/`k`/`s`/`a`/`i`/`x`/`/`/`o`/`d`/`?`), freshness & salary filters, CSV/HTML/YAML exports, and optional BYOK AI Deep Review.

## Architecture

```mermaid
flowchart LR
  subgraph Profile["1. Profile Ingestion"]
    RES["Resume (.pdf/.docx/.md/.txt)"] --> PARSE["Parser & Taxonomy"]
    YAML["profile.yaml (gitignored)"] --> PARSE
  end

  subgraph Crawler["2. Multi-Source Crawler"]
    ATS["Tier 1 ATS APIs\nGreenhouse · Lever · Ashby\nWorkable · SmartRecruiters"]
    FEEDS["Tier 2 Public Feeds & RSS\nHimalayas · Jobicy · HN Algolia\nWeWorkRemotely · RemoteOK · Arbeitnow"]
    GEN["Tier 3 Career Pages\nJSON-LD · HTML · Optional Playwright"]
    POLITE["PoliteHttpClient\nrobots.txt · Rate Limit · ETag\nSSRF & Size Guards · Circuit Breaker"]
    ATS & FEEDS & GEN --> POLITE
  end

  subgraph Store["3. SQLite WAL"]
    DB[("3-Stage Dedup\nProvenance · Score Cache\nTriage & Notes")]
  end

  subgraph Score["4. Hybrid Fitment Engine"]
    S1["Stage 1: Deterministic 0–100\nSkills 35% · Title 20% · Domain 15%\nTF-IDF/BM25 15% · Constraints 15%"]
    S2["Stage 2: Optional LLM Top-K\nOpenAI · Anthropic · Gemini · Ollama\nPrompt-Injection Fenced"]
    S1 --> S2
  end

  subgraph Out["5. Triage & Delivery"]
    CLI["Rich CLI (job-crawler)"]
    WEB["Local FastAPI Dashboard"]
    EXP["HTML · Markdown · JSON · CSV"]
    HOOK["Slack & Discord Webhooks"]
  end

  PARSE --> S1
  POLITE --> DB --> S1
  S2 --> DB --> CLI & WEB & EXP & HOOK
```

## Key Features

- **Dual Profile Input (`profile import`)**: Parse `.pdf`, `.docx`, `.md`, or `.txt` resumes into an editable, Pydantic-validated `profile.yaml` (gitignored by default) to control target titles, seniority altitude, career track (`ic`, `management`, `hybrid`, `advisory`), preferred/avoided employer archetypes, work modes, locations, salary floor, soft exclusions, and hard dealbreakers.
- **12 Source Adapters + Optional Playwright**:
  - **Tier 1 Public ATS APIs**: Greenhouse (two-phase summary/detail + ETag caching), Lever, Ashby (`?includeCompensation=true`), Workable, SmartRecruiters.
  - **Tier 2 Public Aggregators & RSS**: Himalayas, Jobicy, Hacker News "Who is Hiring" (Algolia), WeWorkRemotely RSS (`defusedxml`), RemoteOK, Arbeitnow.
  - **Tier 3 Generic Career Pages**: ATS URL auto-upgrade, `schema.org/JobPosting` JSON-LD, OpenGraph/semantic HTML, shallow link discovery, and optional headless Playwright rendering (`--browser` / `render_js: true`).
- **Hybrid Two-Stage Fitment Engine**:
  - **Stage 1 (Always-on, zero API keys)**: Transparent `0–100` score across five weighted dimensions with matched/missing skills, evidence notes, penalties, dealbreaker caps (`<= 25.0`), and Grades `A`–`D`.
  - **Stage 2 (Optional LLM Deep Review)**: Pluggable Top-K re-ranking over direct `httpx` REST (OpenAI, Anthropic, Gemini, or local Ollama) with Unicode Bidi stripping, `<untrusted_job_posting>` prompt-injection fencing, strict JSON schema validation, and graceful fallback to Stage 1.
- **Triage, Reports, Local Dashboard & Automation**:
  - Rich CLI (`job-crawler`), SQLite WAL persistence with 3-stage deduplication and incremental `--new-only` views.
  - Self-contained interactive HTML report (inline CSS/JS filter & sort, zero external CDNs), Markdown digest, JSON, and CSV exports.
  - Localhost-bound FastAPI web dashboard (`job-crawler serve`) for one-click triage (`saved`, `applied`, `interviewing`, `dismissed`) and notes.
  - Slack (Block Kit) and Discord (Embed) webhook alerts with `--dry-run` and deduplication, plus an opt-in [scheduled GitHub Actions workflow](.github/workflows/scheduled-crawl.yml) (see [setup guide](docs/architecture.md#4-scheduled-github-actions-workflow)).

## Quick Start

```bash
# 1. Install editable with dev dependencies (Python 3.11+)
pip install -e ".[dev]"

# Optional: enable headless browser rendering for JS-heavy career pages
pip install -e ".[browser]"

# 2. Try the zero-network offline demo immediately
job-crawler demo --out-dir ./demo-output

# 3. Initialise starter configuration and privacy-safe .gitignore rules
job-crawler init

# 4. Import your local resume into profile.yaml and validate it
job-crawler profile import /path/to/resume.pdf -o profile.yaml
job-crawler profile validate --profile profile.yaml

# 5. Crawl, score, inspect, and launch the local triage dashboard
job-crawler run --config crawler.yaml --profile profile.yaml --export-format html --export-output report.html
job-crawler list --grade A,B --new-only
job-crawler show 1
job-crawler mark 1 saved --note "Strong architecture remit"
job-crawler serve --host 127.0.0.1 --port 8080
```

## CLI Reference

| Command | Purpose |
|---|---|
| `job-crawler init` | Create starter `crawler.yaml`, `profile.example.yaml`, and privacy-safe `.gitignore` entries |
| `job-crawler profile import <resume>` | Parse `.pdf`/`.docx`/`.md`/`.txt` resume into validated `profile.yaml` (supports `--merge`) |
| `job-crawler profile show` | Inspect normalised profile in terminal or `--json` |
| `job-crawler profile validate` | Validate `profile.yaml` against `CandidateProfile` |
| `job-crawler crawl` | Crawl configured sources into SQLite (`--source`, `--browser`, `--dry-run`) |
| `job-crawler score` | Run Stage 1 deterministic scoring + optional `--llm --top-k N` deep review |
| `job-crawler run` | Full pipeline: crawl -> score -> optional `--export-format` -> optional `--notify` |
| `job-crawler list` / `search` | Filter and search roles (`--min-score`, `--grade`, `--new-only`, `--status`, `--work-mode`, `--json`) |
| `job-crawler show <id>` | Inspect per-dimension breakdown, matched/missing skills, and LLM review |
| `job-crawler mark <id> <status>` | Update triage status (`new`, `saved`, `applied`, `interviewing`, `dismissed`) and `--note` |
| `job-crawler export` | Export self-contained `html`, `md`, `json`, or `csv` reports |
| `job-crawler catalog-export` | Export static `catalog.json` and `taxonomy.json` bundles for the GitHub Pages Web GUI |
| `job-crawler notify` | Deliver Slack/Discord alerts for new high-fit matches (`--min-grade`, `--dry-run`) |
| `job-crawler serve` | Launch local FastAPI triage dashboard (`127.0.0.1:8080`) |
| `job-crawler status` | View DB counts, grade distribution, triage breakdown, and latest crawl run |
| `job-crawler demo` | Zero-network, zero-API-key end-to-end showcase using bundled fixtures |

## Crawl Ethics, Privacy & Security

- **Strict Anti-Bot Policy**: Honours `robots.txt` (`Crawl-Delay` and `Disallow`), enforces per-host rate limiting and bounded concurrency, and automatically detects HTTP `403`/`429`, Cloudflare challenges, CAPTCHAs, and login walls — tripping a circuit breaker and logging an isolated warning. **AI Job Crawler never solves, clicks through, or bypasses CAPTCHAs or authentication walls.**
- **Security Hardening**: Rejects non-HTTP(S) schemes and private/loopback/link-local SSRF destinations by default (`allow_local_hosts: false`), caps HTTP payloads at 5 MB, parses RSS/Atom via `defusedxml` (XXE-safe), strips Unicode Bidi characters, and fences untrusted job descriptions in `<untrusted_job_posting>` tags before any optional LLM call.
- **Privacy by Default**: Local `profile.yaml`, `crawler.yaml`, resumes (`*.pdf`, `*.docx`), `.job_crawler/`, SQLite databases, and `.env` are gitignored. API keys and webhook URLs are read strictly from environment variables and rejected if placed in YAML.

## Development & Verification

```bash
ruff check ai_job_crawler/ tests/
pytest -v tests/unit/ tests/integration/ tests/e2e/
job-crawler demo --out-dir /tmp/ai_job_crawler_demo_check
```

See [docs/architecture.md](docs/architecture.md) for detailed scoring mathematics, adapter contracts, and [scheduled workflow setup](docs/architecture.md#4-scheduled-github-actions-workflow).

## Licence

MIT Licence — see [LICENSE](LICENSE).
