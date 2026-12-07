"""Tier 2 Boundary, Negative & Security E2E Tests — Area 4: Deterministic Scoring (6 tests)."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]


def _crawl_and_score(
    tmp_path: Path,
    mock_server: Any,
    e2e: SimpleNamespace,
    slug: str,
    *,
    profile_overrides: dict[str, Any] | None = None,
) -> tuple[Path, Path, Path, list[dict[str, Any]]]:
    db = tmp_path / "jobs.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml", overrides=profile_overrides)
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        profile_path=prof,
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
    assert (
        e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path).returncode == 0
    )
    s = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db)],
        cwd=tmp_path,
    )
    assert s.returncode == 0, s.stderr
    e2e.assert_no_traceback(s)

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    assert lst.returncode == 0, lst.stderr
    return cfg, prof, db, e2e.extract_job_list(e2e.parse_json_stdout(lst))


def test_hard_dealbreaker_and_excluded_company_disqualification_cap_25(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-SC1 [MISSION CORNER CASE]: Dealbreakers/excluded company/title cap score <=25 Grade D."""
    _, _, db, raw_items = _crawl_and_score(tmp_path, mock_server, e2e, "scoring-constraints")

    for title_part in ("Hard Dealbreaker", "Excluded Company", "Junior Helpdesk Technician"):
        job = e2e.find_job_by_title(raw_items, title_part)
        show = e2e.run_cli(["show", str(job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
        detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
        assert detail["disqualified"] is True, f"Expected disqualified=True for {title_part}"
        assert float(detail["final_score"]) <= 25.0
        assert detail["grade"] == "D"
        assert detail["disqualification_reasons"], (
            f"Expected non-empty disqualification_reasons for {title_part}"
        )


def test_strict_remote_violation_disqualifies_and_caps_25(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-SC2 [MISSION CORNER CASE]: `strict_remote: true` disqualifies onsite & hybrid <=25."""
    _, _, db, raw_items = _crawl_and_score(
        tmp_path,
        mock_server,
        e2e,
        "scoring-constraints",
        profile_overrides={"strict_remote": True},
    )

    remote_job = e2e.find_job_by_title(raw_items, "Remote USD")
    assert remote_job["disqualified"] is False
    assert float(remote_job["final_score"]) >= 75.0

    for title_part in ("Onsite Only", "Hybrid Role"):
        job = e2e.find_job_by_title(raw_items, title_part)
        show = e2e.run_cli(["show", str(job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
        detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
        assert detail["disqualified"] is True, f"strict_remote must disqualify {title_part}"
        assert float(detail["final_score"]) <= 25.0
        assert detail["grade"] == "D"


def test_soft_exclusions_minus_15_each_capped_at_minus_30(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-SC3 [MISSION CORNER CASE]: Soft exclusions deduct ~15 each and cap penalty at -30."""
    _, _, _, raw_items = _crawl_and_score(tmp_path, mock_server, e2e, "scoring-constraints")
    baseline = e2e.find_job_by_title(raw_items, "Remote USD")
    one_soft = e2e.find_job_by_title(raw_items, "One Soft Exclusion")
    three_soft = e2e.find_job_by_title(raw_items, "Three Soft Exclusions")

    base_s = float(baseline["final_score"])
    one_s = float(one_soft["final_score"])
    three_s = float(three_soft["final_score"])

    drop_one = base_s - one_s
    drop_three = base_s - three_s
    assert 10.0 <= drop_one <= 20.0, f"Expected ~15pt drop for 1 soft exclusion, got {drop_one}"
    assert 24.0 <= drop_three <= 36.0, (
        f"Expected capped ~30pt drop for 3 soft exclusions (not -45), got {drop_three}"
    )
    assert one_s > three_s


def test_unlisted_salary_neutrality_vs_below_floor(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-SC4 [MISSION CORNER CASE]: Unlisted salary is neutral and beats below-floor salary."""
    _, _, db, raw_items = _crawl_and_score(tmp_path, mock_server, e2e, "scoring-constraints")
    unlisted = e2e.find_job_by_title(raw_items, "Unlisted Salary")
    below = e2e.find_job_by_title(raw_items, "Below Floor Salary")

    assert float(unlisted["final_score"]) > float(below["final_score"])
    show = e2e.run_cli(["show", str(unlisted["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    constraints = detail["dimensions"].get("constraints", {})
    assert float(constraints.get("score", 0.0)) >= 60.0
    evidence_str = " ".join(str(x) for x in constraints.get("evidence", [])).lower()
    assert any(tok in evidence_str for tok in ("unlisted", "not listed", "neutral", "salary")), (
        f"Expected unlisted salary note in evidence: {constraints}"
    )


def test_sparse_empty_jd_and_single_job_cold_start(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-SC5 [MISSION CORNER CASE]: Single minimal sparse JD scores cleanly with finite floats."""
    _, _, db, raw_items = _crawl_and_score(tmp_path, mock_server, e2e, "scoring-sparse")
    assert len(raw_items) == 1
    item = e2e.normalize_job_item(raw_items[0])

    score = float(item["final_score"])
    assert math.isfinite(score) and 0.0 <= score <= 100.0
    assert item["grade"] in ("A", "B", "C", "D")

    show = e2e.run_cli(["show", str(item["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    for dim_name, dim_data in detail["dimensions"].items():
        val = float(dim_data["score"])
        assert math.isfinite(val) and 0.0 <= val <= 100.0, f"Invalid {dim_name} score: {val}"


def test_score_bounds_0_100_and_must_have_penalty(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-SC6: Every score stays in [0, 100] and omitting a `must_have: true` skill lowers score."""
    _, _, db, raw_items = _crawl_and_score(tmp_path, mock_server, e2e, "scoring-skills")
    with_mh = e2e.find_job_by_title(raw_items, "Required Match")
    without_mh = e2e.find_job_by_title(raw_items, "Missing Must-Have")

    assert float(with_mh["final_score"]) > float(without_mh["final_score"])

    for raw in raw_items:
        norm = e2e.normalize_job_item(raw)
        assert 0.0 <= float(norm["final_score"]) <= 100.0
        show = e2e.run_cli(["show", str(norm["id"]), "--db", str(db), "--json"], cwd=tmp_path)
        detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
        for dim in detail["dimensions"].values():
            assert 0.0 <= float(dim["score"]) <= 100.0
