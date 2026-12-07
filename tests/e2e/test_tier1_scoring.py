"""Tier 1 Happy-Path E2E Tests — Area 4: Stage 1 Deterministic Fitment Scoring (6 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def _crawl_and_score_board(
    tmp_path: Path,
    mock_server: Any,
    e2e: SimpleNamespace,
    slug: str,
    *,
    profile_overrides: dict[str, Any] | None = None,
    scoring_overrides: dict[str, Any] | None = None,
) -> tuple[Path, Path, Path, list[dict[str, Any]]]:
    db = tmp_path / "jobs.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml", overrides=profile_overrides)
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        profile_path=prof,
        scoring=scoring_overrides,
        sources=[
            {
                "name": slug,
                "type": "greenhouse",
                "enabled": True,
                "slug": slug,
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
        ],
    )
    c = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert c.returncode == 0, f"crawl failed: {c.stdout}\n{c.stderr}"
    s = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db)],
        cwd=tmp_path,
    )
    assert s.returncode == 0, f"score failed: {s.stdout}\n{s.stderr}"
    e2e.assert_no_traceback(s)

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert lst.returncode == 0, lst.stderr
    return cfg, prof, db, e2e.extract_job_list(e2e.parse_json_stdout(lst))


def test_deterministic_ranking_monotonicity_grades_a_b_c_d(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-SC1: Calibrated roles rank monotonically strong > good > partial > poor (A/B/C/D)."""
    _, _, _, raw_items = _crawl_and_score_board(tmp_path, mock_server, e2e, "anthropic")
    strong = e2e.find_job_by_title(raw_items, "Staff AI Security Architect")
    good = e2e.find_job_by_title(raw_items, "Senior Cloud Security Engineer")
    partial = e2e.find_job_by_title(raw_items, "Platform Infrastructure Engineer")
    poor = e2e.find_job_by_title(raw_items, "Junior Helpdesk Technician")

    s_strong = float(strong["final_score"])
    s_good = float(good["final_score"])
    s_partial = float(partial["final_score"])
    s_poor = float(poor["final_score"])

    assert s_strong > s_good > s_partial > s_poor, (
        f"Expected monotonic ranking, got {s_strong}, {s_good}, {s_partial}, {s_poor}"
    )
    assert strong["grade"] == "A" and s_strong >= 80.0
    assert good["grade"] in ("A", "B") and s_good >= 65.0
    assert poor["grade"] == "D" and s_poor <= 25.0
    assert strong["llm_analysis"] is None


