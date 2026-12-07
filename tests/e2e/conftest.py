"""Shared pytest configuration, fixtures, and opaque-box helpers for E2E tests.

Strictly stdlib + pytest at module top-level so collection succeeds cleanly
under both `--import-mode=prepend` and `--import-mode=importlib` before M1-M5
finish installing optional runtime packages.
"""

from __future__ import annotations

import copy
import importlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_E2E_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _E2E_DIR.parent.parent

_SECRET_ENV_VARS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OLLAMA_API_KEY",
    "SLACK_WEBHOOK_URL",
    "DISCORD_WEBHOOK_URL",
)


def pytest_configure(config: pytest.Config) -> None:
    """Register all E2E pytest markers and ensure tests/e2e is importable."""
    dir_str = str(_E2E_DIR)
    if dir_str not in sys.path:
        sys.path.insert(0, dir_str)
    for marker in (
        "e2e: End-to-end opaque-box test",
        "tier1: Tier 1 happy-path feature coverage test",
        "tier2: Tier 2 boundary, negative, error, and security test",
        "tier3: Tier 3 pairwise cross-feature workflow test",
        "tier4: Tier 4 end-to-end realistic user journey test",
        "playwright: Test requiring headless Playwright browser rendering",
    ):
        config.addinivalue_line("markers", marker)


def _import_e2e_module(module_name: str) -> Any:
    dir_str = str(_E2E_DIR)
    if dir_str not in sys.path:
        sys.path.insert(0, dir_str)
    return importlib.import_module(module_name)


def _format_yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _dump_yaml_lines(value: Any, indent: int = 0) -> list[str]:
    prefix = " " * indent
    if isinstance(value, dict):
        if not value:
            return [f"{prefix}{{}}"]
        lines: list[str] = []
        for key, item in value.items():
            key_str = str(key)
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{prefix}{key_str}:")
                lines.extend(_dump_yaml_lines(item, indent + 2))
            elif isinstance(item, dict):
                lines.append(f"{prefix}{key_str}: {{}}")
            elif isinstance(item, list):
                lines.append(f"{prefix}{key_str}: []")
            else:
                lines.append(f"{prefix}{key_str}: {_format_yaml_scalar(item)}")
        return lines

    if isinstance(value, list):
        if not value:
            return [f"{prefix}[]"]
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                item_lines = _dump_yaml_lines(item, indent + 2)
                first = item_lines[0].lstrip()
                lines.append(f"{prefix}- {first}")
                lines.extend(item_lines[1:])
            elif isinstance(item, list) and item:
                lines.append(f"{prefix}-")
                lines.extend(_dump_yaml_lines(item, indent + 2))
            else:
                lines.append(f"{prefix}- {_format_yaml_scalar(item)}")
        return lines

    return [f"{prefix}{_format_yaml_scalar(value)}"]


def dump_yaml(data: Any) -> str:
    """Serialise Python dicts/lists/scalars into clean YAML 1.2 using pure stdlib."""
    return "\n".join(_dump_yaml_lines(data)) + "\n"


def load_yaml_text(text: str) -> Any:
    """Parse YAML text lazily using PyYAML at test runtime."""
    import yaml

    return yaml.safe_load(text)


def load_yaml_file(path: Path) -> Any:
    """Read and parse a YAML file lazily using PyYAML at test runtime."""
    return load_yaml_text(path.read_text(encoding="utf-8"))


def resolve_cli_cmd() -> list[str]:
    """Prefer installed `job-crawler` binary; fall back to python -m ai_job_crawler.cli."""
    exe = shutil.which("job-crawler")
    if exe:
        return [exe]
    return [sys.executable, "-m", "ai_job_crawler.cli"]


def run_cli(
    args: list[str],
    cwd: Path,
    *,
    env: dict[str, str | None] | None = None,
    timeout: int = 60,
) -> subprocess.CompletedProcess[str]:
    """Execute `job-crawler` in an isolated subprocess with sanitised secret env vars."""
    proc_env = dict(os.environ)
    for key in _SECRET_ENV_VARS:
        proc_env.pop(key, None)
    if env:
        for key, val in env.items():
            if val is None:
                proc_env.pop(key, None)
            else:
                proc_env[key] = val

    cmd = resolve_cli_cmd() + list(args)
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=proc_env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def make_profile_yaml(
    path: Path,
    overrides: dict[str, Any] | None = None,
) -> Path:
    """Write a validated CandidateProfile YAML file based on GOLDEN_PROFILE_DICT."""
    fx = _import_e2e_module("fixtures")
    data = copy.deepcopy(fx.GOLDEN_PROFILE_DICT)
    if overrides:
        data.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_yaml(data), encoding="utf-8")
    return path


