"""Unit tests for v0.2 security hardening, exporters, LLM checks, HTTP redirects, and Web GUI."""

from __future__ import annotations

import csv
import io
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from ai_job_crawler import __version__
from ai_job_crawler.config import CrawlPolicyConfig, LLMConfig
from ai_job_crawler.crawler.http import PoliteHttpClient, SSRFBlockedError, validate_url_ssrf_async
from ai_job_crawler.crawler.normalizer import canonicalize_url, infer_seniority
from ai_job_crawler.models import (
    CandidateProfile,
    DimensionScore,
    FitGrade,
    FitmentResult,
    JobStatus,
    JobWithFitment,
    NormalizedJob,
    SeniorityLevel,
    SkillMatch,
    WorkMode,
)
from ai_job_crawler.notifications.webhooks import build_slack_payload
from ai_job_crawler.reporting.exporters import render_csv, render_html, render_markdown
from ai_job_crawler.scoring.llm import LLMReRanker, parse_llm_analysis
from ai_job_crawler.web.app import create_app

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_item(
    *,
    title: str = "Principal AI Security Architect",
    company: str = "Acme AI",
    url: str = "https://example.com/jobs/1",
    location: str = "Remote",
    notes: str = "",
    tags: list[str] | None = None,
    matched_skills: list[str] | None = None,
    missing_skills: list[str] | None = None,
) -> JobWithFitment:
    job = NormalizedJob(
        id=1,
        canonical_url=url,
        content_hash="abc123",
        source_name="greenhouse",
        source_type="greenhouse",
        company=company,
        title=title,
        location=location,
        work_mode=WorkMode.REMOTE,
        tags=tags or [],
    )
    fit = FitmentResult(
        job_id=1,
        profile_hash="hash1",
        scoring_config_hash="cfg1",
        deterministic_score=88.0,
        final_score=88.0,
        grade=FitGrade.A,
        dimensions={
            "skills": DimensionScore(
                name="skills", score=90.0, weight=0.35, weighted_contribution=31.5
            )
        },
        matched_skills=[
            SkillMatch(skill=s, matched_in="required", proficiency=1.0)
            for s in (matched_skills or ["python"])
        ],
        missing_skills=missing_skills or ["rust"],
        summary="Strong match",
    )
    return JobWithFitment(
        job=job,
        fitment=fit,
        status=JobStatus.SAVED,
        notes=notes,
        sources=["greenhouse"],
    )


def test_canonicalize_url_rejects_non_http_schemes_and_malformed_ports() -> None:
    assert canonicalize_url("javascript:alert(1)") == ""
    assert canonicalize_url("JAVASCRIPT:alert(document.cookie)") == ""
    assert canonicalize_url("data:text/html,<script>alert(1)</script>") == ""
    assert canonicalize_url("vbscript:msgbox(1)") == ""
    assert canonicalize_url("file:///etc/passwd") == ""
    assert canonicalize_url("https://example.com:99999/jobs/1") == ""
    assert canonicalize_url("https://example.com:notaport/jobs/1") == ""
    assert canonicalize_url("https://example.com/jobs/1?utm_source=x") == "https://example.com/jobs/1"


def test_render_html_blocks_javascript_href_and_indexes_skills_and_tags() -> None:
    bad_item = _make_item(
        title="XSS Role",
        url="javascript:alert(1)",
        tags=["ZeroTrust", "Agentic"],
        matched_skills=["kubernetes"],
        missing_skills=["terraform"],
    )
    good_item = _make_item(title="Safe Role", url="https://jobs.example.com/42")

    html_out = render_html([bad_item, good_item])
    assert 'href="javascript:' not in html_out
    assert '<span class="job-title">XSS Role</span>' in html_out
    assert 'href="https://jobs.example.com/42"' in html_out
    assert "kubernetes" in html_out
    assert "terraform" in html_out
    assert "zerotrust agentic" in html_out


