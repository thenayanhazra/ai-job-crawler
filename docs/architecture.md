# Architecture & Scoring Design

This document details the internal architecture, deterministic scoring mathematics, crawl ethics guardrails, and adapter extension contract for **AI Job Crawler**.

## 1. Acyclic Module Layering

Every package obeys a strict acyclic import graph:

1. `models.py` — pure Pydantic v2 contracts and `StrEnum`s (`stdlib` + `pydantic` only).
2. `config.py` — YAML configuration, env-var secret resolution, and `scoring_config_hash`.
3. `profile/` — boundary-aware `SkillTaxonomy`, multi-format resume parsing (`.pdf`, `.docx`, `.md`, `.txt`, `.yaml`, `.json`), extraction, merging, and canonical `profile_hash`.
4. `storage/` — SQLite WAL schema, forward-only `schema_migrations`, and `JobRepository` (3-stage dedup, multi-source provenance, score cache, triage, HTTP ETag cache).
5. `crawler/` — `JobNormaliser`, `PoliteHttpClient`, optional `PlaywrightBrowserClient`, 12 source adapters, and bounded async `CrawlEngine`.
6. `scoring/` — Stage 1 deterministic `FitmentScorer` and optional Stage 2 prompt-fenced `LLMReRanker`.
7. `reporting/`, `notifications/`, `web/` — self-contained HTML/MD/JSON/CSV exporters, Slack/Discord webhooks, and localhost FastAPI triage dashboard.
8. `cli.py` & `demo.py` — thin composition roots.

## 2. Deterministic Fitment Mathematics (Stage 1)

Given normalised dimension weights summing to `1.0` (defaults: `skills=0.35`, `title=0.20`, `domain=0.15`, `similarity=0.15`, `constraints=0.15`):

$$\text{raw\_score} = \sum_{d} w_d \cdot S_d$$

- **Skills & Credentials (`0.35`)**: Splits job descriptions into Required (`72%`) and Preferred (`28%`) sections when headings are present; weights matches by candidate proficiency (`0.65 + 0.35 * proficiency`); applies symmetric certification equivalency bonuses (up to `+12`, capped at `100`); flags missing `must_have` skills/keywords (`-10` penalty each).
- **Title, Seniority & Track (`0.20`)**: Expands role synonyms and blends token Jaccard (`65%`) with character-bigram Dice (`35%`), combined with ordinal seniority distance (`0..8`), career track alignment (`ic`, `management`, `hybrid`, `advisory`), and required-years fit (re-weighted `70/30` when years are omitted).
- **Domain & Employer Archetype (`0.15`)**: Profile-driven keyword saturation curve $100 \cdot (1 - e^{-0.45 \cdot h})$ blended `70/30` with preferred/avoided employer archetype matching.
- **Lexical Similarity (`0.15`)**: Pure-Python unigram+bigram sublinear TF-IDF cosine (`55%`) + normalised BM25 (`45%`), calibrated via $100 \cdot s^{0.65}$ with single-job cold-start IDF fallback.
- **Practical Constraints (`0.15`)**: Work mode (`40%`), location/region (`30%`), and FX-converted salary floor (`30%`; explicitly neutral `0.75` when unlisted).
- **Penalties & Disqualification**: Soft exclusions subtract `-15` each (total soft penalty capped at `-30`). Hard dealbreakers, `excluded_titles`, `excluded_companies`, or `strict_remote` violations set `disqualified=True`, cap `final_score <= 25.0`, and force Grade `D`.
- **Stage 2 LLM Blending**: When enabled on Top-K matches, `final_score = w * deterministic_score + (1 - w) * clamp(llm_score, 0, 100)` (default `w = 0.70`), preserving disqualification caps and falling back cleanly to Stage 1 on any missing API key or error.

## 3. Authoring a New Source Adapter

Implement the `SourceAdapter` protocol in `ai_job_crawler/crawler/adapters/`:

```python
class CustomAdapter:
    source_type: str = "custom"

    async def fetch(self, source, http, repo=None, browser=None) -> list[RawJob]:
        resp = await http.get(source.url)
        ...
```

Register the adapter in `ADAPTER_REGISTRY` inside `ai_job_crawler/crawler/adapters/__init__.py` and add its type literal to `SourceType` in `ai_job_crawler/config.py`. All network requests must go through `PoliteHttpClient` (or `PlaywrightBrowserClient`) so `robots.txt`, SSRF rules, response caps, and anti-bot circuit breakers are enforced uniformly.

## 4. Scheduled GitHub Actions Workflow

The repository includes an opt-in workflow at [`.github/workflows/scheduled-crawl.yml`](../.github/workflows/scheduled-crawl.yml) for private scheduled crawls and digest delivery:

1. **Configure repository secrets** under **Settings → Secrets and variables → Actions**:
   - `CRAWLER_PROFILE_YAML`: your private `profile.yaml` contents (never committed to git).
   - `CRAWLER_CONFIG_YAML` *(optional)*: custom `crawler.yaml` (defaults to `examples/crawler.example.yaml`).
   - `SLACK_WEBHOOK_URL` / `DISCORD_WEBHOOK_URL` *(optional)*: webhook destination for Grade A/B alerts.
   - `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, or `GEMINI_API_KEY` *(optional)*: credentials if Stage 2 LLM re-ranking is enabled.
2. **Test manually** via **Actions → Scheduled Job Crawl → Run workflow** (`workflow_dispatch`), toggling `enable_llm` and `send_notifications` as desired. HTML, Markdown, and JSON reports are uploaded as 14-day workflow artefacts.
3. **Enable weekday automation** by uncommenting the `schedule:` cron trigger (`0 7 * * 1-5`) in `.github/workflows/scheduled-crawl.yml`.
