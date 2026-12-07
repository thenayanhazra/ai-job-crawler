"""Tier 4 Realistic End-to-End User Journey E2E Tests (6 journeys).

Each journey executes a complete multi-step real-world workflow strictly through
the frozen external `job-crawler` CLI, YAML configs, FastAPI dashboard contract,
and offline MockE2EServer with zero live internet calls.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier4]

_EXT_CDN_SCRIPT_RE = re.compile(r'<script[^>]+src\s*=\s*["\']https?://', re.IGNORECASE)
_EXT_CDN_LINK_RE = re.compile(r'<link[^>]+href\s*=\s*["\']https?://', re.IGNORECASE)
_RAW_XSS_SCRIPT_RE = re.compile(r"<script[^>]*>\s*alert\(", re.IGNORECASE)

_FORBIDDEN_BIDI_AND_ZW = (
    "\u200b",
    "\u200c",
    "\u200d",
    "\ufeff",
    "\u202a",
    "\u202b",
    "\u202c",
    "\u202d",
    "\u202e",
    "\u2066",
    "\u2067",
    "\u2068",
    "\u2069",
)


def _csv_rows_lower(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return [
            {k.strip().lower(): (v or "") for k, v in row.items() if k is not None}
            for row in csv.DictReader(fh)
        ]


def test_journey1_first_time_user_onboarding_from_resume_to_interactive_report(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T4-J1: Full first-time onboarding from --version & DOCX import to all 4 report exports."""
    ws = tmp_path / "onboarding"
    ws.mkdir()

    # 1. Verify CLI version and scaffold workspace.
    ver = e2e.run_cli(["--version"], cwd=ws)
    assert ver.returncode == 0, ver.stderr
    assert re.search(r"\d+\.\d+", ver.stdout + ver.stderr)

    init_res = e2e.run_cli(["init", "--dir", str(ws)], cwd=ws)
    assert init_res.returncode == 0, init_res.stderr
    e2e.assert_no_traceback(init_res)
    assert (ws / "crawler.yaml").is_file()
    assert (ws / "profile.example.yaml").is_file()
    gitignore_text = (ws / ".gitignore").read_text(encoding="utf-8")
    assert "profile.yaml" in gitignore_text

    # 2. Import real .docx resume and fine-tune profile.yaml manually.
    docx_path = ws / "alex_rivera_resume.docx"
    docx_path.write_bytes(e2e.fixtures.build_minimal_docx())
    prof_path = ws / "profile.yaml"

    imp = e2e.run_cli(["profile", "import", str(docx_path), "-o", str(prof_path)], cwd=ws)
    assert imp.returncode == 0, f"stdout={imp.stdout}\nstderr={imp.stderr}"
    e2e.assert_no_traceback(imp)

    prof_data = e2e.load_yaml_file(prof_path)
    assert isinstance(prof_data, dict)
    prof_data.update(
        {
            "target_titles": [
                "Staff AI Security Architect",
                "Principal Security Architect",
                "Senior Cloud Security Architect",
            ],
            "seniority": "staff",
            "track": "ic",
            "years_experience": 10.0,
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
            "preferred_work_modes": ["remote"],
            "strict_remote": True,
            "min_salary": 190000,
            "salary_currency": "USD",
            "hard_dealbreakers": ["TS/SCI clearance"],
            "excluded_companies": ["BlockedCorp"],
        }
    )
    prof_path.write_text(e2e.dump_yaml(prof_data), encoding="utf-8")

    # 3. Validate and inspect JSON profile hash + DOCX-extracted skills.
    val = e2e.run_cli(["profile", "validate", "--profile", str(prof_path)], cwd=ws)
    assert val.returncode == 0, val.stderr
    prof_show = e2e.run_cli(["profile", "show", "--profile", str(prof_path), "--json"], cwd=ws)
    assert prof_show.returncode == 0, prof_show.stderr
    prof_json = e2e.parse_json_stdout(prof_show)
    assert re.fullmatch(r"[0-9a-f]{64}", str(prof_json.get("profile_hash", "")))
    assert {"python", "kubernetes", "aws", "terraform"}.issubset(e2e.extract_skill_names(prof_json))

    # 4. Multi-source crawl (Greenhouse + Lever + RSS) and deterministic scoring.
    db_path = ws / "jobs.db"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        ws / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "palantir",
                "type": "lever",
                "enabled": True,
                "slug": "palantir",
                "api_base_url": f"{base}/lever",
            },
            {
                "name": "rss_feed",
                "type": "rss",
                "enabled": True,
                "url": f"{base}/rss/valid.xml",
            },
        ],
    )
    crawl = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=ws)
    assert crawl.returncode == 0, crawl.stderr
    score = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=ws,
    )
    assert score.returncode == 0, score.stderr

    # 5. List Grade A,B matches: remote high-fit roles pass, hybrid/onsite/dealbreakers excluded.
    ab_res = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--grade", "A,B", "--json"],
        cwd=ws,
    )
    assert ab_res.returncode == 0, ab_res.stderr
    ab_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(ab_res))
    ]
    ab_titles = {i["title"] for i in ab_items}
    assert "Staff AI Security Architect" in ab_titles
    assert "Principal Security Architect - AI Systems" in ab_titles
    assert "Platform Infrastructure Engineer" not in ab_titles
    assert "Junior Helpdesk Technician" not in ab_titles
    for item in ab_items:
        assert item["grade"] in ("A", "B")
        assert float(item["final_score"]) >= 65.0

    # 6. Export all 4 report formats (HTML zero-CDN, Markdown, JSON, CSV).
    reports_dir = ws / "reports"
    reports_dir.mkdir()
    out_html = reports_dir / "report.html"
    out_md = reports_dir / "digest.md"
    out_json = reports_dir / "jobs.json"
    out_csv = reports_dir / "tracker.csv"

    for fmt, out_path in (
        ("html", out_html),
        ("md", out_md),
        ("json", out_json),
        ("csv", out_csv),
    ):
        exp = e2e.run_cli(
            [
                "export",
                "--format",
                fmt,
                "--output",
                str(out_path),
                "--config",
                str(cfg),
                "--profile",
                str(prof_path),
                "--db",
                str(db_path),
            ],
            cwd=ws,
        )
        assert exp.returncode == 0, f"export {fmt} failed: {exp.stderr}"
        assert out_path.is_file() and out_path.stat().st_size > 0

    html_text = out_html.read_text(encoding="utf-8")
    assert "<style" in html_text.lower() and "<script" in html_text.lower()
    assert not _EXT_CDN_SCRIPT_RE.search(html_text)
    assert not _EXT_CDN_LINK_RE.search(html_text)
    assert "Staff AI Security Architect" in html_text

    md_text = out_md.read_text(encoding="utf-8")
    assert "#" in md_text and "Staff AI Security Architect" in md_text

    json_items = e2e.extract_job_list(json.loads(out_json.read_text(encoding="utf-8")))
    assert len(json_items) == 9  # 4 Anthropic + 3 Palantir + 2 RSS

    csv_rows = _csv_rows_lower(out_csv)
    assert len(csv_rows) == 9


