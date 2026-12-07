"""Unit tests for ai_job_crawler.config (validation, hashing, YAML round-trip, secrets)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from ai_job_crawler.config import (
    AppConfig,
    GradeThresholds,
    LLMConfig,
    NotificationConfig,
    ScoringConfig,
    ScoringWeights,
    SourceConfig,
    load_config,
    resolve_discord_webhook,
    resolve_llm_api_key,
    resolve_slack_webhook,
    save_config,
    scoring_config_hash,
)
from ai_job_crawler.models import FitGrade


def test_config_import_hygiene() -> None:
    """config.py must import only models, yaml, pydantic, and stdlib."""
    config_path = Path(__file__).resolve().parents[2] / "ai_job_crawler" / "config.py"
    tree = ast.parse(config_path.read_text(encoding="utf-8"))
    allowed = set(sys.stdlib_module_names) | {"pydantic", "yaml", "ai_job_crawler"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root in allowed
            if root == "ai_job_crawler":
                assert node.module == "ai_job_crawler.models"


def test_default_app_config_matches_frozen_contract() -> None:
    """Default AppConfig values match PROJECT.md specifications."""
    cfg = AppConfig()
    assert cfg.profile_path == "profile.yaml"
    assert cfg.resume_path is None
    assert cfg.database_path == ".job_crawler/jobs.db"
    assert cfg.crawl.allow_local_hosts is False
    assert cfg.crawl.max_response_bytes == 5_242_880
    assert cfg.crawl.browser_enabled is False
    assert cfg.crawl.browser_timeout_seconds == 20.0
    assert cfg.llm.enabled is False
    assert cfg.llm.blend_deterministic_weight == 0.70
    assert cfg.llm.timeout_seconds == 30.0
    assert cfg.notifications.min_grade == FitGrade.B
    assert set(cfg.scoring.currency_rates_to_usd) == {"USD", "GBP", "EUR", "CAD", "AUD", "INR"}


def test_scoring_weights_normalisation_and_errors() -> None:
    """ScoringWeights auto-normalises relative weights and rejects zero/negative values."""
    w = ScoringWeights(skills=35, title=20, domain=15, similarity=15, constraints=15)
    assert w.skills == pytest.approx(0.35)
    assert w.title == pytest.approx(0.20)
    assert sum(w.as_dict().values()) == pytest.approx(1.0)

    with pytest.raises(ValidationError):
        ScoringWeights(skills=0, title=0, domain=0, similarity=0, constraints=0)
    with pytest.raises(ValidationError):
        ScoringWeights(skills=-0.1)


def test_grade_thresholds_ordering_and_mapping() -> None:
    """GradeThresholds enforces A > B > C > 0 and maps scores cleanly."""
    gt = GradeThresholds()
    assert gt.grade_for(85.0) == FitGrade.A
    assert gt.grade_for(80.0) == FitGrade.A
    assert gt.grade_for(70.0) == FitGrade.B
    assert gt.grade_for(50.0) == FitGrade.C
    assert gt.grade_for(44.9) == FitGrade.D
    assert gt.grade_for(95.0, disqualified=True) == FitGrade.D

    with pytest.raises(ValidationError):
        GradeThresholds(A=60.0, B=65.0, C=45.0)
    with pytest.raises(ValidationError):
        GradeThresholds(A=80.0, B=65.0, C=0.0)


def test_source_config_validation_and_uniqueness() -> None:
    """SourceConfig validates ATS slug/url, RSS/generic url, and AppConfig rejects duplicates."""
    gh = SourceConfig(
        name="anthropic",
        type="Greenhouse",  # type: ignore[arg-type]
        slug="anthropic",
        api_base_url="http://127.0.0.1:8080/",
    )
    assert gh.type == "greenhouse"
    assert gh.api_base_url == "http://127.0.0.1:8080"

    with pytest.raises(ValidationError):
        SourceConfig(name="broken_ats", type="greenhouse", enabled=True)
    with pytest.raises(ValidationError):
        SourceConfig(name="broken_rss", type="rss", enabled=True)

    # Disabled sources are permitted without slug/url
    disabled = SourceConfig(name="disabled_generic", type="generic", enabled=False)
    assert disabled.enabled is False

    # Duplicate source names (case-insensitive) fail AppConfig validation
    with pytest.raises(ValidationError):
        AppConfig(
            sources=[
                SourceConfig(name="Anthropic", type="greenhouse", slug="anthropic"),
                SourceConfig(name="anthropic", type="ashby", slug="anthropic"),
            ]
        )


def test_scoring_config_hash_determinism_and_sensitivity() -> None:
    """scoring_config_hash is invariant to proportional weights/key order and sensitive to edits."""
    c1 = ScoringConfig(
        weights=ScoringWeights(skills=35, title=20, domain=15, similarity=15, constraints=15),
        custom_aliases={"b": "python", "a": "rust"},
        currency_rates_to_usd={"CHF": 1.12, "GBP": 1.30},
    )
    c2 = ScoringConfig(
        weights=ScoringWeights(
            skills=0.35, title=0.20, domain=0.15, similarity=0.15, constraints=0.15
        ),
        custom_aliases={"A": "Rust", "B": "Python"},
        currency_rates_to_usd={"gbp": 1.30, "chf": 1.12},
    )
    h1 = scoring_config_hash(c1)
    h2 = scoring_config_hash(c2)
    assert len(h1) == 64
    assert h1 == h2
    assert c1.currency_rates_to_usd["USD"] == 1.0  # defaults preserved when overriding

    c3 = ScoringConfig(grade_thresholds=GradeThresholds(A=85.0, B=65.0, C=45.0))
    assert scoring_config_hash(c3) != h1


def test_plaintext_secrets_rejected_and_env_resolution(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Plaintext API keys/webhooks are rejected; env-resolved secrets never leak into dumps."""
    with pytest.raises(ValidationError, match="Plaintext API keys"):
        LLMConfig.model_validate({"api_key": "sk-secret-value"})

    with pytest.raises(ValidationError, match="Plaintext webhook URLs"):
        NotificationConfig.model_validate({"slack_webhook_url": "https://hooks.slack.com/x"})

    cfg = AppConfig()
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-env-key")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.com/services/T/B/X")
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)

    assert resolve_llm_api_key(cfg.llm) == "sk-test-env-key"
    assert resolve_slack_webhook(cfg.notifications) == "https://hooks.slack.com/services/T/B/X"
    assert resolve_discord_webhook(cfg.notifications) is None

    out = save_config(cfg, tmp_path / "crawler.yaml")
    saved_text = out.read_text(encoding="utf-8")
    assert "sk-test-env-key" not in saved_text
    assert "hooks.slack.com" not in saved_text
    assert "!!python" not in saved_text

    reloaded = load_config(out)
    assert reloaded == cfg


def test_load_config_empty_invalid_and_example(
    tmp_path: Path,
    example_crawler_config_path: Path,
) -> None:
    """load_config handles empty YAML, rejects non-mappings, and validates crawler.example.yaml."""
    empty_file = tmp_path / "empty.yaml"
    empty_file.write_text("", encoding="utf-8")
    assert load_config(empty_file) == AppConfig()

    bad_file = tmp_path / "bad.yaml"
    bad_file.write_text("- item1\n- item2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        load_config(bad_file)

    example_cfg = load_config(example_crawler_config_path)
    source_names = {s.name for s in example_cfg.sources}
    expected_ats = {
        "anthropic",
        "cloudflare",
        "stripe",
        "palantir",
        "openai",
        "cohere",
        "perplexity",
        "linear",
        "huggingface",
    }
    expected_feeds = {
        "himalayas",
        "jobicy",
        "hn_who_is_hiring",
        "weworkremotely",
        "remoteok",
        "arbeitnow",
    }
    assert expected_ats.issubset(source_names)
    assert expected_feeds.issubset(source_names)
