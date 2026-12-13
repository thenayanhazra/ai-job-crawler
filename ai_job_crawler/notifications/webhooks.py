"""Slack (Block Kit) and Discord (Embed) webhook notification delivery with dry-run & dedup."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from ai_job_crawler.config import (
    NotificationConfig,
    resolve_discord_webhook,
    resolve_slack_webhook,
)
from ai_job_crawler.models import JobWithFitment


class _NotificationStore(Protocol):
    def mark_notified(self, job_ids: list[int]) -> None: ...


@dataclass
class NotificationResult:
    """Summary returned after a webhook notification attempt or dry run."""

    eligible_count: int = 0
    sent_channels: list[str] = field(default_factory=list)
    dry_run: bool = False
    payloads: dict[str, dict[str, Any]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    notified_job_ids: list[int] = field(default_factory=list)


def _escape_slack_mrkdwn(text: str, *, escape_pipe: bool = False) -> str:
    """Escape Slack mrkdwn control characters (&, <, >, and optionally |)."""
    escaped = str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if escape_pipe:
        escaped = escaped.replace("|", "&#124;")
    return escaped


def build_slack_payload(items: list[JobWithFitment]) -> dict[str, Any]:
    """Build a Slack Block Kit message payload for high-fit matched roles."""
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"AI Job Crawler: {len(items)} New High-Fit Role(s)",
            },
        }
    ]
    for item in items:
        fit = item.fitment
        grade = fit.grade.value if fit else "—"
        score = f"{fit.final_score:.1f}" if fit else "—"
        skills = ", ".join(m.skill for m in fit.matched_skills[:5]) if fit else ""
        safe_title = _escape_slack_mrkdwn(item.job.title, escape_pipe=True)
        safe_company = _escape_slack_mrkdwn(item.job.company)
        safe_location = _escape_slack_mrkdwn(item.job.location)
        raw_url = (item.job.canonical_url or "").strip()
        if raw_url.lower().startswith(("http://", "https://")):
            safe_url = _escape_slack_mrkdwn(raw_url, escape_pipe=True)
            title_part = f"*<{safe_url}|{safe_title}>*"
        else:
            title_part = f"*{safe_title}*"
        text = (
            f"{title_part} — *{safe_company}*\n"
            f"Grade `{grade}` ({score}/100) · {item.job.work_mode.value.title()}"
            f"{f' · {safe_location}' if safe_location else ''}"
        )
        if skills:
            text += f"\nMatched: _{_escape_slack_mrkdwn(skills)}_"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": text}})

    return {
        "text": f"AI Job Crawler found {len(items)} new matched role(s).",
        "blocks": blocks,
    }


def build_discord_payload(items: list[JobWithFitment]) -> dict[str, Any]:
    """Build a Discord Embeds webhook payload (max 10 embeds per Discord API limit)."""
    grade_colours = {"A": 0x22C55E, "B": 0x38BDF8, "C": 0xF59E0B, "D": 0xEF4444}
    embeds: list[dict[str, Any]] = []
    for item in items[:10]:
        fit = item.fitment
        grade = fit.grade.value if fit else "C"
        score = f"{fit.final_score:.1f}/100" if fit else "Unscored"
        fields: list[dict[str, Any]] = [
            {"name": "Fitment", "value": f"Grade {grade} ({score})", "inline": True},
            {"name": "Work Mode", "value": item.job.work_mode.value.title(), "inline": True},
        ]
        if item.job.location:
            fields.append({"name": "Location", "value": item.job.location[:100], "inline": True})
        if fit and fit.matched_skills:
            fields.append(
                {
                    "name": "Matched Skills",
                    "value": ", ".join(m.skill for m in fit.matched_skills[:6]),
                    "inline": False,
                }
            )
        embeds.append(
            {
                "title": f"{item.job.title} — {item.job.company}"[:250],
                "url": item.job.canonical_url,
                "description": (fit.summary if fit else "")[:500],
                "color": grade_colours.get(grade, 0x38BDF8),
                "fields": fields,
            }
        )
    return {
        "content": f"**AI Job Crawler** — {len(items)} new high-fit role(s)",
        "embeds": embeds,
    }


async def send_notifications(
    items: list[JobWithFitment],
    config: NotificationConfig,
    repo: _NotificationStore | None = None,
    *,
    dry_run: bool = False,
    timeout_seconds: float = 15.0,
) -> NotificationResult:
    """Deliver Slack/Discord webhook alerts for ``items`` and mark notified IDs in SQLite."""
    selected = items[: config.max_items]
    result = NotificationResult(eligible_count=len(selected), dry_run=dry_run)
    if not selected:
        return result

    slack_url = resolve_slack_webhook(config)
    discord_url = resolve_discord_webhook(config)

    slack_payload = build_slack_payload(selected)
    discord_payload = build_discord_payload(selected)

    if dry_run:
        if slack_url or not discord_url:
            result.payloads["slack"] = slack_payload
        if discord_url or not slack_url:
            result.payloads["discord"] = discord_payload
        return result

    if not slack_url and not discord_url:
        result.errors.append(
            f"No webhook URL configured (set {config.slack_webhook_env} or "
            f"{config.discord_webhook_env})."
        )
        return result

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds)) as client:
        if slack_url:
            result.payloads["slack"] = slack_payload
            try:
                resp = await client.post(slack_url, json=slack_payload)
                resp.raise_for_status()
                result.sent_channels.append("slack")
            except Exception as exc:
                result.errors.append(f"Slack webhook failed: {exc}")

        if discord_url:
            result.payloads["discord"] = discord_payload
            try:
                resp = await client.post(discord_url, json=discord_payload)
                resp.raise_for_status()
                result.sent_channels.append("discord")
            except Exception as exc:
                result.errors.append(f"Discord webhook failed: {exc}")

    if result.sent_channels:
        ids = [item.job.id for item in selected if item.job.id is not None]
        result.notified_job_ids = ids
        if repo is not None and ids:
            repo.mark_notified(ids)

    return result
