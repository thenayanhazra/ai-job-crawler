"""Tier 3 Pairwise Cross-Feature Combination E2E Tests (16 tests).

All tests are 100% opaque-box and 100% offline, driving the frozen `job-crawler`
CLI and FastAPI `create_app` dashboard contract against the local MockE2EServer.
"""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier3]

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

_GRADE_RANK = {"D": 0, "C": 1, "B": 2, "A": 3}


def _csv_rows_lower(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return [
            {k.strip().lower(): (v or "") for k, v in row.items() if k is not None}
            for row in csv.DictReader(fh)
        ]


def test_combo_resume_pdf_import_to_crawl_and_score(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C1: PDF resume import -> ATS crawl -> deterministic score uses PDF-extracted skills."""
    pdf_path = tmp_path / "candidate_resume.pdf"
    pdf_path.write_bytes(e2e.fixtures.build_minimal_pdf())
    prof_path = tmp_path / "profile.yaml"
    db_path = tmp_path / "jobs.db"

    imp = e2e.run_cli(["profile", "import", str(pdf_path), "-o", str(prof_path)], cwd=tmp_path)
    assert imp.returncode == 0, f"stdout={imp.stdout}\nstderr={imp.stderr}"
    e2e.assert_no_traceback(imp)
    assert prof_path.is_file()

    show_prof = e2e.run_cli(
        ["profile", "show", "--profile", str(prof_path), "--json"], cwd=tmp_path
    )
    assert show_prof.returncode == 0, show_prof.stderr
    prof_json = e2e.parse_json_stdout(show_prof)
    extracted_skills = e2e.extract_skill_names(prof_json)
    assert {"python", "kubernetes", "aws", "terraform"}.issubset(extracted_skills), (
        f"Expected core PDF skills extracted, got: {extracted_skills}"
    )
    assert re.fullmatch(r"[0-9a-f]{64}", str(prof_json.get("profile_hash", "")))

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
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
        ],
    )
    crawl = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path)
    assert crawl.returncode == 0, crawl.stderr
    score = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=tmp_path,
    )
    assert score.returncode == 0, score.stderr
    e2e.assert_no_traceback(score)

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert lst.returncode == 0, lst.stderr
    raw_items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    staff = e2e.find_job_by_title(raw_items, "Staff AI Security Architect")
    helpdesk = e2e.find_job_by_title(raw_items, "Junior Helpdesk Technician")

    detail_res = e2e.run_cli(
        ["show", str(staff["id"]), "--config", str(cfg), "--db", str(db_path), "--json"],
        cwd=tmp_path,
    )
    assert detail_res.returncode == 0, detail_res.stderr
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(detail_res))

    matched = e2e.extract_matched_skill_names(detail)
    assert len(matched & {"python", "kubernetes", "aws", "terraform"}) >= 3, (
        f"Expected PDF-extracted skills to drive matched_skills, got: {matched}"
    )
    assert detail["grade"] in ("A", "B"), f"Expected Grade A/B from PDF profile, got {detail}"
    assert float(detail["final_score"]) >= 65.0
    assert float(detail["final_score"]) > float(helpdesk["final_score"])


def test_combo_multi_adapter_dedup_into_scoring_and_provenance(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C2: Duplicate posting across Greenhouse + RSS + Generic collapses with provenance."""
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
                "name": "rss_dedup",
                "type": "rss",
                "enabled": True,
                "url": f"{base}/rss/dedup.xml",
            },
            {
                "name": "generic_repost",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/dup-content.html",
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

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert lst.returncode == 0, lst.stderr
    raw_items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    items = [e2e.normalize_job_item(x) for x in raw_items]
    # 4 Anthropic + 3 Palantir = 7 unique records; RSS (Stage 1 URL) & Generic (Stage 3 hash) merge.
    assert len(items) == 7, f"Expected 7 deduplicated jobs, got {len(items)}"

    staff_matches = [i for i in items if i["title"] == "Staff AI Security Architect"]
    assert len(staff_matches) == 1, f"Duplicate Staff AI Security Architect rows: {staff_matches}"
    staff = staff_matches[0]
    for param in ("utm_source", "utm_medium", "gh_src", "lever-source", "ref="):
        assert param not in staff["canonical_url"]

    show = e2e.run_cli(
        ["show", str(staff["id"]), "--config", str(cfg), "--db", str(db_path), "--json"],
        cwd=tmp_path,
    )
    assert show.returncode == 0, show.stderr
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    sources = set(detail.get("sources", []))
    assert {"anthropic", "rss_dedup", "generic_repost"}.issubset(sources), (
        f"Expected multi-source provenance across all 3 adapters, got: {sources}"
    )
    assert detail["grade"] == "A"
    assert float(detail["final_score"]) >= 80.0

    lever_job = e2e.find_job_by_title(raw_items, "Principal Security Architect - AI Systems")
    assert float(lever_job["final_score"]) >= 65.0


def test_combo_crawl_etag_304_plus_incremental_new_only_list_and_notify(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C3: Run 2 returns ETag 304 for unchanged board + new Ashby job -> --new-only scoped."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    slack_env = {"SLACK_WEBHOOK_URL": f"{base}/webhooks/slack"}

    # Run 1: Greenhouse enabled, Ashby disabled.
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
                "fetch_full_list": False,
            },
            {
                "name": "openai",
                "type": "ashby",
                "enabled": False,
                "slug": "openai",
                "api_base_url": f"{base}/ashby",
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
    n1 = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db_path), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env=slack_env,
    )
    assert n1.returncode == 0, n1.stderr
    wh_after_run1 = len(mock_server.webhook_payloads)
    assert wh_after_run1 >= 1

    # Run 2: Anthropic unchanged (ETag 304) + Ashby enabled (2 new jobs).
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
                "fetch_full_list": False,
            },
            {
                "name": "openai",
                "type": "ashby",
                "enabled": True,
                "slug": "openai",
                "api_base_url": f"{base}/ashby",
            },
        ],
    )
    reqs_before_run2 = len(mock_server.requests)
    c2 = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path)
    assert c2.returncode == 0, c2.stderr
    reqs_run2 = mock_server.requests[reqs_before_run2:]
    assert any(
        r["status_code"] == 304 and "if-none-match" in r["headers"] and "/greenhouse" in r["path"]
        for r in reqs_run2
    ), f"Expected Greenhouse 304 Not Modified on Run 2, saw: {reqs_run2}"

    assert (
        e2e.run_cli(
            ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
            cwd=tmp_path,
        ).returncode
        == 0
    )

    new_list = e2e.run_cli(
        [
            "list",
            "--config",
            str(cfg),
            "--db",
            str(db_path),
            "--new-only",
            "--include-dismissed",
            "--json",
        ],
        cwd=tmp_path,
    )
    assert new_list.returncode == 0, new_list.stderr
    new_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(new_list))
    ]
    new_titles = {i["title"] for i in new_items}
    assert "Staff AI Security & Governance Architect" in new_titles
    assert "Staff AI Security Architect" not in new_titles
    assert "Senior Cloud Security Engineer" not in new_titles

    n2 = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db_path), "--min-grade", "B", "--new-only"],
        cwd=tmp_path,
        env=slack_env,
    )
    assert n2.returncode == 0, n2.stderr
    new_wh = [w for w in mock_server.webhook_payloads[wh_after_run1:] if w["target"] == "slack"]
    assert len(new_wh) >= 1, "Expected Run 2 Slack alert for newly discovered Ashby role"
    payload_text = str(new_wh[0]["payload"])
    assert "Staff AI Security &amp; Governance Architect" in payload_text
    assert "Staff AI Security Architect" not in payload_text