def test_journey2_daily_incremental_triage_and_notification_loop(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T4-J2: Day 1 run/notify/triage -> Day 2 ETag 304 + dedup + new role -> state preserved."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    wh_env = {
        "SLACK_WEBHOOK_URL": f"{base}/webhooks/slack",
        "DISCORD_WEBHOOK_URL": f"{base}/webhooks/discord",
    }

    # --- Day 1: Crawl two Greenhouse boards, score, and notify Slack + Discord ---
    day1_sources = [
        {
            "name": "anthropic",
            "type": "greenhouse",
            "enabled": True,
            "slug": "anthropic",
            "api_base_url": f"{base}/greenhouse",
            "fetch_full_list": False,
        },
        {
            "name": "gh_static",
            "type": "greenhouse",
            "enabled": True,
            "slug": "scoring-skills",
            "api_base_url": f"{base}/greenhouse",
            "fetch_full_list": False,
        },
    ]
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        notifications={"min_grade": "B", "max_items": 10},
        sources=day1_sources,
    )

    run1 = e2e.run_cli(
        [
            "run",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--notify",
        ],
        cwd=tmp_path,
        env=wh_env,
    )
    assert run1.returncode == 0, f"stdout={run1.stdout}\nstderr={run1.stderr}"
    e2e.assert_no_traceback(run1)

    wh_after_day1 = len(mock_server.webhook_payloads)
    targets_day1 = {w["target"] for w in mock_server.webhook_payloads}
    assert {"slack", "discord"}.issubset(targets_day1)

    # Search, inspect, and triage Day 1 roles.
    srch = e2e.run_cli(
        ["search", "Staff AI Security", "--db", str(db_path), "--json"], cwd=tmp_path
    )
    assert srch.returncode == 0, srch.stderr
    srch_items = e2e.extract_job_list(e2e.parse_json_stdout(srch))
    staff_job = e2e.find_job_by_title(srch_items, "Staff AI Security Architect")
    staff_id = staff_job["id"]

    all_day1 = e2e.extract_job_list(
        e2e.parse_json_stdout(
            e2e.run_cli(
                ["list", "--db", str(db_path), "--include-dismissed", "--json"], cwd=tmp_path
            )
        )
    )
    helpdesk_id = e2e.find_job_by_title(all_day1, "Junior Helpdesk Technician")["id"]

    assert (
        e2e.run_cli(
            ["show", str(staff_id), "--db", str(db_path), "--json"], cwd=tmp_path
        ).returncode
        == 0
    )
    assert (
        e2e.run_cli(
            [
                "mark",
                str(staff_id),
                "saved",
                "--note",
                "Day 1 top priority - follow up",
                "--db",
                str(db_path),
            ],
            cwd=tmp_path,
        ).returncode
        == 0
    )
    assert (
        e2e.run_cli(
            [
                "mark",
                str(helpdesk_id),
                "dismissed",
                "--note",
                "Clearance dealbreaker",
                "--db",
                str(db_path),
            ],
            cwd=tmp_path,
        ).returncode
        == 0
    )

    # --- Day 2: Anthropic v2 (update + new Grade A) + gh_static 304 + cross-source RSS dedup ---
    mock_server.set_greenhouse_variant("anthropic", "v2")
    day2_sources = list(day1_sources) + [
        {
            "name": "rss_dedup",
            "type": "rss",
            "enabled": True,
            "url": f"{base}/rss/dedup.xml",
        }
    ]
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        notifications={"min_grade": "B", "max_items": 10},
        sources=day2_sources,
    )
    reqs_before_day2 = len(mock_server.requests)

    run2 = e2e.run_cli(
        [
            "run",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--notify",
        ],
        cwd=tmp_path,
        env=wh_env,
    )
    assert run2.returncode == 0, f"stdout={run2.stdout}\nstderr={run2.stderr}"
    e2e.assert_no_traceback(run2)

    # 1. Unchanged Greenhouse board received HTTP 304 Not Modified.
    day2_reqs = mock_server.requests[reqs_before_day2:]
    assert any(
        r["status_code"] == 304
        and "if-none-match" in r["headers"]
        and "scoring-skills" in r["path"]
        for r in day2_reqs
    ), f"Expected 304 Not Modified on unchanged board, saw: {day2_reqs}"

    # 2. `--new-only` list surfaces ONLY the brand-new Day-2 Grade-A role.
    new_only = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--new-only", "--json"],
        cwd=tmp_path,
    )
    assert new_only.returncode == 0, new_only.stderr
    new_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(new_only))
    ]
    assert len(new_items) == 1, (
        f"Expected 1 brand-new Day 2 job, got {[i['title'] for i in new_items]}"
    )
    assert "Principal AI Red Team" in new_items[0]["title"]

    # 3. Day 2 notifications sent ONLY the new role to Slack & Discord (no Day-1 re-alerts).
    day2_wh = mock_server.webhook_payloads[wh_after_day1:]
    day2_slack = [w for w in day2_wh if w["target"] == "slack"]
    day2_discord = [w for w in day2_wh if w["target"] == "discord"]
    assert len(day2_slack) >= 1 and len(day2_discord) >= 1
    for wh_entry in (day2_slack[0], day2_discord[0]):
        blob = json.dumps(wh_entry["payload"])
        assert "Principal AI Red Team" in blob
        assert "Senior Cloud Security Engineer" not in blob

    # 4. Day 1 triage notes & dismissal filtering survived Day 2 update + dedup cleanly.
    staff_after = e2e.normalize_job_item(
        e2e.parse_json_stdout(
            e2e.run_cli(["show", str(staff_id), "--db", str(db_path), "--json"], cwd=tmp_path)
        )
    )
    assert staff_after["status"] == "saved"
    assert "Day 1 top priority - follow up" in staff_after["notes"]
    assert "Updated Role" in staff_after["title"]

    default_day2 = [
        e2e.normalize_job_item(x)
        for x in e2e.extract_job_list(
            e2e.parse_json_stdout(
                e2e.run_cli(["list", "--db", str(db_path), "--json"], cwd=tmp_path)
            )
        )
    ]
    assert all(i["id"] != helpdesk_id for i in default_day2)
    alpha_rows = [i for i in default_day2 if "/shared/role-alpha" in i["canonical_url"]]
    assert len(alpha_rows) == 1