def test_render_csv_neutralises_formula_injection_prefixes() -> None:
    item = _make_item(
        title="=CMD|' /C calc'!A0",
        company="+HYPERLINK(\"https://evil.example\")",
        location="-2+3+cmd|' /C calc'!A0",
        notes="@SUM(1+1)",
        url="https://example.com/jobs/1",
    )
    tab_item = _make_item(title="\t=1+1", company="\r+1+1")
    csv_out = render_csv([item, tab_item])
    rows = list(csv.DictReader(io.StringIO(csv_out)))
    assert rows[0]["title"].startswith("'=")
    assert rows[0]["company"].startswith("'+")
    assert rows[0]["location"].startswith("'-")
    assert rows[0]["notes"].startswith("'@")
    assert rows[1]["title"].startswith("'\t")
    assert rows[1]["company"].startswith("'\r")
    assert rows[0]["url"] == "https://example.com/jobs/1"


def test_render_markdown_escapes_pipes_and_closing_brackets() -> None:
    item = _make_item(
        title="Staff [AI | Security] Engineer",
        company="Acme | Corp]",
        location="London | Remote]",
        url="https://example.com/jobs/1",
    )
    md = render_markdown([item])
    assert r"Staff [AI \| Security\] Engineer" in md
    assert r"Acme \| Corp\]" in md
    assert r"London \| Remote\]" in md


def test_slack_payload_escapes_mrkdwn_control_characters() -> None:
    item = _make_item(
        title="Sec & AI <Lead> | Principal",
        company="A & B <Corp>",
        location="UK & EU <Remote>",
        url="https://example.com/jobs?a=1&b=2",
    )
    payload = build_slack_payload([item])
    mrkdwn = payload["blocks"][1]["text"]["text"]
    expected_link = (
        "<https://example.com/jobs?a=1&amp;b=2|"
        "Sec &amp; AI &lt;Lead&gt; &#124; Principal>"
    )
    assert expected_link in mrkdwn
    assert "A &amp; B &lt;Corp&gt;" in mrkdwn
    assert "UK &amp; EU &lt;Remote&gt;" in mrkdwn


@pytest.mark.parametrize("bad_score", ["NaN", "Infinity", "-Infinity", float("nan"), float("inf")])
def test_parse_llm_analysis_rejects_non_finite_scores(bad_score: Any) -> None:
    if isinstance(bad_score, str):
        raw = json.dumps({"llm_score": bad_score, "rationale": "Looks good"})
    else:
        raw = '{"llm_score": NaN, "rationale": "Looks good"}'
    with pytest.raises(ValueError, match="finite"):
        parse_llm_analysis(raw, provider="openai", model="gpt-4.1-mini")


@pytest.mark.asyncio
async def test_gemini_uses_x_goog_api_key_header_not_query_param() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        inner = json.dumps({"llm_score": 82, "rationale": "Solid fit."})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": inner}]}}]},
        )

    reranker = LLMReRanker(LLMConfig(provider="gemini", model="gemini-2.5-flash"))
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        text = await reranker._call_provider(client, "prompt", "secret-gemini-key")

    assert "Solid fit." in text
    assert "key=" not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == "secret-gemini-key"


@pytest.mark.asyncio
async def test_http_client_strips_conditional_headers_on_cross_origin_redirect() -> None:
    seen_requests: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((str(request.url), {k.lower(): v for k, v in request.headers.items()}))
        if request.url.host == "origin-a.example":
            return httpx.Response(
                302,
                headers={"Location": "https://origin-b.example/jobs.json"},
            )
        return httpx.Response(200, json={"ok": True})

    policy = CrawlPolicyConfig(
        respect_robots=False,
        allow_local_hosts=True,
        min_delay_seconds=0.0,
        requests_per_second=50.0,
    )
    http = PoliteHttpClient(policy)
    http._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)
    try:
        resp = await http.get(
            "https://origin-a.example/feed",
            etag='"v1"',
            last_modified="Mon, 01 Dec 2026 00:00:00 GMT",
            skip_robots=True,
        )
    finally:
        await http.aclose()

    assert resp.status_code == 200
    assert len(seen_requests) == 2
    assert seen_requests[0][1]["if-none-match"] == '"v1"'
    assert "if-modified-since" in seen_requests[0][1]
    assert "if-none-match" not in seen_requests[1][1]
    assert "if-modified-since" not in seen_requests[1][1]


