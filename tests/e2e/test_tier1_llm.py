"""Tier 1 Happy-Path E2E Tests — Area 5: Stage 2 Optional LLM Re-Ranking (5 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier1]


def _seed_anthropic_board(
    tmp_path: Path,
    mock_server: Any,
    e2e: SimpleNamespace,
    *,
    llm_cfg: dict[str, Any],
) -> tuple[Path, Path, Path]:
    db = tmp_path / "jobs.db"
    prof = e2e.make_profile_yaml(tmp_path / "profile.yaml")
    cfg = e2e.make_crawler_config(
        tmp_path / "crawler.yaml",
        db_path=db,
        profile_path=prof,
        llm=llm_cfg,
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
    c = e2e.run_cli(["crawl", "--config", str(cfg), "--db", str(db)], cwd=tmp_path)
    assert c.returncode == 0, c.stderr
    return cfg, prof, db


def test_llm_openai_provider_blend_and_top_k(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-L1: OpenAI provider respects --top-k 2, applies 0.70/0.30 blend, stores llm_analysis."""
    cfg, prof, db = _seed_anthropic_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/openai",
            "top_k": 2,
            "blend_deterministic_weight": 0.70,
        },
    )

    res = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--llm",
            "--top-k",
            "2",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-openai-key"},
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)

    assert 1 <= len(mock_server.llm_requests) <= 2, (
        f"Expected <= 2 LLM calls for --top-k 2, saw {len(mock_server.llm_requests)}"
    )

    lst = e2e.run_cli(
        ["list", "--config", str(cfg), "--db", str(db), "--include-dismissed", "--json"],
        cwd=tmp_path,
    )
    top_job = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    show = e2e.run_cli(["show", str(top_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))

    llm_an = detail["llm_analysis"]
    assert isinstance(llm_an, dict), f"Expected llm_analysis populated: {detail}"
    assert llm_an.get("rationale")
    assert isinstance(llm_an.get("talking_points"), list) and llm_an["talking_points"]
    assert isinstance(llm_an.get("resume_tailoring_tips"), list) and llm_an["resume_tailoring_tips"]

    det = float(detail["deterministic_score"])
    llm_score = float(llm_an["llm_score"])
    expected_blend = 0.70 * det + 0.30 * llm_score
    assert abs(float(detail["final_score"]) - expected_blend) <= 0.5, (
        f"Expected 0.70*{det}+0.30*{llm_score}={expected_blend}, got {detail['final_score']}"
    )


def test_llm_anthropic_provider_integration(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-L2: Anthropic provider parses Messages API JSON and persists llm_analysis."""
    cfg, prof, db = _seed_anthropic_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "anthropic",
            "model": "claude-3-5-sonnet-latest",
            "api_key_env": "ANTHROPIC_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/anthropic",
            "top_k": 1,
            "blend_deterministic_weight": 0.70,
        },
    )

    res = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--llm",
            "--top-k",
            "1",
        ],
        cwd=tmp_path,
        env={"ANTHROPIC_API_KEY": "test-anthropic-key"},
    )
    assert res.returncode == 0, res.stderr
    assert len(mock_server.llm_requests) == 1
    assert mock_server.llm_requests[0]["provider"] == "anthropic"

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    top_job = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    show = e2e.run_cli(["show", str(top_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    assert detail["llm_analysis"] is not None
    assert abs(float(detail["llm_analysis"]["llm_score"]) - 86.0) <= 0.5


def test_llm_gemini_provider_integration(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-L3: Gemini provider parses generateContent candidate JSON and blends score."""
    cfg, prof, db = _seed_anthropic_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "gemini",
            "model": "gemini-2.0-flash",
            "api_key_env": "GEMINI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/gemini",
            "top_k": 1,
            "blend_deterministic_weight": 0.70,
        },
    )

    res = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--llm",
            "--top-k",
            "1",
        ],
        cwd=tmp_path,
        env={"GEMINI_API_KEY": "test-gemini-key"},
    )
    assert res.returncode == 0, res.stderr
    assert len(mock_server.llm_requests) == 1
    assert mock_server.llm_requests[0]["provider"] == "gemini"

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    top_job = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    show = e2e.run_cli(["show", str(top_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    assert detail["llm_analysis"] is not None
    assert abs(float(detail["llm_analysis"]["llm_score"]) - 84.0) <= 0.5


def test_llm_ollama_provider_without_api_key(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-L4: Ollama local provider succeeds with zero cloud API keys set."""
    cfg, prof, db = _seed_anthropic_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "ollama",
            "model": "llama3.1",
            "api_key_env": "OLLAMA_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/ollama",
            "top_k": 1,
            "blend_deterministic_weight": 0.70,
        },
    )

    # All cloud API keys remain stripped by run_cli().
    res = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--llm",
            "--top-k",
            "1",
        ],
        cwd=tmp_path,
    )
    assert res.returncode == 0, res.stderr
    assert len(mock_server.llm_requests) == 1
    assert mock_server.llm_requests[0]["provider"] == "ollama"

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    top_job = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    show = e2e.run_cli(["show", str(top_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))
    assert detail["llm_analysis"] is not None
    assert abs(float(detail["llm_analysis"]["llm_score"]) - 82.0) <= 0.5


def test_llm_custom_blend_weight_and_transparent_score_preservation(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T1-L5: Custom 0.50 blend weight computes 0.50*det+0.50*llm & preserves both components."""
    mock_server.set_llm_score(40.0)
    cfg, prof, db = _seed_anthropic_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/openai",
            "top_k": 1,
            "blend_deterministic_weight": 0.50,
        },
    )

    res = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--llm",
            "--top-k",
            "1",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-key"},
    )
    assert res.returncode == 0, res.stderr

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    top_job = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    show = e2e.run_cli(["show", str(top_job["id"]), "--db", str(db), "--json"], cwd=tmp_path)
    detail = e2e.normalize_job_item(e2e.parse_json_stdout(show))

    det = float(detail["deterministic_score"])
    llm_val = float(detail["llm_analysis"]["llm_score"])
    assert abs(llm_val - 40.0) <= 0.5
    assert det >= 80.0
    expected = 0.50 * det + 0.50 * llm_val
    assert abs(float(detail["final_score"]) - expected) <= 0.5