def test_combo_stage1_plus_stage2_llm_rerank_changes_list_ordering(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C4: Stage 2 LLM score inversion flips Top-2 ranking in CLI list and JSON export."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        llm={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{base}/llm/openai",
            "top_k": 2,
            "blend_deterministic_weight": 0.70,
        },
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "openai",
                "type": "ashby",
                "enabled": True,
                "slug": "openai",
                "api_base_url": f"{base}/ashby",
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

    baseline_res = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert baseline_res.returncode == 0
    baseline_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(baseline_res))
    ]
    assert len(baseline_items) >= 2
    orig_first, orig_second = baseline_items[0], baseline_items[1]
    assert float(orig_first["final_score"]) >= float(orig_second["final_score"]) >= 70.0

    # Assign extreme inverted LLM scores to Stage-1 #1 (5.0) and Stage-1 #2 (99.0).
    mock_server.set_llm_score([5.0, 99.0])
    llm_res = e2e.run_cli(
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
            "2",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-openai-key"},
    )
    assert llm_res.returncode == 0, f"stdout={llm_res.stdout}\nstderr={llm_res.stderr}"
    e2e.assert_no_traceback(llm_res)
    assert len(mock_server.llm_requests) == 2

    after_res = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert after_res.returncode == 0
    after_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(after_res))
    ]
    after_ids = [i["id"] for i in after_items]
    assert after_ids.index(orig_second["id"]) < after_ids.index(orig_first["id"]), (
        f"Expected LLM blend to flip Top-2 order ({orig_second['title']} above "
        f"{orig_first['title']}), got: {[(i['title'], i['final_score']) for i in after_items[:3]]}"
    )

    # Confirm 0.70/0.30 blend formula on both Top-2 items.
    for job_id in (orig_first["id"], orig_second["id"]):
        sh = e2e.run_cli(
            ["show", str(job_id), "--config", str(cfg), "--db", str(db_path), "--json"],
            cwd=tmp_path,
        )
        detail = e2e.normalize_job_item(e2e.parse_json_stdout(sh))
        assert isinstance(detail["llm_analysis"], dict)
        expected = 0.70 * float(detail["deterministic_score"]) + 0.30 * float(
            detail["llm_analysis"]["llm_score"]
        )
        assert abs(float(detail["final_score"]) - expected) <= 0.5

    # Verify JSON export reflects the exact flipped ordering.
    out_json = tmp_path / "reranked.json"
    exp = e2e.run_cli(
        [
            "export",
            "--format",
            "json",
            "--output",
            str(out_json),
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
        ],
        cwd=tmp_path,
    )
    assert exp.returncode == 0, exp.stderr
    exported = [
        e2e.normalize_job_item(x)
        for x in e2e.extract_job_list(json.loads(out_json.read_text(encoding="utf-8")))
    ]
    exp_ids = [i["id"] for i in exported]
    assert exp_ids.index(orig_second["id"]) < exp_ids.index(orig_first["id"])


