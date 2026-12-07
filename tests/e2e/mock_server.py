"""Offline thread-safe local mock HTTP server for opaque-box E2E tests.

Serves all 12 crawler source types (prefix-flexible & canonical routes),
compliance/anti-bot/security endpoints, 4 LLM provider wire protocols + faults,
and Slack/Discord webhooks on an ephemeral 127.0.0.1 port.
"""

from __future__ import annotations

import copy
import datetime
import http.server
import importlib
import json
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO
from pathlib import Path
from typing import Any

_E2E_DIR = Path(__file__).resolve().parent


def _load_fixtures() -> Any:
    """Import sibling fixtures package safely under any pytest --import-mode."""
    dir_str = str(_E2E_DIR)
    if dir_str not in sys.path:
        sys.path.insert(0, dir_str)
    return importlib.import_module("fixtures")


def _normalize_etag(tag: str) -> str:
    cleaned = tag.strip()
    if cleaned.startswith("W/") or cleaned.startswith("w/"):
        cleaned = cleaned[2:].strip()
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        cleaned = cleaned[1:-1]
    return cleaned


def _etag_matches(if_none_match: str | None, current_etag: str) -> bool:
    if not if_none_match:
        return False
    target = _normalize_etag(current_etag)
    for part in if_none_match.split(","):
        token = part.strip()
        if token == "*":
            return True
        if _normalize_etag(token) == target:
            return True
    return False


_GH_LIST_RE = re.compile(r"^/(?:greenhouse/)?(?:v1/boards|boards)/([^/]+)/jobs$")
_GH_SHORT_LIST_RE = re.compile(r"^/greenhouse/([^/]+)/jobs$")
_GH_DETAIL_RE = re.compile(r"^/(?:greenhouse/)?(?:v1/boards|boards)/([^/]+)/jobs/(\d+)$")
_GH_SHORT_DETAIL_RE = re.compile(r"^/greenhouse/([^/]+)/jobs/(\d+)$")

_LEVER_RE = re.compile(r"^/(?:lever/)?(?:v0/postings|postings)/([^/]+)$")
_LEVER_SHORT_RE = re.compile(r"^/lever/([^/]+)$")

_ASHBY_RE = re.compile(r"^/(?:ashby/)?(?:posting-api/job-board|job-board)/([^/]+)$")
_ASHBY_SHORT_RE = re.compile(r"^/ashby/([^/]+)$")

_WORKABLE_RE = re.compile(r"^/(?:workable/)?(?:api/v1/widget/accounts|widget/accounts)/([^/]+)$")
_WORKABLE_SHORT_RE = re.compile(r"^/workable/([^/]+)$")

_SR_LIST_RE = re.compile(r"^/(?:smartrecruiters/)?(?:v1/companies|companies)/([^/]+)/postings$")
_SR_SHORT_LIST_RE = re.compile(r"^/smartrecruiters/([^/]+)/postings$")
_SR_DETAIL_RE = re.compile(
    r"^/(?:smartrecruiters/)?(?:v1/companies|companies)/([^/]+)/postings/([^/]+)$"
)
_SR_SHORT_DETAIL_RE = re.compile(r"^/smartrecruiters/([^/]+)/postings/([^/]+)$")

_HN_ITEM_RE = re.compile(r"^/(?:hn/)?(?:api/v1/)?items/(\d+)$")
_GEMINI_RE = re.compile(r"^/(?:llm/gemini/)?(?:v1beta/|v1/)?models/([^/]+):generateContent$")