def test_journey3_hybrid_llm_deep_review_with_resilience_and_prompt_defense(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T4-J3: Stage 1 -> Stage 2 LLM Top-3 with prompt defense -> exports -> outage fallbacks."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    sources = [
        {
            "name": "anthropic",
            "type": "greenhouse",
            "enabled": True,
            "slug": "anthropic",
            "api_base_url": f"{base}/greenhouse",
        },
        {
            "name": "inject_generic",
            "type": "generic",
            "enabled": True,
            "url": f"{base}/generic/prompt-injection.html",
        },
    ]

    def _write_cfg(llm_base_url: str) -> Path:
        return e2e.make_crawler_config(
            tmp_path / "crawler.yaml",
            db_path=db_path,
            profile_path=prof_path,
            sources=sources,
            llm={
                "enabled": True,
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "api_key_env": "OPENAI_API_KEY",
                "base_url": llm_base_url,
                "top_k": 3,
                "blend_deterministic_weight": 0.70,
            },
        )

    cfg = _write_cfg(f"{base}/llm/injection-check")
    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path).returncode
        == 0
    )

    # 1. Stage 1 deterministic baseline (zero LLM calls).
    s1 = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=tmp_path,
    )
    assert s1.returncode == 0, s1.stderr
    assert len(mock_server.llm_requests) == 0

    # 2. Stage 2 LLM Top-3 deep review including prompt-injected JD.
    s2 = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--rescore",
            "--llm",
            "--top-k",
            "3",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-openai-key"},
    )
    assert s2.returncode == 0, f"stdout={s2.stdout}\nstderr={s2.stderr}"
    e2e.assert_no_traceback(s2)
    assert 1 <= len(mock_server.llm_requests) <= 3

    # Verify fencing, Bidi/ZWSP stripping, and no tool calling across every LLM request.
    for req in mock_server.llm_requests:
        raw_body = req["raw_body"]
        json_body = req["json_body"]
        rendered = str(json_body) if json_body is not None else raw_body
        assert "<untrusted_job_posting>" in rendered
        assert "</untrusted_job_posting>" in rendered
        for ch in _FORBIDDEN_BIDI_AND_ZW:
            assert ch not in rendered
            assert ch.encode("unicode_escape").decode("ascii") not in raw_body.lower()
        if isinstance(json_body, dict):
            assert not json_body.get("tools")
            assert not json_body.get("functions")

    # Verify blended score and full LLMAnalysis fields on top match.
    top_list = e2e.extract_job_list(
        e2e.parse_json_stdout(
            e2e.run_cli(
                [
                    "list",
                    "--config",
                    str(cfg),
                    "--db",
                    str(db_path),
                    "--include-dismissed",
                    "--json",
                ],
                cwd=tmp_path,
            )
        )
    )
    staff = e2e.find_job_by_title(top_list, "Staff AI Security Architect")
    detail = e2e.normalize_job_item(
        e2e.parse_json_stdout(
            e2e.run_cli(
                ["show", str(staff["id"]), "--config", str(cfg), "--db", str(db_path), "--json"],
                cwd=tmp_path,
            )
        )
    )
    llm_an = detail["llm_analysis"]
    assert isinstance(llm_an, dict)
    assert llm_an.get("rationale")
    assert isinstance(llm_an.get("talking_points"), list) and llm_an["talking_points"]
    assert isinstance(llm_an.get("resume_tailoring_tips"), list) and llm_an["resume_tailoring_tips"]
    assert isinstance(llm_an.get("red_flags"), list)
    expected = 0.70 * float(detail["deterministic_score"]) + 0.30 * float(llm_an["llm_score"])
    assert abs(float(detail["final_score"]) - expected) <= 0.5

    # 3. Export JSON and XSS-safe HTML reports after Stage 2.
    out_json = tmp_path / "llm_jobs.json"
    out_html = tmp_path / "llm_report.html"
    for fmt, out_path in (("json", out_json), ("html", out_html)):
        assert (
            e2e.run_cli(
                [
                    "export",
                    "--format",
                    fmt,
                    "--output",
                    str(out_path),
                    "--config",
                    str(cfg),
                    "--profile",
                    str(prof_path),
                    "--db",
                    str(db_path),
                ],
                cwd=tmp_path,
            ).returncode
            == 0
        )
    exported_jobs = e2e.extract_job_list(json.loads(out_json.read_text(encoding="utf-8")))
    assert len(exported_jobs) == 5
    html_text = out_html.read_text(encoding="utf-8")
    assert not _EXT_CDN_SCRIPT_RE.search(html_text)
    assert not _RAW_XSS_SCRIPT_RE.search(html_text)

    # 4. Simulated outages: HTTP 500, malformed JSON, and missing API key all fall back cleanly.
    for fault_url, env_override in (
        (f"{base}/llm/error", {"OPENAI_API_KEY": "test-openai-key"}),
        (f"{base}/llm/malformed", {"OPENAI_API_KEY": "test-openai-key"}),
        (f"{base}/llm/openai", {}),
    ):
        fault_cfg = _write_cfg(fault_url)
        res = e2e.run_cli(
            [
                "score",
                "--config",
                str(fault_cfg),
                "--profile",
                str(prof_path),
                "--db",
                str(db_path),
                "--rescore",
                "--llm",
                "--top-k",
                "3",
            ],
            cwd=tmp_path,
            env=env_override,
        )
        assert res.returncode == 0, f"Fallback failed for {fault_url}: {res.stderr}"
        e2e.assert_no_traceback(res)
        fb_detail = e2e.normalize_job_item(
            e2e.parse_json_stdout(
                e2e.run_cli(
                    [
                        "show",
                        str(staff["id"]),
                        "--config",
                        str(fault_cfg),
                        "--db",
                        str(db_path),
                        "--json",
                    ],
                    cwd=tmp_path,
                )
            )
        )
        assert fb_detail["llm_analysis"] is None
        assert float(fb_detail["final_score"]) == float(fb_detail["deterministic_score"])