def make_crawler_config(
    path: Path,
    *,
    db_path: Path,
    profile_path: Path | None = None,
    resume_path: Path | None = None,
    sources: list[dict[str, Any]] | None = None,
    crawl: dict[str, Any] | None = None,
    scoring: dict[str, Any] | None = None,
    llm: dict[str, Any] | None = None,
    notifications: dict[str, Any] | None = None,
) -> Path:
    """Write a complete crawler.yaml configured for fast offline local testing."""
    crawl_cfg: dict[str, Any] = {
        "user_agent": "AIJobCrawler/0.1 (+https://github.com/thenayanhazra/ai-job-crawler)",
        "respect_robots": True,
        "requests_per_second": 50.0,
        "min_delay_seconds": 0.0,
        "timeout_seconds": 15.0,
        "max_retries": 1,
        "max_response_bytes": 5242880,
        "max_concurrent_sources": 4,
        "max_concurrency_per_host": 4,
        "allow_local_hosts": True,
        "browser_enabled": False,
        "browser_timeout_seconds": 20.0,
    }
    if crawl:
        crawl_cfg.update(crawl)

    scoring_cfg: dict[str, Any] = {
        "weights": {
            "skills": 0.35,
            "title": 0.20,
            "domain": 0.15,
            "similarity": 0.15,
            "constraints": 0.15,
        },
        "grade_thresholds": {"A": 80.0, "B": 65.0, "C": 45.0},
        "custom_aliases": {},
        "currency_rates_to_usd": {
            "USD": 1.0,
            "GBP": 1.27,
            "EUR": 1.08,
            "CAD": 0.73,
            "AUD": 0.65,
            "INR": 0.012,
        },
    }
    if scoring:
        for k, v in scoring.items():
            if isinstance(v, dict) and isinstance(scoring_cfg.get(k), dict):
                merged = dict(scoring_cfg[k])
                merged.update(v)
                scoring_cfg[k] = merged
            else:
                scoring_cfg[k] = v

    llm_cfg: dict[str, Any] = {
        "enabled": False,
        "provider": "openai",
        "model": "gpt-4.1-mini",
        "api_key_env": "OPENAI_API_KEY",
        "base_url": None,
        "top_k": 15,
        "blend_deterministic_weight": 0.70,
        "timeout_seconds": 15.0,
    }
    if llm:
        llm_cfg.update(llm)

    notif_cfg: dict[str, Any] = {
        "slack_webhook_env": "SLACK_WEBHOOK_URL",
        "discord_webhook_env": "DISCORD_WEBHOOK_URL",
        "min_grade": "B",
        "max_items": 10,
    }
    if notifications:
        notif_cfg.update(notifications)

    cfg: dict[str, Any] = {
        "profile_path": str(profile_path) if profile_path is not None else None,
        "resume_path": str(resume_path) if resume_path is not None else None,
        "database_path": str(db_path),
        "crawl": crawl_cfg,
        "sources": sources if sources is not None else [],
        "scoring": scoring_cfg,
        "llm": llm_cfg,
        "notifications": notif_cfg,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_yaml(cfg), encoding="utf-8")
    return path


def create_dashboard_client(db_path: Path, profile_hash: str | None = None) -> Any:
    """Create a FastAPI TestClient using the frozen create_app factory lazily."""
    from fastapi.testclient import TestClient

    from ai_job_crawler.web.app import create_app

    app = create_app(db_path, profile_hash=profile_hash)
    return TestClient(app)


def assert_no_traceback(result: subprocess.CompletedProcess[str]) -> None:
    """Assert neither stdout nor stderr contains an unhandled Python traceback."""
    combined = (result.stdout or "") + "\n" + (result.stderr or "")
    assert "Traceback (most recent call last):" not in combined, (
        f"Unexpected Python traceback in CLI output:\n{combined}"
    )


def parse_json_stdout(result: subprocess.CompletedProcess[str]) -> Any:
    """Parse JSON from CLI stdout, tolerating leading non-JSON log lines if any."""
    text = (result.stdout or "").strip()
    assert text, f"Expected JSON stdout, got empty output. stderr={result.stderr!r}"
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        for idx, ch in enumerate(text):
            if ch in "[{":
                try:
                    return json.loads(text[idx:])
                except json.JSONDecodeError:
                    continue
        raise AssertionError(f"Could not parse JSON from stdout:\n{text}") from None