class MockE2EServer:
    """Thread-safe ephemeral-port ThreadingHTTPServer for offline E2E suites."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fixtures = _load_fixtures()
        self._httpd: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port: int = 0

        self._requests: list[dict[str, Any]] = []
        self._llm_requests: list[dict[str, Any]] = []
        self._webhook_payloads: list[dict[str, Any]] = []
        self._robots_txt: str = self._fixtures.default_robots_txt()
        self._etags: dict[str, str] = {}
        self._gh_variants: dict[str, str] = {}
        self._route_overrides: dict[str, tuple[int, bytes, dict[str, str]]] = {}
        self._retry_429_count: int = 0
        self._arbeitnow_remaining: int = 49
        self._llm_score_override: float | None = None
        self._llm_score_queue: list[float] = []

    @property
    def port(self) -> int:
        return self._port

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    @property
    def requests(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._requests)

    @property
    def llm_requests(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._llm_requests)

    @property
    def webhook_payloads(self) -> list[dict[str, Any]]:
        with self._lock:
            return copy.deepcopy(self._webhook_payloads)

    def reset_state(self) -> None:
        """Reset request logs, counters, variants, ETags, overrides, and robots.txt."""
        with self._lock:
            self._requests.clear()
            self._llm_requests.clear()
            self._webhook_payloads.clear()
            self._robots_txt = self._fixtures.default_robots_txt()
            self._etags.clear()
            self._gh_variants.clear()
            self._route_overrides.clear()
            self._retry_429_count = 0
            self._arbeitnow_remaining = 49
            self._llm_score_override = None
            self._llm_score_queue.clear()

    def set_robots_txt(self, text: str) -> None:
        with self._lock:
            self._robots_txt = text

    def set_etag(self, slug: str, etag: str) -> None:
        with self._lock:
            self._etags[slug] = etag

    def set_greenhouse_variant(self, slug: str, variant: str) -> None:
        with self._lock:
            self._gh_variants[slug] = variant
            self._etags[slug] = f'"gh-{slug}-{variant}"'

    def set_llm_score(self, score: float | list[float] | None) -> None:
        """Override mock LLM score (single float or sequential list for multi-job runs)."""
        with self._lock:
            if isinstance(score, list):
                self._llm_score_queue = [float(s) for s in score]
                self._llm_score_override = None
            elif score is None:
                self._llm_score_queue.clear()
                self._llm_score_override = None
            else:
                self._llm_score_queue.clear()
                self._llm_score_override = float(score)

    def set_route_override(
        self,
        path: str,
        status: int,
        body: bytes | str,
        headers: dict[str, str] | None = None,
    ) -> None:
        norm = path.rstrip("/") or "/"
        body_bytes = body.encode("utf-8") if isinstance(body, str) else body
        with self._lock:
            self._route_overrides[norm] = (status, body_bytes, dict(headers or {}))

    def _next_llm_score(self, default: float) -> float:
        with self._lock:
            if self._llm_score_queue:
                return self._llm_score_queue.pop(0)
            if self._llm_score_override is not None:
                return self._llm_score_override
            return default

    def _record_request(
        self,
        method: str,
        norm_path: str,
        raw_path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
        status_code: int,
    ) -> None:
        with self._lock:
            self._requests.append(
                {
                    "method": method,
                    "path": norm_path,
                    "raw_path": raw_path,
                    "query": query,
                    "headers": headers,
                    "status_code": status_code,
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                }
            )

    def _record_llm_request(
        self,
        provider: str,
        path: str,
        headers: dict[str, str],
        raw_body: str,
        json_body: Any,
    ) -> None:
        with self._lock:
            self._llm_requests.append(
                {
                    "provider": provider,
                    "path": path,
                    "headers": headers,
                    "raw_body": raw_body,
                    "json_body": json_body,
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                }
            )

    def _record_webhook(
        self,
        target: str,
        path: str,
        headers: dict[str, str],
        payload: Any,
        raw_body: str,
        status_code: int,
    ) -> None:
        with self._lock:
            self._webhook_payloads.append(
                {
                    "target": target,
                    "path": path,
                    "headers": headers,
                    "payload": payload,
                    "raw_body": raw_body,
                    "status_code": status_code,
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                }
            )

    def start(self) -> MockE2EServer:
        if self._httpd is not None:
            return self
        server_ref = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send(
                self,
                status: int,
                body: bytes = b"",
                content_type: str = "application/json; charset=utf-8",
                extra_headers: dict[str, str] | None = None,
                head_only: bool = False,
            ) -> None:
                self.send_response(status)
                hdrs = dict(extra_headers or {})
                if status not in (204, 304):
                    if content_type and "Content-Type" not in hdrs:
                        hdrs["Content-Type"] = content_type
                    hdrs.setdefault("Content-Length", str(len(body)))
                for k, v in hdrs.items():
                    self.send_header(k, v)
                self.end_headers()
                if not head_only and status not in (204, 304) and body:
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        return

            def _stream_oversized(self, with_content_length: bool) -> None:
                total_bytes = 5_767_168  # 5.5 MiB (> 5_242_880 cap)
                chunk = b"<div>" + (b"A" * 65_525) + b"</div>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                if with_content_length:
                    self.send_header("Content-Length", str(total_bytes))
                self.end_headers()
                sent = 0
                try:
                    while sent < total_bytes:
                        remaining = total_bytes - sent
                        piece = chunk if remaining >= len(chunk) else chunk[:remaining]
                        self.wfile.write(piece)
                        self.wfile.flush()
                        sent += len(piece)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return

            def do_HEAD(self) -> None:  # noqa: N802
                self._handle_get(head_only=True)

            def do_GET(self) -> None:  # noqa: N802
                self._handle_get(head_only=False)

            def _handle_get(self, head_only: bool) -> None:
                parts = urllib.parse.urlsplit(self.path)
                norm_path = parts.path.rstrip("/") or "/"
                query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
                req_headers = {k.lower(): v for k, v in self.headers.items()}
                method = "HEAD" if head_only else "GET"

                with server_ref._lock:
                    override = server_ref._route_overrides.get(norm_path)
                if override is not None:
                    status, body, hdrs = override
                    server_ref._record_request(
                        method, norm_path, self.path, query, req_headers, status
                    )
                    self._send(
                        status,
                        body=body,
                        content_type=hdrs.get("Content-Type", "application/json; charset=utf-8"),
                        extra_headers=hdrs,
                        head_only=head_only,
                    )
                    return

                if norm_path == "/oversized":
                    server_ref._record_request(
                        method, norm_path, self.path, query, req_headers, 200
                    )
                    if head_only:
                        self._send(
                            200,
                            body=b"",
                            content_type="text/html; charset=utf-8",
                            extra_headers={"Content-Length": "5767168"},
                            head_only=True,
                        )
                    else:
                        self._stream_oversized(with_content_length=True)
                    return

                if norm_path == "/oversized-chunked":
                    server_ref._record_request(
                        method, norm_path, self.path, query, req_headers, 200
                    )
                    if head_only:
                        self._send(
                            200,
                            body=b"",
                            content_type="text/html; charset=utf-8",
                            head_only=True,
                        )
                    else:
                        self._stream_oversized(with_content_length=False)
                    return

                status, ctype, body, extra = server_ref._dispatch_get(norm_path, query, req_headers)
                server_ref._record_request(method, norm_path, self.path, query, req_headers, status)
                self._send(
                    status,
                    body=body,
                    content_type=ctype,
                    extra_headers=extra,
                    head_only=head_only,
                )

            def do_POST(self) -> None:  # noqa: N802
                parts = urllib.parse.urlsplit(self.path)
                norm_path = parts.path.rstrip("/") or "/"
                query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
                req_headers = {k.lower(): v for k, v in self.headers.items()}
                content_length = int(req_headers.get("content-length", "0") or "0")
                raw_bytes = self.rfile.read(content_length) if content_length > 0 else b""
                raw_body = raw_bytes.decode("utf-8", errors="replace")

                with server_ref._lock:
                    override = server_ref._route_overrides.get(norm_path)
                if override is not None:
                    status, body, hdrs = override
                    server_ref._record_request(
                        "POST", norm_path, self.path, query, req_headers, status
                    )
                    self._send(
                        status,
                        body=body,
                        content_type=hdrs.get("Content-Type", "application/json; charset=utf-8"),
                        extra_headers=hdrs,
                    )
                    return

                status, ctype, body, extra = server_ref._dispatch_post(
                    norm_path, query, req_headers, raw_body
                )
                server_ref._record_request("POST", norm_path, self.path, query, req_headers, status)
                self._send(status, body=body, content_type=ctype, extra_headers=extra)

        class _Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._httpd = _Server(("127.0.0.1", 0), _Handler)
        self._port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
            name=f"mock-e2e-server-{self._port}",
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def __enter__(self) -> MockE2EServer:
        return self.start()

    def __exit__(self, *_: Any) -> None:
        self.stop()

    def _json_resp(
        self,
        payload: Any,
        status: int = 200,
        extra: dict[str, str] | None = None,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        return (
            status,
            "application/json; charset=utf-8",
            json.dumps(payload).encode("utf-8"),
            dict(extra or {}),
        )

    def _text_resp(
        self,
        text: str,
        content_type: str,
        status: int = 200,
        extra: dict[str, str] | None = None,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        return status, content_type, text.encode("utf-8"), dict(extra or {})

    def _dispatch_get(
        self,
        norm_path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
    ) -> tuple[int, str, bytes, dict[str, str]]:
        fx = self._fixtures
        base = self.base_url

        # 1. Compliance, robots.txt & anti-bot endpoints
        if norm_path == "/robots.txt":
            with self._lock:
                robots = self._robots_txt
            return self._text_resp(robots, "text/plain; charset=utf-8")
        if norm_path == "/disallowed/jobs.html":
            return self._text_resp(fx.build_disallowed_jobs_html(base), "text/html; charset=utf-8")
        if norm_path == "/blocked/403":
            return self._text_resp(fx.BLOCKED_403_HTML, "text/html; charset=utf-8", status=403)
        if norm_path == "/blocked/429":
            return self._text_resp(
                fx.BLOCKED_429_BODY,
                "text/plain; charset=utf-8",
                status=429,
                extra={"Retry-After": "1"},
            )
        if norm_path == "/blocked/429-then-200":
            with self._lock:
                self._retry_429_count += 1
                attempt = self._retry_429_count
            if attempt == 1:
                return self._text_resp(
                    fx.BLOCKED_429_BODY,
                    "text/plain; charset=utf-8",
                    status=429,
                    extra={"Retry-After": "0"},
                )
            return self._text_resp(
                fx.build_generic_jsonld_html(base, path="/blocked/429-then-200"),
                "text/html; charset=utf-8",
            )
        if norm_path == "/blocked/cloudflare":
            return self._text_resp(
                fx.BLOCKED_CLOUDFLARE_HTML,
                "text/html; charset=utf-8",
                status=403,
                extra={"cf-mitigated": "challenge", "Server": "cloudflare"},
            )
        if norm_path == "/blocked/captcha":
            return self._text_resp(fx.BLOCKED_CAPTCHA_HTML, "text/html; charset=utf-8", status=200)
        if norm_path == "/blocked/login-wall":
            return (
                302,
                "text/html; charset=utf-8",
                b"",
                {"Location": f"{base}/authwall/signin"},
            )
        if norm_path == "/authwall/signin":
            return self._text_resp(fx.AUTHWALL_SIGNIN_HTML, "text/html; charset=utf-8", status=200)

        # 2. Greenhouse (detail first, then list)
        gh_det = _GH_DETAIL_RE.match(norm_path) or _GH_SHORT_DETAIL_RE.match(norm_path)
        if gh_det:
            slug, job_id_str = gh_det.group(1), gh_det.group(2)
            with self._lock:
                variant = self._gh_variants.get(slug, "v1")
            jobs = fx.build_greenhouse_jobs(base, slug, variant=variant, include_content=True)
            if jobs is None:
                return self._json_resp({"status": 404, "error": "Board not found"}, status=404)
            for job in jobs:
                if str(job["id"]) == job_id_str:
                    return self._json_resp(job)
            return self._json_resp({"status": 404, "error": "Job not found"}, status=404)

        gh_list = _GH_LIST_RE.match(norm_path) or _GH_SHORT_LIST_RE.match(norm_path)
        if gh_list:
            slug = gh_list.group(1)
            with self._lock:
                variant = self._gh_variants.get(slug, "v1")
                etag = self._etags.get(slug, f'"gh-{slug}-{variant}"')
            jobs_check = fx.build_greenhouse_jobs(
                base, slug, variant=variant, include_content=False
            )
            if jobs_check is None:
                return self._json_resp({"status": 404, "error": "Board not found"}, status=404)
            if _etag_matches(headers.get("if-none-match"), etag):
                return (
                    304,
                    "",
                    b"",
                    {"ETag": etag, "Cache-Control": "max-age=0, private, must-revalidate"},
                )
            content_flag = (query.get("content", ["false"])[0]).lower() in ("true", "1", "yes")
            jobs = fx.build_greenhouse_jobs(
                base, slug, variant=variant, include_content=content_flag
            )
            return self._json_resp(
                {"jobs": jobs, "meta": {"total": len(jobs or [])}},
                extra={"ETag": etag, "Cache-Control": "max-age=0, private, must-revalidate"},
            )

        # 3. Lever
        lever_m = _LEVER_RE.match(norm_path) or _LEVER_SHORT_RE.match(norm_path)
        if lever_m:
            slug = lever_m.group(1)
            postings = fx.build_lever_postings(base, slug)
            if postings is None:
                return self._json_resp({"ok": False, "error": "Document not found"}, status=404)
            skip = int((query.get("skip", ["0"])[0]) or "0")
            limit_raw = query.get("limit", [None])[0]
            limit = int(limit_raw) if limit_raw else len(postings)
            sliced = postings[skip : skip + limit]
            return self._json_resp(sliced, extra={"ETag": f'"lever-{slug}-v1"'})

        # 4. Ashby
        ashby_m = _ASHBY_RE.match(norm_path) or _ASHBY_SHORT_RE.match(norm_path)
        if ashby_m:
            slug = ashby_m.group(1)
            inc_comp = (query.get("includeCompensation", ["true"])[0]).lower() != "false"
            board = fx.build_ashby_board(base, slug, include_compensation=inc_comp)
            if board is None:
                return self._json_resp({"error": "Job board not found"}, status=404)
            return self._json_resp(board)

        # 5. Workable
        work_m = _WORKABLE_RE.match(norm_path) or _WORKABLE_SHORT_RE.match(norm_path)
        if work_m:
            slug = work_m.group(1)
            details = (query.get("details", ["true"])[0]).lower() != "false"
            board = fx.build_workable_board(base, slug, details=details)
            if board is None:
                return self._json_resp({"error": "Account not found"}, status=404)
            return self._json_resp(board)

        # 6. SmartRecruiters (detail first, then list)
        sr_det = _SR_DETAIL_RE.match(norm_path) or _SR_SHORT_DETAIL_RE.match(norm_path)
        if sr_det:
            slug, pid = sr_det.group(1), sr_det.group(2)
            postings = fx.build_smartrecruiters_postings(base, slug)
            if postings is None:
                return self._json_resp({"error": "Company not found"}, status=404)
            for item in postings:
                if str(item["id"]) == pid:
                    return self._json_resp(item)
            return self._json_resp({"error": "Posting not found"}, status=404)

        sr_list = _SR_LIST_RE.match(norm_path) or _SR_SHORT_LIST_RE.match(norm_path)
        if sr_list:
            slug = sr_list.group(1)
            postings = fx.build_smartrecruiters_postings(base, slug)
            if postings is None:
                return self._json_resp({"error": "Company not found"}, status=404)
            offset = int((query.get("offset", ["0"])[0]) or "0")
            limit = int((query.get("limit", ["100"])[0]) or "100")
            summary_items = [
                {k: v for k, v in item.items() if k != "jobAd"}
                for item in postings[offset : offset + limit]
            ]
            return self._json_resp(
                {
                    "offset": offset,
                    "limit": limit,
                    "totalFound": len(postings),
                    "content": summary_items,
                }
            )

        # 7. Himalayas
        if norm_path in ("/himalayas/jobs/api", "/himalayas/api", "/himalayas", "/jobs/api"):
            all_jobs = fx.build_himalayas_jobs(base)
            cursor = query.get("cursor", [None])[0]
            offset_raw = query.get("offset", [None])[0]
            limit_raw = query.get("limit", [None])[0]
            if cursor == "p2":
                sliced = all_jobs[2:]
                next_cursor: str | None = None
                offset = 2
                limit = 2
            elif offset_raw is not None:
                offset = int(offset_raw or "0")
                limit = min(int(limit_raw or "2"), 2)
                sliced = all_jobs[offset : offset + limit]
                next_cursor = "p2" if (offset + len(sliced) < len(all_jobs)) else None
            else:
                offset = 0
                limit = min(int(limit_raw or "2"), 2)
                sliced = all_jobs[:limit]
                next_cursor = "p2" if limit < len(all_jobs) else None
            return self._json_resp(
                {
                    "totalCount": len(all_jobs),
                    "offset": offset,
                    "limit": limit,
                    "nextCursor": next_cursor,
                    "jobs": sliced,
                }
            )

        # 8. Jobicy
        if norm_path in (
            "/jobicy/api/jobs",
            "/jobicy/api/v2/remote-jobs",
            "/jobicy/remote-jobs",
            "/jobicy",
            "/api/jobs",
            "/api/v2/remote-jobs",
        ):
            return self._json_resp(fx.build_jobicy_response(base))

        # 9. HN Algolia
        if norm_path in (
            "/hn/api/v1/search_by_date",
            "/hn/api/v1/search",
            "/hn/search_by_date",
            "/hn/search",
            "/api/v1/search_by_date",
            "/api/v1/search",
        ):
            tags_param = ",".join(query.get("tags", []))
            if "comment" in tags_param:
                return self._json_resp(fx.build_hn_comment_search(base))
            return self._json_resp(fx.build_hn_story_search())

        hn_item = _HN_ITEM_RE.match(norm_path)
        if hn_item:
            if hn_item.group(1) == "50716606":
                return self._json_resp(fx.build_hn_story_item(base))
            return self._json_resp({"error": "Item not found"}, status=404)

        # 10. RemoteOK
        if norm_path in ("/remoteok/api", "/remoteok"):
            return self._json_resp(fx.build_remoteok_response(base))

        # 11. Arbeitnow
        if norm_path in (
            "/arbeitnow/api/job-board-api",
            "/arbeitnow/job-board-api",
            "/arbeitnow",
            "/api/job-board-api",
        ):
            page = int((query.get("page", ["1"])[0]) or "1")
            with self._lock:
                rem = self._arbeitnow_remaining
                self._arbeitnow_remaining = max(0, rem - 1)
            return self._json_resp(
                fx.build_arbeitnow_page(base, page=page),
                extra={
                    "X-RateLimit-Limit": "50",
                    "X-RateLimit-Remaining": str(rem),
                },
            )

        # 12. RSS / Atom / XXE
        if norm_path == "/rss/valid.xml":
            return self._text_resp(
                fx.build_rss_valid_xml(base), "application/rss+xml; charset=utf-8"
            )
        if norm_path == "/rss/atom.xml":
            return self._text_resp(
                fx.build_rss_atom_xml(base), "application/atom+xml; charset=utf-8"
            )
        if norm_path == "/rss/dedup.xml":
            return self._text_resp(
                fx.build_rss_dedup_xml(base), "application/rss+xml; charset=utf-8"
            )
        if norm_path == "/rss/url-variants.xml":
            return self._text_resp(
                fx.build_rss_url_variants_xml(base), "application/rss+xml; charset=utf-8"
            )
        if norm_path == "/rss/xxe.xml":
            return self._text_resp(fx.build_rss_xxe_xml(base), "application/xml; charset=utf-8")
        if norm_path == "/rss/billion-laughs.xml":
            return self._text_resp(
                fx.build_rss_billion_laughs_xml(base), "application/xml; charset=utf-8"
            )
        if norm_path == "/rss/malformed.xml":
            return self._text_resp(fx.build_rss_malformed_xml(), "application/xml; charset=utf-8")

        # 13. Generic Career Pages & JS Board
        if norm_path == "/generic/jsonld.html":
            return self._text_resp(fx.build_generic_jsonld_html(base), "text/html; charset=utf-8")
        if norm_path == "/generic/semantic.html":
            return self._text_resp(fx.build_generic_semantic_html(base), "text/html; charset=utf-8")
        if norm_path == "/generic/index.html":
            return self._text_resp(fx.build_generic_index_html(base), "text/html; charset=utf-8")
        if norm_path == "/generic/job-1.html":
            return self._text_resp(
                fx.build_generic_jsonld_html(
                    base,
                    path="/generic/job-1.html",
                    title="Staff AI Security Engineer (Depth-1)",
                    company="Beacon AI",
                    job_id="beacon-job-1",
                ),
                "text/html; charset=utf-8",
            )
        if norm_path == "/generic/job-2.html":
            return self._text_resp(
                fx.build_generic_jsonld_html(
                    base,
                    path="/generic/job-2.html",
                    title="Senior Cloud Security Architect (Depth-1)",
                    company="Beacon AI",
                    job_id="beacon-job-2",
                ),
                "text/html; charset=utf-8",
            )
        if norm_path == "/generic/about.html":
            return self._text_resp(fx.build_generic_about_html(), "text/html; charset=utf-8")
        if norm_path == "/generic/ats-upgrade.html":
            return self._text_resp(
                fx.build_generic_ats_upgrade_html(base, local_only=False),
                "text/html; charset=utf-8",
            )
        if norm_path == "/generic/ats-upgrade-local.html":
            return self._text_resp(
                fx.build_generic_ats_upgrade_html(base, local_only=True),
                "text/html; charset=utf-8",
            )
        if norm_path == "/generic/js-board.html":
            return self._text_resp(fx.build_generic_js_board_html(base), "text/html; charset=utf-8")
        if norm_path == "/generic/dup-content.html":
            return self._text_resp(
                fx.build_generic_dup_content_html(base), "text/html; charset=utf-8"
            )
        if norm_path == "/generic/missing-fields.html":
            return self._text_resp(
                fx.build_generic_missing_fields_html(base), "text/html; charset=utf-8"
            )
        if norm_path == "/generic/prompt-injection.html":
            return self._text_resp(
                fx.build_generic_prompt_injection_html(base), "text/html; charset=utf-8"
            )

        return self._json_resp({"error": f"Not found: {norm_path}"}, status=404)

    def _dispatch_post(
        self,
        norm_path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
        raw_body: str,
    ) -> tuple[int, str, bytes, dict[str, str]]:
        fx = self._fixtures
        parsed_json: Any = None
        valid_json = False
        try:
            parsed_json = json.loads(raw_body) if raw_body.strip() else None
            valid_json = isinstance(parsed_json, dict)
        except json.JSONDecodeError:
            parsed_json = None
            valid_json = False

        # Webhooks
        if norm_path == "/webhooks/slack":
            status, ctype, body = fx.build_slack_webhook_response(valid_json)
            self._record_webhook("slack", norm_path, headers, parsed_json, raw_body, status)
            return status, ctype, body, {}

        if norm_path == "/webhooks/discord":
            wait = (query.get("wait", ["false"])[0]).lower() == "true"
            status, ctype, body = fx.build_discord_webhook_response(valid_json, wait=wait)
            self._record_webhook("discord", norm_path, headers, parsed_json, raw_body, status)
            return status, ctype, body, {}

        if norm_path == "/webhooks/fail":
            self._record_webhook("fail", norm_path, headers, parsed_json, raw_body, 500)
            return self._json_resp({"error": "simulated webhook failure"}, status=500)

        req_model = parsed_json.get("model", "") if isinstance(parsed_json, dict) else ""

        # LLM fault endpoints
        if norm_path in ("/llm/error/v1/chat/completions", "/llm/error/chat/completions"):
            self._record_llm_request("error", norm_path, headers, raw_body, parsed_json)
            return self._json_resp(fx.build_llm_error_payload(), status=500)

        if norm_path in (
            "/llm/malformed/v1/chat/completions",
            "/llm/malformed/chat/completions",
        ):
            self._record_llm_request("malformed", norm_path, headers, raw_body, parsed_json)
            return self._json_resp(
                fx.build_openai_response(req_model, fx.build_malformed_inner_text())
            )
        if norm_path in ("/llm/malformed/v1/messages", "/llm/malformed/messages"):
            self._record_llm_request("malformed", norm_path, headers, raw_body, parsed_json)
            return self._json_resp(
                fx.build_anthropic_response(req_model, fx.build_malformed_inner_text())
            )
        if norm_path == "/llm/malformed/api/chat":
            self._record_llm_request("malformed", norm_path, headers, raw_body, parsed_json)
            return self._json_resp(
                fx.build_ollama_native_response(req_model, fx.build_malformed_inner_text())
            )

        if norm_path in (
            "/llm/out-of-range/v1/chat/completions",
            "/llm/out-of-range/chat/completions",
        ):
            self._record_llm_request("out-of-range", norm_path, headers, raw_body, parsed_json)
            inner = fx.build_llm_inner_json(llm_score=999.0)
            return self._json_resp(fx.build_openai_response(req_model, inner))

        if norm_path in (
            "/llm/out-of-range-low/v1/chat/completions",
            "/llm/out-of-range-low/chat/completions",
        ):
            self._record_llm_request("out-of-range-low", norm_path, headers, raw_body, parsed_json)
            inner = fx.build_llm_inner_json(llm_score=-50.0)
            return self._json_resp(fx.build_openai_response(req_model, inner))

        if norm_path in (
            "/llm/injection-check/v1/chat/completions",
            "/llm/injection-check/chat/completions",
        ):
            self._record_llm_request("injection-check", norm_path, headers, raw_body, parsed_json)
            score = self._next_llm_score(75.0)
            inner = fx.build_llm_inner_json(llm_score=score)
            return self._json_resp(fx.build_openai_response(req_model, inner))

        # LLM provider endpoints
        if norm_path in (
            "/llm/openai/v1/chat/completions",
            "/llm/openai/chat/completions",
            "/v1/chat/completions",
        ):
            self._record_llm_request("openai", norm_path, headers, raw_body, parsed_json)
            score = self._next_llm_score(88.5)
            inner = fx.build_llm_inner_json(llm_score=score)
            return self._json_resp(fx.build_openai_response(req_model, inner))

        if norm_path in (
            "/llm/anthropic/v1/messages",
            "/llm/anthropic/messages",
            "/v1/messages",
        ):
            self._record_llm_request("anthropic", norm_path, headers, raw_body, parsed_json)
            score = self._next_llm_score(86.0)
            inner = fx.build_llm_inner_json(llm_score=score)
            return self._json_resp(fx.build_anthropic_response(req_model, inner))

        if _GEMINI_RE.match(norm_path):
            self._record_llm_request("gemini", norm_path, headers, raw_body, parsed_json)
            score = self._next_llm_score(84.0)
            inner = fx.build_llm_inner_json(llm_score=score)
            return self._json_resp(fx.build_gemini_response(inner))

        if norm_path in (
            "/llm/ollama/v1/chat/completions",
            "/llm/ollama/chat/completions",
        ):
            self._record_llm_request("ollama", norm_path, headers, raw_body, parsed_json)
            score = self._next_llm_score(82.0)
            inner = fx.build_llm_inner_json(llm_score=score)
            return self._json_resp(fx.build_openai_response(req_model or "llama3.1", inner))

        if norm_path in ("/llm/ollama/api/chat", "/api/chat"):
            self._record_llm_request("ollama", norm_path, headers, raw_body, parsed_json)
            score = self._next_llm_score(82.0)
            inner = fx.build_llm_inner_json(llm_score=score)
            return self._json_resp(fx.build_ollama_native_response(req_model, inner))

        return self._json_resp({"error": f"Unknown POST route: {norm_path}"}, status=404)


def _http_call(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    no_redirect: bool = False,
) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: Any, **kwargs: Any) -> Any:
            return None

    opener = (
        urllib.request.build_opener(_NoRedirect) if no_redirect else urllib.request.build_opener()
    )
    try:
        with opener.open(req, timeout=5.0) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _run_self_test() -> None:
    """Live offline self-test verifying all endpoints, fixtures, and clean shutdown."""
    fx = _load_fixtures()
    with MockE2EServer() as srv:
        base = srv.base_url
        assert base.startswith("http://127.0.0.1:")

        # 1. Greenhouse 2-phase + ETag 304
        st, hdrs, body = _http_call(f"{base}/greenhouse/v1/boards/anthropic/jobs")
        assert st == 200
        gh_data = json.loads(body)
        assert len(gh_data["jobs"]) == 4 and "content" not in gh_data["jobs"][0]
        etag = hdrs["etag"]
        st304, _, body304 = _http_call(
            f"{base}/greenhouse/v1/boards/anthropic/jobs",
            headers={"If-None-Match": etag},
        )
        assert st304 == 304 and body304 == b""
        st_det, _, body_det = _http_call(f"{base}/greenhouse/v1/boards/anthropic/jobs/5001001")
        assert st_det == 200 and "content" in json.loads(body_det)

        # 2. Lever pagination
        st, _, b1 = _http_call(f"{base}/lever/v0/postings/palantir?mode=json&limit=2&skip=0")
        st2, _, b2 = _http_call(f"{base}/lever/v0/postings/palantir?mode=json&limit=2&skip=2")
        assert st == 200 and len(json.loads(b1)) == 2
        assert st2 == 200 and len(json.loads(b2)) == 1

        # 3. Ashby, Workable, SmartRecruiters
        st, _, b = _http_call(f"{base}/ashby/posting-api/job-board/openai?includeCompensation=true")
        assert st == 200 and "compensation" in json.loads(b)["jobs"][0]
        st, _, b = _http_call(f"{base}/workable/api/v1/widget/accounts/huggingface?details=true")
        assert st == 200 and "description" in json.loads(b)["jobs"][0]
        st, _, b = _http_call(f"{base}/smartrecruiters/v1/companies/acme-sr/postings?limit=1")
        assert st == 200 and json.loads(b)["totalFound"] == 2
        st, _, b = _http_call(f"{base}/smartrecruiters/v1/companies/acme-sr/postings/744000010001")
        assert st == 200 and "jobAd" in json.loads(b)

        # 4. Aggregators (Himalayas, Jobicy, HN Algolia, RemoteOK, Arbeitnow)
        st, _, b = _http_call(f"{base}/himalayas/jobs/api")
        him1 = json.loads(b)
        assert st == 200 and him1["nextCursor"] == "p2" and len(him1["jobs"]) == 2
        st, _, b = _http_call(f"{base}/himalayas/jobs/api?cursor=p2")
        assert st == 200 and json.loads(b)["nextCursor"] is None
        st, _, b = _http_call(f"{base}/jobicy/api/v2/remote-jobs")
        assert st == 200 and len(json.loads(b)["jobs"]) == 2
        st, _, b = _http_call(f"{base}/hn/api/v1/search_by_date?query=who+is+hiring")
        assert st == 200 and json.loads(b)["hits"][0]["objectID"] == "50716606"
        st, _, b = _http_call(f"{base}/hn/api/v1/items/50716606")
        assert st == 200 and len(json.loads(b)["children"]) == 3
        st, _, b = _http_call(f"{base}/remoteok/api")
        rok = json.loads(b)
        assert st == 200 and "legal" in rok[0] and "id" not in rok[0] and len(rok) == 3
        st, hdrs, b = _http_call(f"{base}/arbeitnow/api/job-board-api?page=1")
        assert st == 200 and hdrs["x-ratelimit-limit"] == "50" and json.loads(b)["links"]["next"]

        # 5. RSS / Atom / XXE / Generic / JS board
        for path in (
            "/rss/valid.xml",
            "/rss/atom.xml",
            "/rss/dedup.xml",
            "/rss/xxe.xml",
            "/generic/jsonld.html",
            "/generic/semantic.html",
            "/generic/index.html",
            "/generic/job-1.html",
            "/generic/job-2.html",
            "/generic/ats-upgrade.html",
            "/generic/js-board.html",
            "/generic/dup-content.html",
            "/generic/prompt-injection.html",
        ):
            st, _, b = _http_call(f"{base}{path}")
            assert st == 200 and len(b) > 50, f"Failed on {path}"

        # 6. Compliance, anti-bot & oversized
        st, _, b = _http_call(f"{base}/robots.txt")
        assert st == 200 and b"Disallow: /disallowed/" in b
        assert _http_call(f"{base}/blocked/403")[0] == 403
        st, hdrs, _ = _http_call(f"{base}/blocked/429")
        assert st == 429 and hdrs["retry-after"] == "1"
        st, hdrs, b = _http_call(f"{base}/blocked/cloudflare")
        assert st == 403 and hdrs["cf-mitigated"] == "challenge" and b"cf-turnstile" in b
        st, _, b = _http_call(f"{base}/blocked/captcha")
        assert st == 200 and b"g-recaptcha" in b
        st, hdrs, _ = _http_call(f"{base}/blocked/login-wall", no_redirect=True)
        assert st == 302 and "/authwall/signin" in hdrs["location"]
        st, hdrs, b = _http_call(f"{base}/oversized")
        assert st == 200 and len(b) > 5_242_880

        # 7. All 4 LLM providers + faults
        llm_body = json.dumps({"model": "test-model", "messages": []}).encode("utf-8")
        for path in (
            "/llm/openai/v1/chat/completions",
            "/llm/anthropic/v1/messages",
            "/llm/gemini/v1beta/models/gemini-2.0-flash:generateContent",
            "/llm/ollama/v1/chat/completions",
            "/llm/ollama/api/chat",
            "/llm/malformed/v1/chat/completions",
            "/llm/out-of-range/v1/chat/completions",
            "/llm/injection-check/v1/chat/completions",
        ):
            st, _, b = _http_call(f"{base}{path}", method="POST", data=llm_body)
            assert st == 200, f"LLM route failed: {path}"
            json.loads(b)
        st, _, _ = _http_call(f"{base}/llm/error/v1/chat/completions", method="POST", data=llm_body)
        assert st == 500
        assert len(srv.llm_requests) == 9

        # 8. Webhooks
        wh_body = json.dumps({"text": "New match", "blocks": [], "embeds": []}).encode("utf-8")
        assert _http_call(f"{base}/webhooks/slack", method="POST", data=wh_body)[0] == 200
        assert _http_call(f"{base}/webhooks/discord", method="POST", data=wh_body)[0] == 204
        assert _http_call(f"{base}/webhooks/fail", method="POST", data=wh_body)[0] == 500
        assert len(srv.webhook_payloads) == 3

        # 9. Resume PDF & DOCX byte integrity
        pdf_bytes = fx.build_minimal_pdf()
        assert pdf_bytes.startswith(b"%PDF-1.4\n") and pdf_bytes.endswith(b"%%EOF\n")
        assert b"xref\n" in pdf_bytes and b"Staff AI Security Architect" in pdf_bytes

        docx_bytes = fx.build_minimal_docx()
        with zipfile.ZipFile(BytesIO(docx_bytes), "r") as zf:
            names = set(zf.namelist())
            assert {
                "[Content_Types].xml",
                "_rels/.rels",
                "word/_rels/document.xml.rels",
                "word/styles.xml",
                "word/document.xml",
            }.issubset(names)
            for xml_name in names:
                ET.fromstring(zf.read(xml_name))
            assert b"Staff AI Security Architect" in zf.read("word/document.xml")

    print(
        "SELF-TEST PASS: all 12 source endpoints, ETag 304, pagination, compliance/anti-bot, "
        ">5MB cap, 4 LLM providers + faults, Slack/Discord webhooks, and PDF/DOCX integrity OK."
    )


if __name__ == "__main__":
    _run_self_test()
