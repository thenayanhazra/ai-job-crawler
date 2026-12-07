"""Tier 2 Boundary, Negative & Security E2E Tests — Area 5: LLM Safety & Fallbacks (6 tests)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.tier2]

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


def _seed_board(
    tmp_path: Path,
    mock_server: Any,
    e2e: SimpleNamespace,
    *,
    slug: str = "anthropic",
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
    return cfg, prof, db


def test_llm_missing_api_key_graceful_fallback_to_stage1(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-L1 [MISSION CORNER CASE]: Missing OPENAI_API_KEY falls back to Stage 1 with exit 0."""
    cfg, prof, db = _seed_board(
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
        },
    )

    # run_cli strips OPENAI_API_KEY by default.
    res = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db), "--llm"],
        cwd=tmp_path,
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    e2e.assert_no_traceback(res)
    assert len(mock_server.llm_requests) == 0

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    staff = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    assert staff["llm_analysis"] is None
    assert float(staff["final_score"]) == float(staff["deterministic_score"])


def test_llm_malformed_non_json_response_graceful_fallback(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-L2 [MISSION CORNER CASE]: Malformed non-JSON LLM reply falls back to Stage 1 cleanly."""
    cfg, prof, db = _seed_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/malformed",
            "top_k": 2,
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
        env={"OPENAI_API_KEY": "test-key"},
    )
    assert res.returncode == 0, res.stderr
    e2e.assert_no_traceback(res)
    assert len(mock_server.llm_requests) >= 1

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    staff = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    assert staff["llm_analysis"] is None
    assert float(staff["final_score"]) == float(staff["deterministic_score"])


def test_llm_out_of_range_score_clamped_to_0_100(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-L3: Out-of-range LLM scores (999 and -50) are clamped safely into [0.0, 100.0]."""
    for route_suffix, label in (("out-of-range", "high"), ("out-of-range-low", "low")):
        sub = tmp_path / label
        sub.mkdir()
        cfg, prof, db = _seed_board(
            sub,
            mock_server,
            e2e,
            llm_cfg={
                "enabled": True,
                "provider": "openai",
                "model": "gpt-4.1-mini",
                "api_key_env": "OPENAI_API_KEY",
                "base_url": f"{mock_server.base_url}/llm/{route_suffix}",
                "top_k": 1,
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
            cwd=sub,
            env={"OPENAI_API_KEY": "test-key"},
        )
        assert res.returncode == 0, res.stderr
        e2e.assert_no_traceback(res)

        lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=sub)
        staff = e2e.find_job_by_title(
            e2e.extract_job_list(e2e.parse_json_stdout(lst)),
            "Staff AI Security Architect",
        )
        assert 0.0 <= float(staff["final_score"]) <= 100.0
        if staff["llm_analysis"] is not None:
            assert 0.0 <= float(staff["llm_analysis"]["llm_score"]) <= 100.0


def test_llm_prompt_injection_fencing_and_bidi_zwsp_stripping(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-L4 [MISSION CORNER CASE]: Outbound LLM body strips Bidi/ZWSP & fences untrusted JD."""
    cfg, prof, db = _seed_board(
        tmp_path,
        mock_server,
        e2e,
        slug="injection",
        llm_cfg={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/injection-check",
            "top_k": 1,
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
    assert len(mock_server.llm_requests) == 1

    captured = mock_server.llm_requests[0]
    raw_body = captured["raw_body"]
    json_body = captured["json_body"]

    # Decode JSON payload strings to inspect actual transmitted characters (including \uXXXX).
    rendered_text = str(json_body) if json_body is not None else raw_body
    assert "<untrusted_job_posting>" in rendered_text
    assert "</untrusted_job_posting>" in rendered_text
    for ch in _FORBIDDEN_BIDI_AND_ZW:
        assert ch not in rendered_text, f"Control/Bidi char {ch!r} leaked to LLM prompt"
        assert ch.encode("unicode_escape").decode("ascii") not in raw_body.lower(), (
            f"Escaped control/Bidi char {ch!r} leaked in raw JSON body"
        )
    if isinstance(json_body, dict):
        assert not json_body.get("tools")
        assert not json_body.get("functions")


def test_llm_http_500_server_error_graceful_fallback(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-L5: HTTP 500 from mock LLM provider falls back cleanly to Stage 1 score with exit 0."""
    cfg, prof, db = _seed_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/error",
            "top_k": 2,
        },
    )

    res = e2e.run_cli(
        ["score", "--config", str(cfg), "--profile", str(prof), "--db", str(db), "--llm"],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-key"},
    )
    assert res.returncode == 0, res.stderr
    e2e.assert_no_traceback(res)

    lst = e2e.run_cli(["list", "--db", str(db), "--include-dismissed", "--json"], cwd=tmp_path)
    staff = e2e.find_job_by_title(
        e2e.extract_job_list(e2e.parse_json_stdout(lst)),
        "Staff AI Security Architect",
    )
    assert staff["llm_analysis"] is None
    assert float(staff["final_score"]) == float(staff["deterministic_score"])


def test_llm_top_k_zero_and_exceeding_db_count_boundary(
    tmp_path: Path, mock_server: Any, e2e: SimpleNamespace
) -> None:
    """T2-L6: `--top-k 0` sends 0 LLM calls; `--top-k 50` on 4-job DB sends <=4 calls cleanly."""
    cfg, prof, db = _seed_board(
        tmp_path,
        mock_server,
        e2e,
        llm_cfg={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "api_key_env": "OPENAI_API_KEY",
            "base_url": f"{mock_server.base_url}/llm/openai",
            "top_k": 5,
        },
    )

    r0 = e2e.run_cli(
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
            "0",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-key"},
    )
    assert r0.returncode == 0, r0.stderr
    assert len(mock_server.llm_requests) == 0

    r50 = e2e.run_cli(
        [
            "score",
            "--config",
            str(cfg),
            "--profile",
            str(prof),
            "--db",
            str(db),
            "--rescore",
            "--llm",
            "--top-k",
            "50",
        ],
        cwd=tmp_path,
        env={"OPENAI_API_KEY": "test-key"},
    )
    assert r50.returncode == 0, r50.stderr
    assert 1 <= len(mock_server.llm_requests) <= 4