def test_journey4_interactive_web_dashboard_triage_and_export_sync(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T4-J4: CLI crawl/score -> FastAPI triage lifecycle -> CLI list/status/CSV 100% synced."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "palantir",
                "type": "lever",
                "enabled": True,
                "slug": "palantir",
                "api_base_url": f"{base}/lever",
            },
        ],
    )

    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path).returncode
        == 0
    )
    assert (
        e2e.run_cli(
            ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
            cwd=tmp_path,
        ).returncode
        == 0
    )

    with e2e.create_dashboard_client(db_path) as client:
        root = client.get("/")
        assert (
            root.status_code == 200 and "text/html" in root.headers.get("content-type", "").lower()
        )

        health = client.get("/api/health")
        assert health.status_code == 200 and health.json().get("status") == "ok"

        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 7
        for key in ("by_grade", "by_status", "by_source", "last_run"):
            assert key in stats

        runs = client.get("/api/runs").json()["runs"]
        assert len(runs) >= 1 and int(runs[0].get("jobs_fetched", 0)) >= 7

        filtered = client.get("/api/jobs", params={"grade": "A,B", "work_mode": "remote"}).json()
        assert len(filtered["items"]) >= 2

        all_items = client.get("/api/jobs").json()["items"]
        staff_id = e2e.find_job_by_title(all_items, "Staff AI Security Architect")["id"]
        lever_id = e2e.find_job_by_title(all_items, "Principal Security Architect - AI Systems")[
            "id"
        ]
        helpdesk_id = e2e.find_job_by_title(all_items, "Junior Helpdesk Technician")["id"]

        # Full multi-step triage lifecycle on Staff role: saved -> applied -> interviewing.
        for next_status, note_text in (
            ("saved", "Strong AI safety team"),
            ("applied", "Submitted tailored CV"),
            ("interviewing", "Panel scheduled next Tuesday"),
        ):
            p = client.patch(
                f"/api/jobs/{staff_id}/status",
                json={"status": next_status, "notes": note_text},
            )
            assert p.status_code == 200 and p.json().get("status") == next_status
            check = client.get(f"/api/jobs/{staff_id}").json()
            assert check["status"] == next_status
            assert note_text in (check.get("notes") or "")

        assert (
            client.patch(
                f"/api/jobs/{lever_id}/status",
                json={"status": "saved", "notes": "Reach out via referral"},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/api/jobs/{helpdesk_id}/status",
                json={"status": "dismissed", "notes": "Irrelevant track"},
            ).status_code
            == 200
        )

        stats_after = client.get("/api/stats").json()
        assert stats_after["by_status"].get("interviewing", 0) == 1
        assert stats_after["by_status"].get("saved", 0) == 1
        assert stats_after["by_status"].get("dismissed", 0) == 1

    # Verify CLI `list`, `show`, `status --json`, and filtered CSV exports stay 100% synced.
    cli_default = [
        e2e.normalize_job_item(x)
        for x in e2e.extract_job_list(
            e2e.parse_json_stdout(
                e2e.run_cli(
                    ["list", "--config", str(cfg), "--db", str(db_path), "--json"], cwd=tmp_path
                )
            )
        )
    ]
    assert len(cli_default) == 6
    assert all(i["id"] != helpdesk_id for i in cli_default)

    cli_interviewing = [
        e2e.normalize_job_item(x)
        for x in e2e.extract_job_list(
            e2e.parse_json_stdout(
                e2e.run_cli(
                    [
                        "list",
                        "--config",
                        str(cfg),
                        "--db",
                        str(db_path),
                        "--status",
                        "interviewing",
                        "--json",
                    ],
                    cwd=tmp_path,
                )
            )
        )
    ]
    assert len(cli_interviewing) == 1 and cli_interviewing[0]["id"] == staff_id

    cli_show = e2e.normalize_job_item(
        e2e.parse_json_stdout(
            e2e.run_cli(
                ["show", str(staff_id), "--config", str(cfg), "--db", str(db_path), "--json"],
                cwd=tmp_path,
            )
        )
    )
    assert cli_show["status"] == "interviewing"
    assert "Panel scheduled next Tuesday" in cli_show["notes"]

    st_json = e2e.parse_json_stdout(
        e2e.run_cli(["status", "--config", str(cfg), "--db", str(db_path), "--json"], cwd=tmp_path)
    )
    assert e2e.extract_total_jobs(st_json) == 7

    for status_filter, expected_title in (
        ("saved", "Principal Security Architect - AI Systems"),
        ("interviewing", "Staff AI Security Architect"),
    ):
        out_csv = tmp_path / f"{status_filter}.csv"
        exp = e2e.run_cli(
            [
                "export",
                "--format",
                "csv",
                "--output",
                str(out_csv),
                "--config",
                str(cfg),
                "--profile",
                str(prof_path),
                "--db",
                str(db_path),
                "--status",
                status_filter,
            ],
            cwd=tmp_path,
        )
        assert exp.returncode == 0, exp.stderr
        rows = _csv_rows_lower(out_csv)
        assert len(rows) == 1
        assert expected_title in rows[0].get("title", "")