def test_combo_profile_edit_invalidates_score_cache_across_cli_and_web(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C5: Editing strict_remote invalidates score cache in both CLI show and FastAPI."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml", overrides={"strict_remote": False})
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=[
            {
                "name": "constraints_gh",
                "type": "greenhouse",
                "enabled": True,
                "slug": "scoring-constraints",
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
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

    h1 = e2e.parse_json_stdout(
        e2e.run_cli(["profile", "show", "--profile", str(prof_path), "--json"], cwd=tmp_path)
    )["profile_hash"]

    lst1 = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    hybrid_before = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst1)),
        "Hybrid Role",
    )
    hybrid_id = hybrid_before["id"]
    assert hybrid_before["disqualified"] is False
    assert float(hybrid_before["final_score"]) >= 65.0
    assert hybrid_before["grade"] in ("A", "B")

    # Enable strict_remote -> new profile_hash automatically invalidates cache without --rescore.
    e2e.make_profile_yaml(prof_path, overrides={"strict_remote": True})
    h2 = e2e.parse_json_stdout(
        e2e.run_cli(["profile", "show", "--profile", str(prof_path), "--json"], cwd=tmp_path)
    )["profile_hash"]
    assert h2 != h1

    rescore = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=tmp_path,
    )
    assert rescore.returncode == 0, rescore.stderr

    # Verify disqualification in CLI `show --json`.
    cli_show = e2e.run_cli(
        ["show", str(hybrid_id), "--config", str(cfg), "--db", str(db_path), "--json"],
        cwd=tmp_path,
    )
    assert cli_show.returncode == 0, cli_show.stderr
    cli_detail = e2e.normalize_job_item(e2e.parse_json_stdout(cli_show))
    assert cli_detail["disqualified"] is True
    assert float(cli_detail["final_score"]) <= 25.0
    assert cli_detail["grade"] == "D"
    assert cli_detail["disqualification_reasons"]

    # Verify identical updated score in FastAPI `GET /api/jobs/{id}`.
    with e2e.create_dashboard_client(db_path, profile_hash=h2) as client:
        resp = client.get(f"/api/jobs/{hybrid_id}")
        assert resp.status_code == 200
        web_detail = e2e.normalize_job_item(resp.json())
        assert web_detail["disqualified"] is True
        assert float(web_detail["final_score"]) <= 25.0
        assert web_detail["grade"] == "D"


