"""Unit tests for FastAPI /api/jobs pagination, URL deep-link filters, and Tailored Resume Brief."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ai_job_crawler.models import NormalizedJob, WorkMode
from ai_job_crawler.storage import JobRepository
from ai_job_crawler.web.app import create_app

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _seed_jobs(db_path: Path, count: int = 7) -> None:
    with JobRepository(db_path) as repo:
        for i in range(1, count + 1):
            job = NormalizedJob(
                canonical_url=f"https://example.com/jobs/{i}",
                content_hash=f"hash-{i}",
                source_name="greenhouse",
                source_type="greenhouse",
                company=f"Acme {i}",
                title=f"Security Engineer {i}",
                location="Remote",
                work_mode=WorkMode.REMOTE,
                description_text=f"Role {i} working on Python, AWS, and AppSec.",
            )
            repo.upsert_job(job)


def test_fastapi_jobs_pagination_limit_offset_and_dashboard_markup(tmp_path: Path) -> None:
    db_path = tmp_path / "pagination.db"
    _seed_jobs(db_path, count=7)

    app = create_app(db_path)
    with TestClient(app) as client:
        # Page 1
        r1 = client.get("/api/jobs", params={"limit": 3, "offset": 0})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["total"] == 7
        assert d1["limit"] == 3
        assert d1["offset"] == 0
        assert d1["has_more"] is True
        assert len(d1["items"]) == 3

        # Page 2
        r2 = client.get("/api/jobs", params={"limit": 3, "offset": 3})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["total"] == 7
        assert d2["offset"] == 3
        assert d2["has_more"] is True
        assert len(d2["items"]) == 3

        # Page 3 (final partial page)
        r3 = client.get("/api/jobs", params={"limit": 3, "offset": 6})
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["total"] == 7
        assert d3["offset"] == 6
        assert d3["has_more"] is False
        assert len(d3["items"]) == 1

        # All pages are disjoint and cover all 7 seeded jobs
        seen_ids = {
            item["job"]["id"]
            for page in (d1, d2, d3)
            for item in page["items"]
        }
        assert len(seen_ids) == 7

        # Past end returns empty items cleanly
        r4 = client.get("/api/jobs", params={"limit": 3, "offset": 20})
        assert r4.status_code == 200
        d4 = r4.json()
        assert d4["items"] == []
        assert d4["total"] == 7
        assert d4["has_more"] is False

        # Dashboard HTML renders total count banner and Load more pagination button
        html = client.get("/").text
        assert 'id="listMeta"' in html
        assert 'id="loadMoreBtn"' in html
        assert 'params.set("offset"' in html


def test_web_gui_url_filter_parsing_and_tailored_resume_brief() -> None:
    if not shutil.which("node"):
        pytest.skip("Node.js not available")

    storage_path = json.dumps(str(_REPO_ROOT / "site/js/storage.js"))
    scorer_path = json.dumps(str(_REPO_ROOT / "site/js/scorer.js"))
    llm_path = json.dumps(str(_REPO_ROOT / "site/js/llm.js"))

    script = f"""
import {{ pathToFileURL }} from "node:url";

const storage = await import(pathToFileURL({storage_path}).href);
const scorer = await import(pathToFileURL({scorer_path}).href);
const llm = await import(pathToFileURL({llm_path}).href);

const parsedValid = storage.parseUrlFilters(
  "?q=AppSec&remote=true&grade=a&domain=AI+Security&source=greenhouse&preset=ml-engineer&posted=7&salary_only=1&sort=newest"
);
const parsedRemoteOne = storage.parseUrlFilters("?q=Cloud+Security&remote=1&grade=B");
const parsedMalformed = storage.parseUrlFilters(
  "?q=%E0%A4%A&grade=ZZ&source=<script>alert(1)</script>&preset=../../etc/passwd&posted=999&mode=telepathic"
);
const parsedEmpty = storage.parseUrlFilters("");

const serializedEmpty = storage.buildFilterQueryString({{
  query: "",
  workMode: "",
  grade: "",
  domain: "",
  source: "",
  postedDays: 0,
  status: "",
  salaryOnly: false,
  sortBy: "score_desc",
}}, "");

const serializedActive = storage.buildFilterQueryString({{
  query: "AI Security",
  workMode: "remote",
  grade: "A",
  domain: "AppSec",
  source: "greenhouse",
  postedDays: 14,
  status: "",
  salaryOnly: false,
  sortBy: "score_desc",
}}, "ai_security");

const sampleJob = {{
  title: "Principal AI Security Architect",
  company: "Frontier Labs",
  location: "London, UK",
  work_mode: "remote",
  canonical_url: "https://jobs.example.com/ai-sec",
  tags: ["AI Security", "LLM"],
  description_text:
    "Own AI security, LLM prompt injection defences, threat modelling, Python, Kubernetes, Rust.",
}};

const sampleProfile = {{
  name: "Alex Morgan",
  seniority: "principal",
  years_experience: 12,
  skills: [
    {{ name: "ai security", proficiency: 1.0, must_have: true }},
    {{ name: "python", proficiency: 0.95, must_have: false }},
    {{ name: "kubernetes", proficiency: 0.9, must_have: false }},
  ],
  domains: [
    {{
      name: "AI & Agent Security",
      keywords: ["ai security", "llm", "prompt injection", "threat modelling"],
      weight: 1.5,
    }},
  ],
}};

