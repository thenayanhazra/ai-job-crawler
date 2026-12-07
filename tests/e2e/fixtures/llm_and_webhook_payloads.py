"""Offline mock LLM provider and Slack/Discord webhook payload builders."""

from __future__ import annotations

import json
from typing import Any


def build_llm_inner_json(
    llm_score: float = 88.5,
    rationale: str | None = None,
    talking_points: list[str] | None = None,
    resume_tailoring_tips: list[str] | None = None,
    red_flags: list[str] | None = None,
) -> str:
    """Build canonical inner LLMAnalysis JSON string returned inside provider envelopes."""
    payload = {
        "llm_score": llm_score,
        "rationale": rationale
        or (
            "Strong alignment across AI security architecture, Python, "
            "Kubernetes, and Staff+ leadership."
        ),
        "talking_points": talking_points
        if talking_points is not None
        else [
            "Highlight LLM threat modelling and agentic security guardrail architecture.",
            "Emphasise hands-on AWS, Kubernetes, and Terraform security engineering.",
        ],
        "resume_tailoring_tips": resume_tailoring_tips
        if resume_tailoring_tips is not None
        else [
            "Quantify risk-reduction outcomes from enterprise AI security assessments.",
            "Feature CISSP and CISM credentials prominently in the summary.",
        ],
        "red_flags": red_flags if red_flags is not None else [],
    }
    return json.dumps(payload)


def build_openai_response(model: str, content_text: str) -> dict[str, Any]:
    """Build an OpenAI / OpenAI-compatible Chat Completions envelope."""
    return {
        "id": "chatcmpl-mock-001",
        "object": "chat.completion",
        "created": 1764600000,
        "model": model or "gpt-4.1-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content_text},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 420,
            "completion_tokens": 110,
            "total_tokens": 530,
        },
    }


def build_anthropic_response(model: str, content_text: str) -> dict[str, Any]:
    """Build an Anthropic Messages API JSON envelope."""
    return {
        "id": "msg_mock_001",
        "type": "message",
        "role": "assistant",
        "model": model or "claude-3-5-sonnet-latest",
        "content": [{"type": "text", "text": content_text}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 400, "output_tokens": 105},
    }


def build_gemini_response(content_text: str) -> dict[str, Any]:
    """Build a Gemini generateContent JSON envelope."""
    return {
        "candidates": [
            {
                "content": {
                    "role": "model",
                    "parts": [{"text": content_text}],
                },
                "finishReason": "STOP",
                "index": 0,
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 390,
            "candidatesTokenCount": 98,
            "totalTokenCount": 488,
        },
    }


def build_ollama_native_response(model: str, content_text: str) -> dict[str, Any]:
    """Build an Ollama native /api/chat JSON envelope."""
    return {
        "model": model or "llama3.1",
        "created_at": "2026-12-06T15:00:00Z",
        "message": {"role": "assistant", "content": content_text},
        "done": True,
        "done_reason": "stop",
    }


def build_malformed_inner_text() -> str:
    """Return intentionally malformed non-JSON assistant text."""
    return "NOT VALID JSON {{{ truncated response from upstream model"


def build_llm_error_payload(message: str = "Simulated upstream LLM failure") -> dict[str, Any]:
    """Return HTTP 500 error JSON payload for LLM fault tests."""
    return {"error": {"message": message, "type": "server_error"}}


def build_slack_webhook_response(valid: bool) -> tuple[int, str, bytes]:
    """Return (status, content_type, body) matching Slack Incoming Webhook behaviour."""
    if valid:
        return 200, "text/plain; charset=utf-8", b"ok"
    return 400, "text/plain; charset=utf-8", b"invalid_payload"


def build_discord_webhook_response(
    valid: bool,
    wait: bool = False,
) -> tuple[int, str, bytes]:
    """Return (status, content_type, body) matching Discord Webhook behaviour."""
    if not valid:
        body = json.dumps({"message": "Invalid JSON", "code": 50035}).encode("utf-8")
        return 400, "application/json; charset=utf-8", body
    if wait:
        body = json.dumps({"id": "mock-discord-1"}).encode("utf-8")
        return 200, "application/json; charset=utf-8", body
    return 204, "", b""