@pytest.mark.asyncio
async def test_validate_url_ssrf_async_blocks_private_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    loop = asyncio.get_running_loop()

    async def fake_getaddrinfo(host: str, port: int, *args: Any, **kwargs: Any) -> list[Any]:
        del host, port, args, kwargs
        return [(2, 1, 6, "", ("169.254.169.254", 80))]

    monkeypatch.setattr(loop, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(SSRFBlockedError):
        await validate_url_ssrf_async("https://metadata.example/latest")


def test_version_0_2_0_consistency(tmp_path: Path) -> None:
    assert __version__ == "0.2.0"
    app = create_app(tmp_path / "test.db")
    assert app.version == "0.2.0"
    assert CrawlPolicyConfig().user_agent.startswith("AIJobCrawler/0.2")


def test_web_gui_yaml_round_trip_csv_xss_and_seniority_parity() -> None:
    if not shutil.which("node"):
        pytest.skip("Node.js not available")

    storage_path = json.dumps(str(_REPO_ROOT / "site/js/storage.js"))
    parser_path = json.dumps(str(_REPO_ROOT / "site/js/resume_parser.js"))
    scorer_path = json.dumps(str(_REPO_ROOT / "site/js/scorer.js"))
    example_yaml_path = json.dumps(str(_REPO_ROOT / "examples/profile.example.yaml"))

    script = f"""
import fs from "node:fs";
import {{ pathToFileURL }} from "node:url";

const storage = await import(pathToFileURL({storage_path}).href);
const parser = await import(pathToFileURL({parser_path}).href);
const scorer = await import(pathToFileURL({scorer_path}).href);

const sampleProfile = {{
  name: "Alex Morgan",
  headline: "Principal AI Security Architect",
  summary: "Architect specialising in AI security and governance.",
  seniority: "principal",
  track: "hybrid",
  years_experience: 12,
  target_titles: ["Principal AI Security Architect"],
  excluded_titles: ["Intern"],
  skills: [
    {{ name: "ai security", proficiency: 1.0, must_have: true }},
    {{ name: "python", proficiency: 0.9, must_have: false }},
  ],
  certifications: ["CISM"],
  domains: [
    {{ name: "AI Security", weight: 1.5, keywords: ["llm", "prompt injection"] }},
  ],
  preferred_employer_types: ["ai_lab", "security_vendor"],
  avoided_employer_types: ["mssp"],
  preferred_work_modes: ["remote", "hybrid"],
  strict_remote: false,
  preferred_locations: ["UK", "Remote"],
  min_salary: 180000,
  salary_currency: "USD",
  must_have_keywords: ["threat modelling"],
  soft_exclusions: ["shift rotation"],
  hard_dealbreakers: ["top secret clearance"],
  excluded_companies: ["BadCo"],
}};

const yamlOut = storage.buildProfileYaml(sampleProfile);
const roundTripped = parser.parseProfileYaml(yamlOut);

const exampleYaml = fs.readFileSync({example_yaml_path}, "utf8");
const parsedExample = parser.parseProfileYaml(exampleYaml);

const badCustom = scorer.normalizeCustomJob({{
  title: "Engineering Manager, Principal Track",
  company: "Acme",
  url: "javascript:alert(1)",
  description_text: "Lead engineering",
}});
const goodCustom = scorer.normalizeCustomJob({{
  title: "Staff Security Engineer",
  company: "Acme",
  url: "https://acme.example/jobs/7",
  description_text: "Build security systems",
}});

const csvText = storage.buildCsvExport(
  [{{
    job: {{
      canonical_url: "https://example.com/1",
      title: "=HYPERLINK(1)",
      company: "+Evil",
      work_mode: "remote",
      location: "-London",
      sources: ["greenhouse"],
    }},
    fitment: {{
      grade: "A",
      final_score: 90,
      matched_skills: [{{ skill: "python" }}],
      missing_skills: [],
      summary: "Great",
    }},
  }}],
  {{ "https://example.com/1": {{ status: "saved", notes: "@formula" }} }}
);

const htmlText = storage.buildStandaloneHtmlExport(
  [
    {{
      job: {{
        canonical_url: "javascript:alert(1)",
        title: "Bad",
        company: "X",
        work_mode: "remote",
      }},
      fitment: {{ grade: "B", final_score: 70, summary: "S" }},
    }},
    {{
      job: {{
        canonical_url: "custom://jd/123",
        title: "Local Custom",
        company: "Y",
        work_mode: "remote",
      }},
      fitment: {{ grade: "A", final_score: 85, summary: "S" }},
    }},
    {{
      job: {{
        canonical_url: "https://ok.example/1",
        title: "Good",
        company: "Z",
        work_mode: "remote",
      }},
      fitment: {{ grade: "A", final_score: 90, summary: "S" }},
    }},
  ],
  sampleProfile,
  {{}}
);

const tax = parser.buildTaxonomyMatcher({{
  skills: {{}},
  certifications: {{}},
  role_synonyms: {{}},
}});
const mgrResume = parser.extractProfileFromResumeText(
  "Jane Doe\\nSecurity Engineering Manager (former Principal Engineer)\\n10+ years of experience",
  tax
);

console.log(JSON.stringify({{
  yamlOut,
  roundTripped,
  parsedExample,
  badCustom,
  goodCustom,
  csvText,
  htmlText,
  mgrSeniority: mgrResume.seniority,
}}));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)

    # 1. Python PyYAML + Pydantic CandidateProfile validates JS-exported YAML cleanly
    py_loaded = yaml.safe_load(data["yamlOut"])
    validated = CandidateProfile.model_validate(py_loaded)
    assert validated.summary == "Architect specialising in AI security and governance."
    assert len(validated.domains) == 1
    assert validated.domains[0].name == "AI Security"
    assert validated.domains[0].keywords == ["llm", "prompt injection"]
    assert validated.preferred_employer_types == ["ai_lab", "security_vendor"]
    assert validated.avoided_employer_types == ["mssp"]
    assert validated.must_have_keywords == ["threat modelling"]

    # 2. Pure-JS parseProfileYaml round-trips all fields including domains & skills
    rt = data["roundTripped"]
    assert rt["summary"] == validated.summary
    assert rt["domains"][0]["name"] == "AI Security"
    assert rt["domains"][0]["keywords"] == ["llm", "prompt injection"]
    assert rt["preferred_employer_types"] == ["ai_lab", "security_vendor"]
    assert rt["avoided_employer_types"] == ["mssp"]
    assert rt["must_have_keywords"] == ["threat modelling"]
    assert rt["skills"][0]["must_have"] is True

    # 3. Pure-JS parseProfileYaml also parses examples/profile.example.yaml
    ex = data["parsedExample"]
    assert ex["name"] == "Alex Morgan"
    assert len(ex["domains"]) == 3
    assert "llm security" in ex["domains"][0]["keywords"]

    # 4. Custom JD URL validation & seniority alignment with normalizer.py
    assert data["badCustom"]["canonical_url"].startswith("custom://jd/")
    assert data["goodCustom"]["canonical_url"] == "https://acme.example/jobs/7"
    assert data["badCustom"]["inferred_seniority"] == infer_seniority(
        "Engineering Manager, Principal Track"
    ).value
    assert data["mgrSeniority"] == SeniorityLevel.MANAGER.value

    # 5. Browser CSV formula neutralisation & HTML export link safety
    assert "\"'=HYPERLINK(1)\"" in data["csvText"]
    assert "\"'+Evil\"" in data["csvText"]
    assert "\"'-London\"" in data["csvText"]
    assert "\"'@formula\"" in data["csvText"]
    assert "javascript:" not in data["htmlText"]
    assert "custom://jd/" not in data["htmlText"]
    assert "<span>Local Custom</span>" in data["htmlText"]
    assert 'href="https://ok.example/1"' in data["htmlText"]