def extract_job_list(payload: Any) -> list[dict[str, Any]]:
    """Extract list of job entries from either a bare list or an envelope dict."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("items", "jobs", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                return val
    raise AssertionError(f"Expected job list or envelope dict, got: {type(payload).__name__}")


def normalize_job_item(entry: dict[str, Any]) -> dict[str, Any]:
    """Normalize a JobWithFitment or flattened CLI job dict into uniform fields."""
    job = entry.get("job") if isinstance(entry.get("job"), dict) else entry
    fitment = entry.get("fitment") if isinstance(entry.get("fitment"), dict) else None
    if fitment is None and any(
        k in entry for k in ("final_score", "deterministic_score", "grade", "dimensions")
    ):
        fitment = entry

    return {
        "raw": entry,
        "job": job,
        "fitment": fitment,
        "id": job.get("id") or entry.get("job_id") or entry.get("id"),
        "title": job.get("title", ""),
        "company": job.get("company", ""),
        "canonical_url": job.get("canonical_url") or job.get("url") or "",
        "source_name": job.get("source_name") or entry.get("source_name") or "",
        "work_mode": job.get("work_mode") or entry.get("work_mode") or "",
        "salary_min": job.get("salary_min"),
        "salary_max": job.get("salary_max"),
        "salary_currency": job.get("salary_currency"),
        "description_text": job.get("description_text") or "",
        "status": entry.get("status") or job.get("status") or "new",
        "notes": entry.get("notes") if entry.get("notes") is not None else "",
        "sources": entry.get("sources") if isinstance(entry.get("sources"), list) else [],
        "notified_at": entry.get("notified_at"),
        "final_score": fitment.get("final_score") if fitment else None,
        "deterministic_score": fitment.get("deterministic_score") if fitment else None,
        "grade": fitment.get("grade") if fitment else None,
        "disqualified": fitment.get("disqualified") if fitment else None,
        "disqualification_reasons": (fitment.get("disqualification_reasons") if fitment else []),
        "penalties_applied": fitment.get("penalties_applied") if fitment else [],
        "dimensions": fitment.get("dimensions") if fitment else {},
        "matched_skills": fitment.get("matched_skills") if fitment else [],
        "missing_skills": fitment.get("missing_skills") if fitment else [],
        "summary": fitment.get("summary") if fitment else "",
        "llm_analysis": fitment.get("llm_analysis") if fitment else None,
    }


def extract_skill_names(profile_json: dict[str, Any]) -> set[str]:
    """Extract lowercased skill names from CandidateProfile JSON."""
    skills = profile_json.get("skills", [])
    names: set[str] = set()
    for item in skills:
        if isinstance(item, dict) and "name" in item:
            names.add(str(item["name"]).strip().lower())
        elif isinstance(item, str):
            names.add(item.strip().lower())
    return names


def extract_matched_skill_names(norm_item: dict[str, Any]) -> set[str]:
    """Extract lowercased matched skill names from a normalized job item."""
    names: set[str] = set()
    for item in norm_item.get("matched_skills") or []:
        if isinstance(item, dict):
            val = item.get("skill") or item.get("name")
            if val:
                names.add(str(val).strip().lower())
        elif isinstance(item, str):
            names.add(item.strip().lower())
    return names


def find_job_by_title(items: list[dict[str, Any]], substring: str) -> dict[str, Any]:
    """Locate the matching normalized job item (exact title match first, then substring)."""
    needle = substring.lower()
    normalised = [normalize_job_item(raw) for raw in items]
    for norm in normalised:
        if str(norm["title"]).lower() == needle:
            return norm
    for norm in normalised:
        if needle in str(norm["title"]).lower():
            return norm
    titles = [n["title"] for n in normalised]
    raise AssertionError(f"Job containing {substring!r} not found in {titles!r}")


def extract_total_jobs(status_json: dict[str, Any]) -> int:
    """Read total_jobs integer from CLI `status --json` payload."""
    if isinstance(status_json.get("total_jobs"), int):
        return status_json["total_jobs"]
    stats = status_json.get("stats")
    if isinstance(stats, dict) and isinstance(stats.get("total_jobs"), int):
        return stats["total_jobs"]
    if isinstance(status_json.get("jobs_count"), int):
        return status_json["jobs_count"]
    raise AssertionError(f"Could not locate total_jobs in status payload: {status_json!r}")


def repo_root() -> Path:
    """Return the repository root directory."""
    return _REPO_ROOT


@pytest.fixture(scope="session")
def _session_mock_server() -> Generator[Any, None, None]:
    mod = _import_e2e_module("mock_server")
    srv = mod.MockE2EServer()
    srv.start()
    try:
        yield srv
    finally:
        srv.stop()


@pytest.fixture
def mock_server(_session_mock_server: Any) -> Any:
    """Provide a reset, isolated local MockE2EServer for each test."""
    _session_mock_server.reset_state()
    return _session_mock_server


@pytest.fixture
def e2e() -> SimpleNamespace:
    """Bundle all opaque-box E2E helpers and fixtures for concise test signatures."""
    fx = _import_e2e_module("fixtures")
    return SimpleNamespace(
        run_cli=run_cli,
        make_profile_yaml=make_profile_yaml,
        make_crawler_config=make_crawler_config,
        create_dashboard_client=create_dashboard_client,
        dump_yaml=dump_yaml,
        load_yaml_text=load_yaml_text,
        load_yaml_file=load_yaml_file,
        parse_json_stdout=parse_json_stdout,
        extract_job_list=extract_job_list,
        normalize_job_item=normalize_job_item,
        extract_skill_names=extract_skill_names,
        extract_matched_skill_names=extract_matched_skill_names,
        find_job_by_title=find_job_by_title,
        extract_total_jobs=extract_total_jobs,
        assert_no_traceback=assert_no_traceback,
        repo_root=repo_root,
        fixtures=fx,
    )