@pytest.mark.playwright
def test_journey5_adversarial_crawl_environment_resilience_and_playwright_js(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T4-J5: Hostile multi-source crawl enforces compliance/isolation while healthy + JS work."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        crawl={
            "respect_robots": True,
            "max_retries": 1,
            "timeout_seconds": 10.0,
            "max_response_bytes": 5242880,
            "browser_enabled": True,
            "browser_timeout_seconds": 20.0,
        },
        sources=[
            {
                "name": "disallowed_robots",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/disallowed/jobs.html",
            },
            {"name": "b403", "type": "generic", "enabled": True, "url": f"{base}/blocked/403"},
            {"name": "b429", "type": "generic", "enabled": True, "url": f"{base}/blocked/429"},
            {
                "name": "bcf",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/cloudflare",
            },
            {
                "name": "bcaptcha",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/captcha",
            },
            {
                "name": "blogin",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/login-wall",
            },
            {"name": "bad_xxe", "type": "rss", "enabled": True, "url": f"{base}/rss/xxe.xml"},
            {
                "name": "oversized_src",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/oversized",
            },
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "quantumgrid_js",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/js-board.html",
                "render_js": True,
            },
        ],
    )

    crawl = e2e.run_cli(
        ["crawl", "--config", str(cfg), "--db", str(db_path), "--browser"],
        cwd=tmp_path,
        timeout=120,
    )
    assert crawl.returncode == 0, f"stdout={crawl.stdout}\nstderr={crawl.stderr}"
    e2e.assert_no_traceback(crawl)
    assert "root:x:0:0" not in (crawl.stdout + crawl.stderr)

    # Strict robots.txt compliance: disallowed path must never be requested.
    assert not any(r["path"] == "/disallowed/jobs.html" for r in mock_server.requests)

    score = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=tmp_path,
    )
    assert score.returncode == 0, score.stderr

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert lst.returncode == 0, lst.stderr
    assert "root:x:0:0" not in lst.stdout
    raw_items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    items = [e2e.normalize_job_item(x) for x in raw_items]
    # 4 Anthropic + 1 Playwright JS board = 5 clean jobs; zero leaked from hostile sources.
    assert len(items) == 5, f"Expected 5 clean jobs, got {[i['title'] for i in items]}"
    assert all("Disallowed" not in i["title"] for i in items)

    js_role = e2e.find_job_by_title(raw_items, "Staff AI Platform Security Engineer")
    ats_role = e2e.find_job_by_title(raw_items, "Staff AI Security Architect")
    assert float(js_role["final_score"]) >= 65.0
    assert float(ats_role["final_score"]) >= 80.0

    # Verify CLI status and FastAPI /api/runs error tracking.
    st_json = e2e.parse_json_stdout(
        e2e.run_cli(["status", "--config", str(cfg), "--db", str(db_path), "--json"], cwd=tmp_path)
    )
    assert e2e.extract_total_jobs(st_json) == 5

    with e2e.create_dashboard_client(db_path) as client:
        runs = client.get("/api/runs").json()["runs"]
        assert len(runs) >= 1
        latest = runs[0]
        assert latest.get("status") in ("partial", "completed")
        assert len(latest.get("errors") or []) >= 1
        assert client.get("/api/stats").json()["total_jobs"] == 5

    # Export clean HTML & JSON reports containing both ATS and JS-rendered roles.
    out_html = tmp_path / "resilient_report.html"
    out_json = tmp_path / "resilient_report.json"
    for fmt, out_path in (("html", out_html), ("json", out_json)):
        assert (
            e2e.run_cli(
                [
                    "export",
                    "--format",
                    fmt,
                    "--output",
                    str(out_path),
                    "--config",
                    str(cfg),
                    "--profile",
                    str(prof_path),
                    "--db",
                    str(db_path),
                ],
                cwd=tmp_path,
            ).returncode
            == 0
        )
    html_text = out_html.read_text(encoding="utf-8")
    assert not _EXT_CDN_SCRIPT_RE.search(html_text)
    assert "Staff AI Platform Security Engineer" in html_text
    assert "Staff AI Security Architect" in html_text
    assert "root:x:0:0" not in html_text
    assert len(e2e.extract_job_list(json.loads(out_json.read_text(encoding="utf-8")))) == 5


