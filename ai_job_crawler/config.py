"""Configuration schema, YAML persistence, hashing, and env-var secret resolution.

This module imports only ``ai_job_crawler.models``, ``PyYAML``, ``pydantic``,
and the Python standard library.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ai_job_crawler.models import FitGrade

SourceType = Literal[
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "smartrecruiters",
    "himalayas",
    "jobicy",
    "hn_algolia",
    "remoteok",
    "arbeitnow",
    "rss",
    "generic",
]

LLMProvider = Literal["openai", "anthropic", "gemini", "ollama"]

ATS_SOURCE_TYPES: frozenset[str] = frozenset(
    {"greenhouse", "lever", "ashby", "workable", "smartrecruiters"}
)
URL_REQUIRED_SOURCE_TYPES: frozenset[str] = frozenset({"rss", "generic"})

DEFAULT_CURRENCY_RATES_TO_USD: dict[str, float] = {
    "USD": 1.0,
    "GBP": 1.27,
    "EUR": 1.08,
    "CAD": 0.73,
    "AUD": 0.65,
    "INR": 0.012,
}

_FORBIDDEN_LLM_SECRET_KEYS: frozenset[str] = frozenset({"api_key", "secret_key", "token"})
_FORBIDDEN_WEBHOOK_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "slack_webhook",
        "slack_webhook_url",
        "discord_webhook",
        "discord_webhook_url",
        "webhook_url",
    }
)


class _ConfigModel(BaseModel):
    """Base configuration shared across configuration models."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")


class CrawlPolicyConfig(_ConfigModel):
    """HTTP politeness, concurrency, SSRF, and optional browser rendering policy."""

    user_agent: str = "AIJobCrawler/0.1 (+https://github.com/thenayanhazra/ai-job-crawler)"
    respect_robots: bool = True
    requests_per_second: float = Field(default=1.0, gt=0.0, le=50.0)
    min_delay_seconds: float = Field(default=0.5, ge=0.0, le=60.0)
    timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    max_retries: int = Field(default=2, ge=0, le=10)
    max_response_bytes: int = Field(default=5_242_880, ge=1024, le=52_428_800)
    max_concurrent_sources: int = Field(default=4, ge=1, le=32)
    max_concurrency_per_host: int = Field(default=2, ge=1, le=16)
    allow_local_hosts: bool = False
    browser_enabled: bool = False
    browser_timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0)


