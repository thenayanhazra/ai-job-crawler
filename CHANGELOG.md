# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.3.0] - 2026-12-18

### Added
- **URL query-param deep links** (`?q=`, `?remote=`, `?grade=`, `?domain=`, `?source=`, `?preset=`, `?posted=`, `?salary_only=`, `?status=`, `?sort=`) in the GitHub Pages Web GUI with history sync and **Copy filter link**.
- **Tailored Resume Brief** in the job detail pane showing top 3 matched strengths/bullet angles, missing skills/keywords to address, one-click **Copy Brief (Markdown)**, and optional BYOK AI Deep Review integration.
- Offset pagination (`limit`, `offset`, `has_more`) on `/api/jobs` and live **Load more** controls in the local FastAPI dashboard.

## [0.2.0] - 2026-12-17

### Added
- Zero-CLI GitHub Pages Web GUI (`https://thenayanhazra.github.io/ai-job-crawler/`) with dark mode, custom JD scorer, interactive scoring weight sliders, Kanban pipeline board, and local browser resume parser (`.pdf`, `.docx`, `.md`, `.txt`, `.json`, `.yaml`/`.yml`).
- Scheduled 12-hour catalog refresh workflow crawling 39 public ATS boards and remote feeds into static JSON.
- Offline end-to-end test suite (Tiers 1–5, 212 passing tests).
- Automated GitHub Release workflow with wheel/sdist build artefacts and opt-in PyPI OIDC Trusted Publisher job.
- Grouped Dependabot configuration and SHA-pinned GitHub Actions workflows.

### Changed
- Updated Anthropic BYOK default model in the Web GUI from retired `claude-sonnet-4-5` to live `claude-sonnet-5-5`.
- Switched Gemini API authentication from URL `?key=` query parameters to the `x-goog-api-key` HTTP header in both CLI and browser clients.
- Switched async SSRF DNS lookups to `asyncio.get_running_loop().getaddrinfo` and stripped conditional headers on cross-origin redirects.
- Removed robots-disallowed `wise` SmartRecruiters feed from `examples/pages_catalog.yaml` so scheduled catalog refreshes run with zero source errors.

### Fixed
- Blocked `javascript:` / non-`http(s)` URL schemes in URL normalisation, HTML reports, FastAPI dashboard, and standalone Web GUI HTML exports.
- Added CSV formula injection neutralisation (`=`, `+`, `-`, `@`, `\t`, `\r`) to both Python and browser CSV exporters.
- Preserved `summary`, `domains`, `preferred_employer_types`, `avoided_employer_types`, and `must_have_keywords` in Web GUI `Save YAML` exports and added `.yaml`/`.yml` import support.
- Invalidated `state.llmCache` on profile switches, resume uploads, and scoring weight adjustments; fixed `j`/`k` navigation guard and `.kanban-card` keyboard activation.
- Rejected non-finite (`NaN`/`Infinity`) Stage 2 LLM scores in both Python and browser parsers.
- Escaped Markdown table pipes/brackets in digest exports and Slack mrkdwn special characters in webhook notifications.

## [0.1.0] - 2026-12-08

### Added
- Initial multi-source job crawler, deterministic + optional LLM hybrid fitment scoring engine, SQLite storage, CLI, FastAPI dashboard, webhooks, and HTML/Markdown/JSON/CSV exporters.