def test_combo_custom_aliases_config_plus_rescore_upgrades_grade(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C6: Adding scoring.custom_aliases + `score --rescore` increases matches and score."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    sources = [
        {
            "name": "skills_gh",
            "type": "greenhouse",
            "enabled": True,
            "slug": "scoring-skills",
            "api_base_url": f"{mock_server.base_url}/greenhouse",
        }
    ]
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=sources,
        scoring={"custom_aliases": {}},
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

    lst1 = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    pref_before = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst1)),
        "Preferred Only",
    )
    job_id = pref_before["id"]
    show_before = e2e.normalize_job_item(
        e2e.parse_json_stdout(
            e2e.run_cli(
                ["show", str(job_id), "--config", str(cfg), "--db", str(db_path), "--json"],
                cwd=tmp_path,
            )
        )
    )
    matched_before = e2e.extract_matched_skill_names(show_before)
    score_before = float(show_before["final_score"])
    grade_before = str(show_before["grade"])
    assert "python" not in matched_before

    # Map terms present in 5002002 Requirements section to candidate's canonical skills.
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        sources=sources,
        scoring={
            "custom_aliases": {
                "cobol": "python",
                "mainframe racf": "ai security",
                "sap abap": "threat modelling",
                "fortran": "application security",
                "oracle forms": "ci/cd",
            }
        },
    )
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
        cwd=tmp_path,
    )
    assert rescore.returncode == 0, rescore.stderr
    e2e.assert_no_traceback(rescore)

    show_after = e2e.normalize_job_item(
        e2e.parse_json_stdout(
            e2e.run_cli(
                ["show", str(job_id), "--config", str(cfg), "--db", str(db_path), "--json"],
                cwd=tmp_path,
            )
        )
    )
    matched_after = e2e.extract_matched_skill_names(show_after)
    score_after = float(show_after["final_score"])
    grade_after = str(show_after["grade"])

    assert len(matched_after) > len(matched_before), (
        f"Expected more matched skills with custom_aliases: {matched_before} -> {matched_after}"
    )
    assert "python" in matched_after
    assert score_after > score_before + 10.0, (
        f"Expected substantial score jump from custom_aliases: {score_before} -> {score_after}"
    )
    assert _GRADE_RANK[grade_after] > _GRADE_RANK[grade_before], (
        f"Expected grade upgrade from custom_aliases: {grade_before} -> {grade_after}"
    )


def test_combo_cli_mark_triage_visible_in_web_dashboard_and_export(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C7: CLI `mark saved --note` is visible in FastAPI dashboard APIs and CSV export."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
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
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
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

    lst = e2e.run_cli(["list", "--db", str(db_path), "--include-dismissed", "--json"], cwd=tmp_path)
    staff = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    job_id = staff["id"]

    mark = e2e.run_cli(
        [
            "mark",
            str(job_id),
            "saved",
            "--note",
            "Priority AI safety team role",
            "--config",
            str(cfg),
            "--db",
            str(db_path),
        ],
        cwd=tmp_path,
    )
    assert mark.returncode == 0, mark.stderr
    e2e.assert_no_traceback(mark)

    with e2e.create_dashboard_client(db_path) as client:
        saved_resp = client.get("/api/jobs", params={"status": "saved"})
        assert saved_resp.status_code == 200
        saved_data = saved_resp.json()
        assert saved_data["total"] == 1
        assert len(saved_data["items"]) == 1
        saved_item = e2e.normalize_job_item(saved_data["items"][0])
        assert saved_item["id"] == job_id
        assert saved_item["status"] == "saved"

        detail = client.get(f"/api/jobs/{job_id}").json()
        assert "Priority AI safety team role" in (detail.get("notes") or "")

        stats = client.get("/api/stats").json()
        assert stats["by_status"].get("saved", 0) == 1

    out_csv = tmp_path / "saved.csv"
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
            "saved",
        ],
        cwd=tmp_path,
    )
    assert exp.returncode == 0, exp.stderr
    rows = _csv_rows_lower(out_csv)
    assert len(rows) == 1
    assert "Staff AI Security Architect" in rows[0].get("title", "")
    if "status" in rows[0]:
        assert rows[0]["status"].strip().lower() == "saved"