def test_skills_required_preferred_split_certs_and_must_have(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-SC2: Required-section + cert match outscores preferred-only and missing must_have."""
    _, _, db, raw_items = _crawl_and_score_board(tmp_path, mock_server, e2e, "scoring-skills")
    req_job = e2e.find_job_by_title(raw_items, "Required Match")
    pref_job = e2e.find_job_by_title(raw_items, "Preferred Only")
    miss_mh = e2e.find_job_by_title(raw_items, "Missing Must-Have")

    assert float(req_job["final_score"]) > float(pref_job["final_score"])
    assert float(req_job["final_score"]) > float(miss_mh["final_score"])

    show = e2e.run_cli(["show", str(req_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    assert show.returncode == 0
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    matched = e2e.extract_matched_skill_names(detail)
    assert "python" in matched, f"Expected must-have skill 'python' in {matched}"


def test_title_seniority_track_and_years_alignment(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-SC3: Staff IC (10 yrs) outscores Junior IC and Director Management on identical skills."""
    _, _, _, raw_items = _crawl_and_score_board(tmp_path, mock_server, e2e, "scoring-seniority")
    staff = e2e.find_job_by_title(raw_items, "Staff AI Security Architect")
    junior = e2e.find_job_by_title(raw_items, "Junior Security Analyst")
    director = e2e.find_job_by_title(raw_items, "Director of Security Operations")

    assert float(staff["final_score"]) > float(junior["final_score"])
    assert float(staff["final_score"]) > float(director["final_score"])


def test_domain_employer_archetype_and_similarity_dimensions(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-SC4: Preferred AI lab archetype beats avoided MSSP; all 5 dimensions in [0, 100]."""
    _, _, db, raw_items = _crawl_and_score_board(tmp_path, mock_server, e2e, "scoring-domain")
    ai_lab = next(
        e2e.normalize_job_item(x)
        for x in raw_items
        if "anthropic" in str(e2e.normalize_job_item(x)["company"]).lower()
    )
    mssp = next(
        e2e.normalize_job_item(x)
        for x in raw_items
        if "mssp" in str(e2e.normalize_job_item(x)["company"]).lower()
    )
    assert float(ai_lab["final_score"]) > float(mssp["final_score"])

    show = e2e.run_cli(["show", str(ai_lab["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    assert show.returncode == 0
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    dims = detail["dimensions"]
    for dim_name in ("skills", "title", "domain", "similarity", "constraints"):
        assert dim_name in dims, f"Missing dimension {dim_name!r} in {list(dims.keys())}"
        dim_score = float(dims[dim_name]["score"])
        assert 0.0 <= dim_score <= 100.0


def test_practical_constraints_remote_location_and_currency_normalisation(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-SC5: Remote USD and GBP-converted roles score high on constraints with evidence."""
    _, _, db, raw_items = _crawl_and_score_board(tmp_path, mock_server, e2e, "scoring-constraints")
    usd_job = e2e.find_job_by_title(raw_items, "Remote USD")
    gbp_job = e2e.find_job_by_title(raw_items, "Remote GBP")
    low_job = e2e.find_job_by_title(raw_items, "Below Floor Salary")

    # £165k * 1.27 = $209,550 USD >= $190,000 floor -> strictly beats $95k-$110k below floor.
    assert float(usd_job["final_score"]) > float(low_job["final_score"])
    assert float(gbp_job["final_score"]) > float(low_job["final_score"])

    show1 = e2e.run_cli(["show", str(gbp_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail1 = e2e.normalize_job_item(e2e.parse_json_stdout(show1))
    assert detail1["summary"] and len(detail1["summary"]) > 5
    constraints_dim = detail1["dimensions"].get("constraints", {})
    assert float(constraints_dim.get("score", 0.0)) >= 70.0
    assert constraints_dim.get("evidence"), "Expected deterministic evidence entries"


def test_score_rescore_flag_recomputes_on_config_weight_change(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-SC6: `score --rescore` recomputes cached scores when scoring.weights changes."""
    cfg, prof, db, raw1 = _crawl_and_score_board(tmp_path, mock_server, e2e, "scoring-skills")
    pref1 = e2e.find_job_by_title(raw1, "Preferred Only")
    score1 = float(pref1["final_score"])

    # Shift weight dramatically away from skills (0.05) toward title/constraints (0.50/0.35).
    e2e.make_crawler_config(
        cfg,
        db_path=db,
        profile_path=prof,
        scoring={
            "weights": {
                "skills": 0.05,
                "title": 0.45,
                "domain": 0.05,
                "similarity": 0.05,
                "constraints": 0.40,
            }
        },
        sources=[
            {
                "name": "scoring-skills",
                "type": "greenhouse",
                "enabled": True,
                "slug": "scoring-skills",
                "api_base_url": f"{mock_server.base_url}/greenhouse",
            }
        ],
    )
    rescore = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db), "--rescore"],
        cwd=tmp_path,
    )
    assert rescore.returncode == 0, rescore.stderr
    e2e.assert_no_traceback(rescore)

    lst2 = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    pref2 = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst2)), "Preferred Only"
    )
    assert abs(float(pref2["final_score"]) - score1) > 1.0, (
        f"Expected --rescore to change score after weight update: before={score1}, after={pref2}"
    )