const sampleFitment = {{
  final_score: 88.5,
  grade: "A",
  matched_skills: [
    {{ skill: "ai security", matched_in: "required", proficiency: 1.0 }},
    {{ skill: "python", matched_in: "required", proficiency: 0.95 }},
    {{ skill: "kubernetes", matched_in: "preferred", proficiency: 0.9 }},
  ],
  missing_skills: ["rust", "ebpf"],
  dimensions: {{
    skills: {{
      name: "skills",
      score: 90,
      evidence: ["Required matched: 2/3.", "Certifications matched: CISM."],
    }},
    title: {{ name: "title", score: 92, evidence: ["Best title match: 92%."] }},
    domain: {{ name: "domain", score: 95, evidence: ["Domain matches: AI & Agent Security (4)."] }},
  }},
  disqualification_reasons: [],
  penalties_applied: [],
  llm_analysis: null,
}};

const detBrief = scorer.buildTailoredResumeBrief(sampleJob, sampleFitment, sampleProfile);

const aiFitment = {{
  ...sampleFitment,
  llm_analysis: {{
    provider: "openai",
    model: "gpt-4.1-mini",
    llm_score: 91,
    rationale: "Strong architectural alignment for frontier LLM security.",
    talking_points: ["Walk through production prompt-injection guardrail design."],
    resume_tailoring_tips: ["Quantify model red-teaming findings remediated before launch."],
    red_flags: [],
  }},
}};
const aiBrief = scorer.buildTailoredResumeBrief(sampleJob, aiFitment, sampleProfile);
const sparseBrief = scorer.buildTailoredResumeBrief({{}}, {{}}, {{}});

console.log(JSON.stringify({{
  parsedValid,
  parsedRemoteOne,
  parsedMalformed,
  parsedEmpty,
  serializedEmpty,
  serializedActive,
  detBrief,
  aiBrief,
  sparseBrief,
  llmOff: llm.isLLMConfigured({{ provider: "openai", apiKey: "" }}),
  llmKey: llm.isLLMConfigured({{ provider: "openai", apiKey: "sk-test" }}),
  llmOllama: llm.isLLMConfigured({{ provider: "ollama", apiKey: "" }}),
}}));
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)

    # 1. URL filter parsing & safety
    pv = data["parsedValid"]
    assert pv["query"] == "AppSec"
    assert pv["workMode"] == "remote"
    assert pv["grade"] == "A"
    assert pv["domain"] == "AI Security"
    assert pv["source"] == "greenhouse"
    assert pv["preset"] == "ml_engineer"
    assert pv["postedDays"] == 7
    assert pv["salaryOnly"] is True
    assert pv["sortBy"] == "newest"
    assert pv["hasParams"] is True

    pr = data["parsedRemoteOne"]
    assert pr["query"] == "Cloud Security"
    assert pr["workMode"] == "remote"
    assert pr["grade"] == "B"

    pm = data["parsedMalformed"]
    assert pm["grade"] == ""
    assert pm["source"] == ""
    assert pm["preset"] == ""
    assert pm["workMode"] == ""
    assert pm["postedDays"] == 0

    assert data["parsedEmpty"]["hasParams"] is False
    assert data["serializedEmpty"] == ""
    assert "q=AI+Security" in data["serializedActive"]
    assert "remote=true" in data["serializedActive"]
    assert "grade=A" in data["serializedActive"]
    assert "preset=ai_security" in data["serializedActive"]

    # 2. Deterministic Tailored Resume Brief
    db = data["detBrief"]
    assert db["roleTitle"] == "Principal AI Security Architect"
    assert db["company"] == "Frontier Labs"
    assert db["isAiUpgraded"] is False
    assert len(db["strengths"]) == 3
    assert any("ai security" in s["label"].lower() for s in db["strengths"])
    assert any("ai & agent security" in s["label"].lower() for s in db["strengths"])
    assert [g["skill"] for g in db["gaps"]] == ["rust", "ebpf"]
    assert (
        "# Tailored Resume Brief: Principal AI Security Architect — Frontier Labs"
        in db["markdown"]
    )
    assert "## Top Matched Strengths & Suggested Bullet Angles" in db["markdown"]
    assert "## Missing Skills / Keywords to Address" in db["markdown"]
    assert "**rust:**" in db["markdown"]

    # 3. AI-Upgraded Tailored Resume Brief & sparse fallback
    ab = data["aiBrief"]
    assert ab["isAiUpgraded"] is True
    assert "Quantify model red-teaming findings remediated before launch." in ab["aiTailoringTips"]
    assert "## AI Deep Review Upgrade" in ab["markdown"]

    sb = data["sparseBrief"]
    assert len(sb["strengths"]) >= 1
    assert "# Tailored Resume Brief:" in sb["markdown"]

    # 4. BYOK LLM config check helper
    assert data["llmOff"] is False
    assert data["llmKey"] is True
    assert data["llmOllama"] is True