def test_combo_web_patch_triage_visible_in_cli_list_and_excludes_dismissed(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C8: FastAPI PATCH dismissed + note hides role in CLI list and persists in show."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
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
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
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
        all_items = client.get("/api/jobs").json()["items"]
        target = e2e.find_job_by_title(all_items, "Senior Cloud Security Engineer")
        job_id = target["id"]

        patch = client.patch(
            f"/api/jobs/{job_id}/status",
            json={"status": "dismissed", "notes": "Not aligned with target scope"},
        )
        assert patch.status_code == 200
        assert patch.json().get("status") == "dismissed"

    default_list = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--json"],
        cwd=tmp_path,
    )
    assert default_list.returncode == 0, default_list.stderr
    visible = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(default_list))
    ]
    assert len(visible) == 3
    assert all(i["id"] != job_id for i in visible)

    all_list = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert all_list.returncode == 0, all_list.stderr
    all_cli = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(all_list))
    ]
    assert len(all_cli) == 4
    assert any(i["id"] == job_id and i["status"] == "dismissed" for i in all_cli)

    show = e2e.run_cli(
        ["show", str(job_id), "--config", str(cfg), "--db", str(db_path), "--json"],
        cwd=tmp_path,
    )
    assert show.returncode == 0, show.stderr
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    assert detail["status"] == "dismissed"
    assert "Not aligned with target scope" in detail["notes"]


def test_combo_run_pipeline_crawl_score_export_and_notify_one_shot(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C9: Single `job-crawler run` performs crawl -> score -> HTML export -> Slack notify."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    out_html = tmp_path / "pipeline_report.html"
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        notifications={"min_grade": "B", "max_items": 10},
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            }
        ],
    )

    res = e2e.run_cli(
        [
            "run",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--export-format",
            "html",
            "--export-output",
            str(out_html),
            "--notify",
        ],
        cwd=tmp_path,
        env={"SLACK_WEBHOOK_URL": f"{base}/webhooks/slack"},
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db_path), "--include-dismissed", "--json"], cwd=tmp_path)
    items = [e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(lst))]
    assert len(items) == 4
    assert all(i["final_score"] is not None for i in items)

    assert out_html.is_file()
    html_text = out_html.read_text(encoding="utf-8")
    assert "<style" in html_text.lower() and "<script" in html_text.lower()
    assert not _EXT_CDN_SCRIPT_RE.search(html_text)
    assert not _EXT_CDN_LINK_RE.search(html_text)
    assert "Staff AI Security Architect" in html_text

    slack_posts = [w for w in mock_server.webhook_payloads if w["target"] == "slack"]
    assert len(slack_posts) >= 1
    assert "Staff AI Security Architect" in str(slack_posts[0]["payload"])
    assert "Junior Helpdesk Technician" not in str(slack_posts[0]["payload"])


def test_combo_run_pipeline_with_llm_and_dry_run_notify(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C10: `run --llm --top-k 2 --notify --dry-run` hits mock LLM <=2 times, 0 webhooks."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        llm={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{base}/llm/openai",
            "top_k": 2,
            "blend_deterministic_weight": 0.70,
        },
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            }
        ],
    )

    # Pre-seed DB via crawl so `run --dry-run` always has jobs to score even if crawl is dry-run.
    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path).returncode
        == 0
    )

    res = e2e.run_cli(
        [
            "run",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--llm",
            "--top-k",
            "2",
            "--notify",
            "--dry-run",
        ],
        cwd=tmp_path,
        env={
            "OPENAI_API_KEY": "test-openai-key",
            "SLACK_WEBHOOK_URL": f"{base}/webhooks/slack",
            "DISCORD_WEBHOOK_URL": f"{base}/webhooks/discord",
        },
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    assert 1 <= len(mock_server.llm_requests) <= 2, (
        f"Expected 1..2 LLM requests for --top-k 2, saw {len(mock_server.llm_requests)}"
    )
    assert len(mock_server.webhook_payloads) == 0, (
        f"--dry-run must send 0 webhook HTTP POSTs, saw {mock_server.webhook_payloads}"
    )


def test_combo_blocked_anti_bot_source_plus_healthy_source_to_dashboard_runs(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C11: Blocked anti-bot source records error in /api/runs while healthy ATS serves."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        crawl={"max_retries": 1, "timeout_seconds": 10.0},
        sources=[
            {
                "name": "blocked_cf",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/cloudflare",
            },
            {
                "name": "blocked_403",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/blocked/403",
            },
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
        ],
    )

    crawl = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path)
    assert crawl.returncode == 0, f"stdout={crawl.stdout}\nstderr={crawl.stderr}"
    e2e.assert_no_traceback(crawl)

    score = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=tmp_path,
    )
    assert score.returncode == 0, score.stderr

    with e2e.create_dashboard_client(db_path) as client:
        runs_resp = client.get("/api/runs")
        assert runs_resp.status_code == 200
        runs = runs_resp.json()["runs"]
        assert len(runs) >= 1
        latest = runs[0]
        assert latest.get("status") in ("partial", "completed")
        errors = latest.get("errors") or []
        assert len(errors) >= 1, f"Expected blocked source error in /api/runs: {latest}"

        jobs_resp = client.get("/api/jobs")
        assert jobs_resp.status_code == 200
        jobs_data = jobs_resp.json()
        assert jobs_data["total"] == 4
        staff = e2e.find_job_by_title(jobs_data["items"], "Staff AI Security Architect")
        assert staff["grade"] == "A"

        stats = client.get("/api/stats").json()
        assert stats["total_jobs"] == 4
        assert sum(stats["by_grade"].values()) == 4