class SourceConfig(_ConfigModel):
    """Configuration for a single ATS, aggregator, RSS, or generic job source."""

    name: str = Field(min_length=1)
    type: SourceType
    enabled: bool = True
    slug: str | None = None
    url: str | None = None
    api_base_url: str | None = None
    render_js: bool = False
    max_pages: int = Field(default=3, ge=1, le=100)
    fetch_full_list: bool = False
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name", mode="before")
    @classmethod
    def _strip_name(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                raise ValueError("Source name must not be blank.")
            return cleaned
        return value

    @field_validator("type", mode="before")
    @classmethod
    def _normalise_type(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("slug", "url", mode="before")
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("api_base_url", mode="before")
    @classmethod
    def _normalise_api_base_url(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip().rstrip("/")
            return cleaned or None
        return value

    @field_validator("params", mode="before")
    @classmethod
    def _coerce_params(cls, value: Any) -> Any:
        return {} if value is None else value

    @model_validator(mode="after")
    def _validate_source_requirements(self) -> SourceConfig:
        if self.enabled:
            if self.type in ATS_SOURCE_TYPES and not (self.slug or self.url):
                raise ValueError(
                    f"ATS source '{self.name}' ({self.type}) requires either 'slug' or 'url'."
                )
            if self.type in URL_REQUIRED_SOURCE_TYPES and not self.url:
                raise ValueError(f"Source '{self.name}' ({self.type}) requires 'url'.")
        return self


class ScoringWeights(_ConfigModel):
    """Five-dimension deterministic scoring weights, automatically normalised to sum to 1.0."""

    skills: float = Field(default=0.35, ge=0.0)
    title: float = Field(default=0.20, ge=0.0)
    domain: float = Field(default=0.15, ge=0.0)
    similarity: float = Field(default=0.15, ge=0.0)
    constraints: float = Field(default=0.15, ge=0.0)

    @model_validator(mode="after")
    def _normalise_weights(self) -> ScoringWeights:
        total = self.skills + self.title + self.domain + self.similarity + self.constraints
        if total <= 0.0:
            raise ValueError("Scoring weights must sum to a positive value.")
        if abs(total - 1.0) > 1e-9:
            self.skills = self.skills / total
            self.title = self.title / total
            self.domain = self.domain / total
            self.similarity = self.similarity / total
            self.constraints = self.constraints / total
        return self

    def as_dict(self) -> dict[str, float]:
        """Return all five dimension weights as a plain dictionary."""
        return {
            "skills": self.skills,
            "title": self.title,
            "domain": self.domain,
            "similarity": self.similarity,
            "constraints": self.constraints,
        }


class GradeThresholds(_ConfigModel):
    """Minimum score thresholds for letter grades A, B, and C (D is below C or disqualified)."""

    A: float = Field(default=80.0, ge=0.0, le=100.0)
    B: float = Field(default=65.0, ge=0.0, le=100.0)
    C: float = Field(default=45.0, ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _validate_ordering(self) -> GradeThresholds:
        if not (self.A > self.B > self.C > 0.0):
            raise ValueError("Grade thresholds must satisfy A > B > C > 0.")
        return self

    def grade_for(self, score: float, *, disqualified: bool = False) -> FitGrade:
        """Map a numeric score (and disqualification flag) to a ``FitGrade``."""
        if disqualified:
            return FitGrade.D
        if score >= self.A:
            return FitGrade.A
        if score >= self.B:
            return FitGrade.B
        if score >= self.C:
            return FitGrade.C
        return FitGrade.D


class ScoringConfig(_ConfigModel):
    """Deterministic scoring weights, grade bands, custom aliases, and FX rates."""

    weights: ScoringWeights = Field(default_factory=ScoringWeights)
    grade_thresholds: GradeThresholds = Field(default_factory=GradeThresholds)
    custom_aliases: dict[str, str] = Field(default_factory=dict)
    currency_rates_to_usd: dict[str, float] = Field(
        default_factory=lambda: dict(DEFAULT_CURRENCY_RATES_TO_USD)
    )

    @field_validator("custom_aliases", mode="before")
    @classmethod
    def _normalise_custom_aliases(cls, value: Any) -> dict[str, str]:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError("custom_aliases must be a mapping of alias to canonical skill.")
        cleaned: dict[str, str] = {}
        for key, target in value.items():
            if not isinstance(key, str) or not isinstance(target, str):
                raise ValueError("custom_aliases keys and values must be strings.")
            norm_key = key.strip().lower()
            norm_target = target.strip().lower()
            if not norm_key or not norm_target:
                raise ValueError("custom_aliases keys and values must not be empty.")
            cleaned[norm_key] = norm_target
        return cleaned

    @field_validator("currency_rates_to_usd", mode="before")
    @classmethod
    def _normalise_currency_rates(cls, value: Any) -> dict[str, float]:
        merged = dict(DEFAULT_CURRENCY_RATES_TO_USD)
        if value is None:
            return merged
        if not isinstance(value, dict):
            raise ValueError("currency_rates_to_usd must be a mapping of currency code to rate.")
        for code, rate in value.items():
            if not isinstance(code, str) or not code.strip():
                raise ValueError("Currency codes must be non-empty strings.")
            try:
                numeric_rate = float(rate)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid currency rate for '{code}': {rate!r}") from exc
            if numeric_rate <= 0.0:
                raise ValueError(f"Currency rate for '{code}' must be positive.")
            merged[code.strip().upper()] = numeric_rate
        return merged


class LLMConfig(_ConfigModel):
    """Optional Stage 2 LLM re-ranking configuration (secrets via env var only)."""

    enabled: bool = False
    provider: LLMProvider = "openai"
    model: str = "gpt-4.1-mini"
    api_key_env: str = "OPENAI_API_KEY"
    base_url: str | None = None
    top_k: int = Field(default=15, ge=1, le=200)
    blend_deterministic_weight: float = Field(default=0.70, ge=0.0, le=1.0)
    timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)

    @model_validator(mode="before")
    @classmethod
    def _reject_plaintext_secrets(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in _FORBIDDEN_LLM_SECRET_KEYS:
                if key in data and data[key] is not None:
                    raise ValueError(
                        "Plaintext API keys must not be stored in configuration; "
                        "use 'api_key_env' to specify an environment variable name."
                    )
        return data

    @field_validator("provider", mode="before")
    @classmethod
    def _normalise_provider(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("base_url", mode="before")
    @classmethod
    def _normalise_base_url(cls, value: Any) -> Any:
        if isinstance(value, str):
            cleaned = value.strip().rstrip("/")
            return cleaned or None
        return value


class NotificationConfig(_ConfigModel):
    """Webhook notification configuration (webhook URLs via env vars only)."""

    slack_webhook_env: str = "SLACK_WEBHOOK_URL"
    discord_webhook_env: str = "DISCORD_WEBHOOK_URL"
    min_grade: FitGrade = FitGrade.B
    max_items: int = Field(default=10, ge=1, le=100)

    @model_validator(mode="before")
    @classmethod
    def _reject_plaintext_webhooks(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in _FORBIDDEN_WEBHOOK_SECRET_KEYS:
                if key in data and data[key] is not None:
                    raise ValueError(
                        "Plaintext webhook URLs must not be stored in configuration; "
                        "use 'slack_webhook_env' or 'discord_webhook_env'."
                    )
        return data


class AppConfig(_ConfigModel):
    """Top-level configuration loaded from ``crawler.yaml``."""

    profile_path: str | None = "profile.yaml"
    resume_path: str | None = None
    database_path: str = ".job_crawler/jobs.db"
    crawl: CrawlPolicyConfig = Field(default_factory=CrawlPolicyConfig)
    sources: list[SourceConfig] = Field(default_factory=list)
    scoring: ScoringConfig = Field(default_factory=ScoringConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)

    @field_validator("sources", mode="before")
    @classmethod
    def _coerce_sources(cls, value: Any) -> Any:
        return [] if value is None else value

    @model_validator(mode="after")
    def _validate_unique_source_names(self) -> AppConfig:
        seen: set[str] = set()
        for source in self.sources:
            key = source.name.lower()
            if key in seen:
                raise ValueError(f"Duplicate source name detected: '{source.name}'.")
            seen.add(key)
        return self


def scoring_config_hash(scoring: ScoringConfig) -> str:
    """Compute a deterministic SHA-256 hash over scoring parameters for cache invalidation."""
    payload = {
        "weights": {k: round(v, 6) for k, v in sorted(scoring.weights.as_dict().items())},
        "grade_thresholds": {
            "A": round(scoring.grade_thresholds.A, 6),
            "B": round(scoring.grade_thresholds.B, 6),
            "C": round(scoring.grade_thresholds.C, 6),
        },
        "custom_aliases": dict(sorted(scoring.custom_aliases.items())),
        "currency_rates_to_usd": {
            k: round(v, 6) for k, v in sorted(scoring.currency_rates_to_usd.items())
        },
    }
    serialised = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(serialised.encode("utf-8")).hexdigest()


def load_config(path: str | Path) -> AppConfig:
    """Load and validate an ``AppConfig`` from a YAML file using ``yaml.safe_load``."""
    cfg_path = Path(path)
    raw_text = cfg_path.read_text(encoding="utf-8")
    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise ValueError(f"Failed to parse YAML in '{cfg_path}': {exc}") from exc
    if data is None:
        return AppConfig()
    if not isinstance(data, dict):
        raise ValueError(f"Configuration file '{cfg_path}' must contain a YAML mapping.")
    return AppConfig.model_validate(data)


def save_config(cfg: AppConfig, path: str | Path) -> Path:
    """Persist an ``AppConfig`` to YAML with plain JSON-safe primitives and zero secrets."""
    cfg_path = Path(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    data = cfg.model_dump(mode="json")
    rendered = yaml.safe_dump(
        data,
        sort_keys=False,
        default_flow_style=False,
        allow_unicode=True,
    )
    cfg_path.write_text(rendered, encoding="utf-8")
    return cfg_path


def resolve_env_secret(env_var: str | None) -> str | None:
    """Read a secret from an environment variable name without mutating configuration."""
    if not env_var or not env_var.strip():
        return None
    value = os.environ.get(env_var.strip())
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def resolve_llm_api_key(llm: LLMConfig) -> str | None:
    """Resolve the configured LLM provider API key strictly from the environment."""
    return resolve_env_secret(llm.api_key_env)


def resolve_slack_webhook(notifications: NotificationConfig) -> str | None:
    """Resolve the Slack incoming webhook URL strictly from the environment."""
    return resolve_env_secret(notifications.slack_webhook_env)


def resolve_discord_webhook(notifications: NotificationConfig) -> str | None:
    """Resolve the Discord webhook URL strictly from the environment."""
    return resolve_env_secret(notifications.discord_webhook_env)