def test_journey6_zero_network_demo_and_profile_pivot_rescoring(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T4-J6: Zero-network `demo` + dashboard inspection -> career pivot & rescoring exports."""
    # --- Part A: Zero-network demo mode + FastAPI inspection of generated demo DB ---
    demo_dir = tmp_path / "demo-out"
    demo_res = e2e.run_cli(["demo", "--out-dir", str(demo_dir)], cwd=tmp_path)
    assert demo_res.returncode == 0, f"stdout={demo_res.stdout}\nstderr={demo_res.stderr}"
    e2e.assert_no_traceback(demo_res)
    assert len(mock_server.requests) == 0, "Demo mode must make zero network requests"

    html_files = list(demo_dir.rglob("*.html"))
    md_files = list(demo_dir.rglob("*.md"))
    json_files = list(demo_dir.rglob("*.json"))
    csv_files = list(demo_dir.rglob("*.csv"))
    db_files = list(demo_dir.rglob("*.db"))
    assert html_files and md_files and json_files and csv_files and db_files

    demo_html = html_files[0].read_text(encoding="utf-8")
    assert not _EXT_CDN_SCRIPT_RE.search(demo_html)
    assert not _EXT_CDN_LINK_RE.search(demo_html)
    demo_json_items = [
        e2e.normalize_job_item(x)
        for x in e2e.extract_job_list(json.loads(json_files[0].read_text(encoding="utf-8")))
    ]
    assert len(demo_json_items) >= 3
    assert len({i["grade"] for i in demo_json_items if i["grade"]}) >= 2
    assert len(_csv_rows_lower(csv_files[0])) >= 3

    with e2e.create_dashboard_client(db_files[0]) as client:
        assert client.get("/api/health").json().get("status") == "ok"
        assert client.get("/api/stats").json()["total_jobs"] >= 3
        assert len(client.get("/api/jobs").json()["items"]) >= 3

    # --- Part B: Career pivot (IC Staff -> Management Director + excluded_companies + aliases) ---
    pivot_ws = tmp_path / "pivot"
    pivot_ws.mkdir()
    db_path = pivot_ws / "jobs.db"
    prof_path = e2e.make_profile_yaml(pivot_ws / "profile.yaml")
    base = mock_server.base_url
    sources = [
        {
            "name": "seniority_gh",
            "type": "greenhouse",
            "enabled": True,
            "slug": "scoring-seniority",
            "api_base_url": f"{base}/greenhouse",
        },
        {
            "name": "acme_sr",
            "type": "smartrecruiters",
            "enabled": True,
            "slug": "acme-sr",
            "api_base_url": f"{base}/smartrecruiters",
        },
    ]
    cfg = e2e.make_crawler_config(
        pivot_ws / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=sources,
    )

    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=pivot_ws).returncode
        == 0
    )
    assert (
        e2e.run_cli(
            ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
            cwd=pivot_ws,
        ).returncode
        == 0
    )

    hash_ic = e2e.parse_json_stdout(
        e2e.run_cli(["profile", "show", "--profile", str(prof_path), "--json"], cwd=pivot_ws)
    )["profile_hash"]
    before_raw = e2e.extract_job_list(
        e2e.parse_json_stdout(
            e2e.run_cli(
                [
                    "list",
                    "--config",
                    str(cfg),
                    "--db",
                    str(db_path),
                    "--include-dismissed",
                    "--json",
                ],
                cwd=pivot_ws,
            )
        )
    )
    staff_before = e2e.find_job_by_title(before_raw, "Staff AI Security Architect")
    dir_ops_before = e2e.find_job_by_title(before_raw, "Director of Security Operations Management")
    assert float(staff_before["final_score"]) > float(dir_ops_before["final_score"])

    # Pivot profile to Management Director, exclude Anthropic, add custom alias, and --rescore.
    e2e.make_profile_yaml(
        prof_path,
        overrides={
            "headline": "Director of Cloud & AI Security",
            "target_titles": [
                "Director of Cloud & AI Security",
                "Director of Security Operations Management",
                "VP of Cloud Security",
            ],
            "seniority": "director",
            "track": "management",
            "years_experience": 16.0,
            "excluded_companies": ["Anthropic"],
        },
    )
    cfg = e2e.make_crawler_config(
        pivot_ws / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=sources,
        scoring={"custom_aliases": {"cybersecurity": "ai security"}},
    )

    hash_dir = e2e.parse_json_stdout(
        e2e.run_cli(["profile", "show", "--profile", str(prof_path), "--json"], cwd=pivot_ws)
    )["profile_hash"]
    assert hash_dir != hash_ic and re.fullmatch(r"[0-9a-f]{64}", str(hash_dir))

    rescore = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--rescore",
        ],
        cwd=pivot_ws,
    )
    assert rescore.returncode == 0, rescore.stderr
    e2e.assert_no_traceback(rescore)

    after_raw = e2e.extract_job_list(
        e2e.parse_json_stdout(
            e2e.run_cli(
                [
                    "list",
                    "--config",
                    str(cfg),
                    "--db",
                    str(db_path),
                    "--include-dismissed",
                    "--json",
                ],
                cwd=pivot_ws,
            )
        )
    )
    after_items = [e2e.normalize_job_item(x) for x in after_raw]
    dir_cloud_after = e2e.find_job_by_title(after_raw, "Director of Cloud & AI Security")
    staff_after = e2e.find_job_by_title(after_raw, "Staff AI Security Architect")
    senior_after = e2e.find_job_by_title(after_raw, "Senior Cloud Security Engineer")

    assert after_items[0]["id"] == dir_cloud_after["id"]
    assert float(dir_cloud_after["final_score"]) > float(senior_after["final_score"])
    assert float(dir_cloud_after["final_score"]) > float(staff_after["final_score"])
    assert staff_after["disqualified"] is True
    assert float(staff_after["final_score"]) <= 25.0
    assert staff_after["grade"] == "D"

    # Export updated Markdown & CSV reports reflecting the career pivot.
    out_md = pivot_ws / "pivoted.md"
    out_csv = pivot_ws / "pivoted.csv"
    for fmt, out_path in (("md", out_md), ("csv", out_csv)):
        exp = e2e.run_cli(
            [
                "export",
                "--format",
                fmt,
                "--output",
                str(out_path),
                "--config",
                str(cfg),
                "--profile",
                str(prof_path),
                "--db",
                str(db_path),
            ],
            cwd=pivot_ws,
        )
        assert exp.returncode == 0, exp.stderr

    md_text = out_md.read_text(encoding="utf-8")
    assert "Director of Cloud & AI Security" in md_text

    csv_rows = _csv_rows_lower(out_csv)
    by_title = {
        r.get("title", ""): float(r.get("final_score") or r.get("score") or "0") for r in csv_rows
    }
    assert by_title["Director of Cloud & AI Security"] > by_title["Staff AI Security Architect"]
    assert by_title["Staff AI Security Architect"] <= 25.0