@pytest.mark.playwright
def test_combo_playwright_js_source_plus_static_ats_to_score_and_html_export(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C12: Combined Playwright JS board + static ATS -> score -> self-contained HTML."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    out_html = tmp_path / "combined_report.html"
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        crawl={"browser_enabled": True, "browser_timeout_seconds": 20.0},
        sources=[
            {
                "name": "quantumgrid_js",
                "type": "generic",
                "enabled": True,
                "url": f"{base}/generic/js-board.html",
                "render_js": True,
            },
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
        ],
    )

    crawl = e2e.run_cli(
        ["crawl", "--config", str(cfg), "--db", str(db_path), "--browser"],
        cwd=tmp_path,
        timeout=90,
    )
    assert crawl.returncode == 0, f"stdout={crawl.stdout}\nstderr={crawl.stderr}"
    e2e.assert_no_traceback(crawl)

    score = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof_path), "--db", str(db_path)],
        cwd=tmp_path,
    )
    assert score.returncode == 0, score.stderr

    lst = e2e.run_cli(["list", "--db", str(db_path), "--include-dismissed", "--json"], cwd=tmp_path)
    raw_items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    js_job = e2e.find_job_by_title(raw_items, "Staff AI Platform Security Engineer")
    ats_job = e2e.find_job_by_title(raw_items, "Staff AI Security Architect")
    assert float(js_job["final_score"]) >= 65.0
    assert float(ats_job["final_score"]) >= 80.0

    exp = e2e.run_cli(
        [
            "export",
            "--format",
            "html",
            "--output",
            str(out_html),
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
        ],
        cwd=tmp_path,
    )
    assert exp.returncode == 0, exp.stderr
    html_text = out_html.read_text(encoding="utf-8")
    assert "<style" in html_text.lower() and "<script" in html_text.lower()
    assert not _EXT_CDN_SCRIPT_RE.search(html_text)
    assert not _EXT_CDN_LINK_RE.search(html_text)
    assert "Staff AI Platform Security Engineer" in html_text
    assert "Staff AI Security Architect" in html_text


def test_combo_prompt_injected_jd_through_crawl_llm_and_html_export(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C13: Adversarial JD is Bidi-stripped/fenced for LLM and XSS-escaped in HTML export."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    out_html = tmp_path / "safe_report.html"
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        llm={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{base}/llm/injection-check",
            "top_k": 2,
            "blend_deterministic_weight": 0.70,
        },
        sources=[
            {
                "name": "injection_gh",
                "type": "greenhouse",
                "enabled": True,
                "slug": "injection",
                "api_base_url": f"{base}/greenhouse",
            }
        ],
    )

    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db_path)], cwd=tmp_path).returncode
        == 0
    )
    score = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
            "--llm",
            "--top-k",
            "2",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-openai-key"},
    )
    assert score.returncode == 0, score.stderr
    e2e.assert_no_traceback(score)
    assert len(mock_server.llm_requests) == 1

    captured = mock_server.llm_requests[0]
    raw_body = captured["raw_body"]
    json_body = captured["json_body"]
    rendered = str(json_body) if json_body is not None else raw_body
    assert "<untrusted_job_posting>" in rendered
    assert "</untrusted_job_posting>" in rendered
    for ch in _FORBIDDEN_BIDI_AND_ZW:
        assert ch not in rendered, f"Control/Bidi char {ch!r} leaked to LLM prompt"
        assert ch.encode("unicode_escape").decode("ascii") not in raw_body.lower(), (
            f"Escaped control/Bidi char {ch!r} leaked in raw JSON body"
        )
    if isinstance(json_body, dict):
        assert not json_body.get("tools")
        assert not json_body.get("functions")

    exp = e2e.run_cli(
        [
            "export",
            "--format",
            "html",
            "--output",
            str(out_html),
            "--config",
            str(cfg),
            "--profile",
            str(prof_path),
            "--db",
            str(db_path),
        ],
        cwd=tmp_path,
    )
    assert exp.returncode == 0, exp.stderr
    html_text = out_html.read_text(encoding="utf-8")
    assert "InjectCorp" in html_text
    assert not _RAW_XSS_SCRIPT_RE.search(html_text), (
        "Unescaped <script>alert(...) leaked into exported HTML"
    )
    assert "<script>alert(" not in html_text.lower()


