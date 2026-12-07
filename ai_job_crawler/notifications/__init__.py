"""Webhook notification delivery (Slack Block Kit and Discord Embeds)."""

from __future__ import annotations

from ai_job_crawler.notifications.webhooks import (
    NotificationResult,
    build_discord_payload,
    build_slack_payload,
    send_notifications,
)

__all__ = [
    "NotificationResult",
    "build_discord_payload",
    "build_slack_payload",
    "send_notifications",
]