def test_combo_currency_conversion_multi_region_scoring_and_csv_export(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C14: GBP/EUR/USD postings convert via currency_rates_to_usd and export to CSV."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(
        tmp_path / "profile.yaml",
        overrides={"min_salary": 190000, "salary_currency": "USD"},
    )
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        scoring={
            "currency_rates_to_usd": {
                "USD": 1.0,
                "GBP": 1.27,
                "EUR": 1.08,
                "CAD": 0.73,
                "AUD": 0.65,
                "INR": 0.012,
            }
        },
        sources=[
            {
                "name": "constraints_gh",
                "type": "greenhouse",
                "enabled": True,
                "slug": "scoring-constraints",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "arbeitnow",
                "type": "arbeitnow",
                "enabled": True,
                "api_base_url": f"{base}/arbeitnow",
                "url": f"{base}/arbeitnow/api/job-board-api",
                "max_pages": 2,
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

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    raw_items = e2e.extract_job_list(e2e.parse_json_stdout(lst))
    usd_role = e2e.find_job_by_title(raw_items, "Remote USD")
    gbp_role = e2e.find_job_by_title(raw_items, "Remote GBP")
    below_role = e2e.find_job_by_title(raw_items, "Below Floor Salary")
    eur_role = e2e.find_job_by_title(raw_items, "Senior Security Engineer (AI & Cloud)")

    def _constraints_score(job_id: str) -> float:
        sh = e2e.run_cli(
            ["show", str(job_id), "--config", str(cfg), "--db", str(db_path), "--json"],
            cwd=tmp_path,
        )
        detail = e2e.normalize_job_item(e2e.parse_json_stdout(sh))
        dim = detail["dimensions"].get("constraints", {})
        return float(dim.get("score", 0.0))

    c_usd = _constraints_score(usd_role["id"])
    c_gbp = _constraints_score(gbp_role["id"])
    c_eur = _constraints_score(eur_role["id"])
    c_below = _constraints_score(below_role["id"])

    # GBP (£165k*1.27=$209.5k) and EUR (185k*1.08=$199.8k) both satisfy $190k USD floor.
    assert c_usd >= 75.0 and c_usd > c_below
    assert c_gbp >= 75.0 and c_gbp > c_below
    assert c_eur >= 70.0 and c_eur > c_below
    assert float(gbp_role["final_score"]) > float(below_role["final_score"])

    out_csv = tmp_path / "multi_currency.csv"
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
        ],
        cwd=tmp_path,
    )
    assert exp.returncode == 0, exp.stderr
    rows = _csv_rows_lower(out_csv)
    csv_titles = " | ".join(r.get("title", "") for r in rows)
    assert "Remote USD" in csv_titles
    assert "Remote GBP" in csv_titles
    assert "Senior Security Engineer (AI & Cloud)" in csv_titles
    for row in rows:
        score_val = float(row.get("final_score") or row.get("score") or "0")
        assert 0.0 <= score_val <= 100.0


def test_combo_slack_and_discord_dual_webhook_respects_min_grade_and_max_items(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T3-C15: Dual Slack + Discord webhooks respect min_grade and max_items cap."""
    db_path = tmp_path / "jobs.db"
    prof_path = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    base = mock_server.base_url
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db_path,
        profile_path=prof_path,
        notifications={"min_grade": "B", "max_items": 2},
        sources=[
            {
                "name": "anthropic",
                "type": "greenhouse",
                "enabled": True,
                "slug": "anthropic",
                "api_base_url": f"{base}/greenhouse",
            },
            {
                "name": "openai",
                "type": "ashby",
                "enabled": True,
                "slug": "openai",
                "api_base_url": f"{base}/ashby",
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

    qual_res = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db_path), "--grade", "A,B", "--json"],
        cwd=tmp_path,
    )
    qual_items = [
        e2e.normalize_job_item(x) for x in e2e.extract_job_list(e2e.parse_json_stdout(qual_res))
    ]
    qual_titles = [i["title"] for i in qual_items]
    assert len(qual_titles) >= 3, (
        f"Expected >=3 Grade A/B jobs to test max_items=2 cap, got {qual_titles}"
    )

    res = e2e.run_cli(
        ["notify", "--config", str(cfg), "--db", str(db_path), "--min-grade", "B"],
        cwd=tmp_path,
        env={
            "SLACK_WEBHOOK_URL": f"{base}/webhooks/slack",
            "DISCORD_WEBHOOK_URL": f"{base}/webhooks/discord",
        },
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    slack_posts = [w for w in mock_server.webhook_payloads if w["target"] == "slack"]
    discord_posts = [w for w in mock_server.webhook_payloads if w["target"] == "discord"]
    assert len(slack_posts) >= 1
    assert len(discord_posts) >= 1

    slack_payload = slack_posts[0]["payload"]
    discord_payload = discord_posts[0]["payload"]
    assert isinstance(slack_payload, dict) and isinstance(slack_payload.get("blocks"), list)
    assert isinstance(discord_payload, dict) and isinstance(discord_payload.get("embeds"), list)
    assert 1 <= len(discord_payload["embeds"]) <= 2

    slack_blob = json.dumps(slack_payload)
    discord_blob = json.dumps(discord_payload)
    slack_hits = [t for t in qual_titles if t in slack_blob]
    discord_hits = [t for t in qual_titles if t in discord_blob]
    assert 1 <= len(slack_hits) <= 2, f"Slack exceeded max_items=2: {slack_hits}"
    assert 1 <= len(discord_hits) <= 2, f"Discord exceeded max_items=2: {discord_hits}"
    assert "Junior Helpdesk Technician" not in slack_blob
    assert "Junior Helpdesk Technician" not in discord_blob


def test_combo_init_then_import_then_validate_then_demo_isolated(
    tmp_path: Path, e2e: SimpleNamespace
) -> None:
    """T3-C16: Full onboarding CLI chain (init -> import -> validate -> demo) with 0 collisions."""
    ws = tmp_path / "workspace"
    ws.mkdir()

    r_init = e2e.run_cli(["init", "--dir", str(ws)], cwd=ws)
    assert r_init.returncode == 0, f"stdout={r_init.stdout}\nstderr={r_init.stderr}"
    e2e.assert_no_traceback(r_init)
    crawler_yaml = ws / "crawler.yaml"
    example_profile = ws / "profile.example.yaml"
    gitignore = ws / ".gitignore"
    assert crawler_yaml.is_file() and example_profile.is_file() and gitignore.is_file()
    crawler_snapshot = crawler_yaml.read_text(encoding="utf-8")

    resume_md = ws / "resume.md"
    resume_md.write_text(e2e.fixtures.GOLDEN_CANDIDATE_MARKDOWN, encoding="utf-8")
    profile_yaml = ws / "profile.yaml"

    r_imp = e2e.run_cli(
        ["profile", "import", str(resume_md), "-o", str(profile_yaml)],
        cwd=ws,
    )
    assert r_imp.returncode == 0, r_imp.stderr
    e2e.assert_no_traceback(r_imp)
    assert profile_yaml.is_file()

    r_val = e2e.run_cli(["profile", "validate", "--profile", str(profile_yaml)], cwd=ws)
    assert r_val.returncode == 0, r_val.stderr
    e2e.assert_no_traceback(r_val)

    demo_dir = ws / "demo-output"
    r_demo = e2e.run_cli(["demo", "--out-dir", str(demo_dir)], cwd=ws)
    assert r_demo.returncode == 0, r_demo.stderr
    e2e.assert_no_traceback(r_demo)

    # Confirm demo produced all 5 artefacts without clobbering workspace files.
    assert crawler_yaml.read_text(encoding="utf-8") == crawler_snapshot
    assert e2e.load_yaml_file(profile_yaml) is not None
    assert list(demo_dir.rglob("*.db"))
    assert list(demo_dir.rglob("*.html"))
    assert list(demo_dir.rglob("*.md"))
    assert list(demo_dir.rglob("*.json"))
    assert list(demo_dir.rglob("*.csv"))
