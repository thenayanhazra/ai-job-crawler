"""Polite async HTTP client with robots.txt, rate limiting, ETag caching, SSRF & size guards,
and strict anti-bot / CAPTCHA / login-wall circuit breaking.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from ai_job_crawler.config import CrawlPolicyConfig

_MAX_REDIRECTS: int = 5
_ROBOTS_TTL_SECONDS: float = 600.0

_CAPTCHA_BODY_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"g-recaptcha|recaptcha/api\.js", re.IGNORECASE),
    re.compile(r"h-captcha|hcaptcha\.com/1/api\.js", re.IGNORECASE),
    re.compile(r"cf-turnstile|challenges\.cloudflare\.com/turnstile", re.IGNORECASE),
    re.compile(r"cf-browser-verification|__cf_chl_opt|challenge-platform", re.IGNORECASE),
    re.compile(r"<title>\s*just a moment\.\.\.\s*</title>", re.IGNORECASE),
    re.compile(r"verify you are human|please complete the captcha|bot detection", re.IGNORECASE),
)

_LOGIN_URL_MARKERS: tuple[str, ...] = (
    "/login",
    "/signin",
    "/sign-in",
    "/authwall",
    "/uas/login",
    "/accounts/login",
    "/session/new",
)

_LOGIN_BODY_RE = re.compile(
    r"<title>[^<]*(?:sign\s*in|log\s*in|login)[^<]*</title>.*type=[\"']password[\"']",
    re.IGNORECASE | re.DOTALL,
)


class CrawlerError(Exception):
    """Base exception for crawler HTTP and browser operations."""


class SSRFBlockedError(CrawlerError):
    """Raised when a URL fails scheme or IP-range SSRF safety validation."""


class RobotsDisallowedError(CrawlerError):
    """Raised when ``robots.txt`` disallows crawling a target URL."""


class ResponseTooLargeError(CrawlerError):
    """Raised when an HTTP response exceeds ``max_response_bytes``."""


class SourceBlockedError(CrawlerError):
    """Raised on HTTP 403/429, Cloudflare/CAPTCHA challenges, login walls, or open circuit."""

    def __init__(
        self,
        message: str,
        *,
        reason: str = "blocked",
        status_code: int | None = None,
        url: str = "",
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.status_code = status_code
        self.url = url


@dataclass
class HttpResponse:
    """Bounded HTTP response payload returned by :class:`PoliteHttpClient`."""

    url: str
    final_url: str
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None

    @property
    def text(self) -> str:
        """Decode body bytes as UTF-8 with replacement fallback."""
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        """Parse the response body as JSON."""
        return json.loads(self.text)


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return ``True`` for loopback, private, link-local, multicast, or unspecified IPs."""
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _validate_url_host_prefix(
    url: str, *, allow_local_hosts: bool = False
) -> tuple[str, str, int] | None:
    """Validate URL scheme/host/IP literal and return ``(scheme, host, port)`` if DNS is needed."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise SSRFBlockedError(
            f"Unsupported URL scheme '{scheme or 'empty'}' (only http/https permitted)."
        )
    host = parts.hostname
    if not host:
        raise SSRFBlockedError(f"URL is missing a valid hostname: {url!r}")

    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise SSRFBlockedError(f"URL has an invalid port: {url!r}") from exc

    if allow_local_hosts:
        return None

    lower_host = host.lower().strip(".")
    if lower_host in {"localhost", "localhost.localdomain"} or lower_host.endswith(".local"):
        raise SSRFBlockedError(f"Local hostname blocked by SSRF guard: '{host}'.")

    # Direct IP literal check
    try:
        ip_literal = ipaddress.ip_address(lower_host)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_disallowed_ip(ip_literal):
            raise SSRFBlockedError(f"Private/local IP address blocked by SSRF guard: '{host}'.")
        return None

    return scheme, host, port


def _check_resolved_addrinfos(host: str, infos: list[Any]) -> None:
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr_str = str(sockaddr[0])
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if _is_disallowed_ip(resolved_ip):
            raise SSRFBlockedError(
                f"Hostname '{host}' resolved to blocked address '{resolved_ip}'."
            )


def validate_url_ssrf(url: str, *, allow_local_hosts: bool = False) -> None:
    """Validate URL scheme and destination IP against SSRF restrictions."""
    pending = _validate_url_host_prefix(url, allow_local_hosts=allow_local_hosts)
    if pending is None:
        return
    _, host, port = pending

    # DNS resolution check (fail closed on private/loopback resolutions)
    try:
        infos = socket.getaddrinfo(host, port)
    except socket.gaierror:
        # Unresolvable host will fail cleanly during transport connect.
        return
    _check_resolved_addrinfos(host, infos)


async def validate_url_ssrf_async(url: str, *, allow_local_hosts: bool = False) -> None:
    """Async variant of :func:`validate_url_ssrf` using non-blocking event-loop DNS."""
    pending = _validate_url_host_prefix(url, allow_local_hosts=allow_local_hosts)
    if pending is None:
        return
    _, host, port = pending

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port)
    except socket.gaierror:
        return
    _check_resolved_addrinfos(host, infos)


def detect_block_reason(
    status_code: int,
    final_url: str,
    headers: dict[str, str],
    body_text: str,
) -> str | None:
    """Inspect status, URL, headers, and body for anti-bot, CAPTCHA, or login walls."""
    lower_headers = {k.lower(): v for k, v in headers.items()}

    if "challenge" in lower_headers.get("cf-mitigated", "").lower():
        return "cloudflare_challenge"
    if status_code == 403:
        return "http_403"
    if status_code == 429:
        return "http_429"

    path_lower = urlsplit(final_url).path.lower()
    if any(marker in path_lower for marker in _LOGIN_URL_MARKERS):
        return "login_wall"

    content_type = lower_headers.get("content-type", "").lower()
    is_html_like = (not content_type) or ("html" in content_type) or ("text/plain" in content_type)
    if is_html_like and body_text:
        sample = body_text[:65536]
        for pattern in _CAPTCHA_BODY_MARKERS:
            if pattern.search(sample):
                return "captcha_detected"
        if _LOGIN_BODY_RE.search(sample):
            return "login_wall"

    return None


def _parse_retry_after(header_value: str | None) -> float | None:
    if not header_value:
        return None
    try:
        seconds = float(header_value.strip())
        return max(0.0, min(seconds, 5.0))
    except ValueError:
        return None


class PoliteHttpClient:
    """Async HTTP client enforcing robots.txt, rate limits, SSRF, size caps, and circuit breaks."""

    def __init__(self, policy: CrawlPolicyConfig) -> None:
        self.policy = policy
        self._client: httpx.AsyncClient | None = None
        self._host_semaphores: dict[str, asyncio.Semaphore] = {}
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._host_last_request: dict[str, float] = {}
        self._robots_cache: dict[str, tuple[float, RobotFileParser | None, float | None]] = {}
        self._robots_locks: dict[str, asyncio.Lock] = {}
        self._blocked_hosts: dict[str, str] = {}

    async def __aenter__(self) -> PoliteHttpClient:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.policy.timeout_seconds),
            follow_redirects=False,
            headers={"User-Agent": self.policy.user_agent},
        )
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the underlying ``httpx.AsyncClient``."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.policy.timeout_seconds),
                follow_redirects=False,
                headers={"User-Agent": self.policy.user_agent},
            )
        return self._client

    @staticmethod
    def _circuit_key(url: str) -> str:
        parts = urlsplit(url)
        netloc = (parts.netloc or "").lower()
        hostname = (parts.hostname or "").lower()
        if hostname in {"127.0.0.1", "localhost", "::1"}:
            return f"{netloc}{(parts.path or '/').lower()}"
        return netloc

    def trip_host_circuit(self, url: str, reason: str) -> None:
        """Open the circuit breaker for the remainder of the crawl run."""
        key = self._circuit_key(url)
        if key:
            self._blocked_hosts[key] = reason

    def is_host_blocked(self, url: str) -> str | None:
        """Return block reason if the host's circuit breaker is open, else ``None``."""
        key = self._circuit_key(url)
        return self._blocked_hosts.get(key)

    async def _wait_for_rate_limit(self, host: str, crawl_delay: float | None = None) -> None:
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        min_interval = max(
            self.policy.min_delay_seconds,
            1.0 / self.policy.requests_per_second,
            crawl_delay or 0.0,
        )
        async with lock:
            now = time.monotonic()
            last = self._host_last_request.get(host)
            if last is not None:
                wait_for = min_interval - (now - last)
                if wait_for > 0:
                    await asyncio.sleep(wait_for)
            self._host_last_request[host] = time.monotonic()

    async def check_robots(self, url: str) -> float | None:
        """Check ``robots.txt`` for ``url`` and return any declared ``Crawl-Delay``."""
        if not self.policy.respect_robots:
            return None

        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        now = time.monotonic()

        cached = self._robots_cache.get(origin)
        if cached is not None and (now - cached[0]) < _ROBOTS_TTL_SECONDS:
            parser, delay = cached[1], cached[2]
        else:
            lock = self._robots_locks.setdefault(origin, asyncio.Lock())
            async with lock:
                cached = self._robots_cache.get(origin)
                if cached is not None and (time.monotonic() - cached[0]) < _ROBOTS_TTL_SECONDS:
                    parser, delay = cached[1], cached[2]
                else:
                    parser, delay = await self._fetch_robots(origin)
                    self._robots_cache[origin] = (time.monotonic(), parser, delay)

        if parser is not None and not parser.can_fetch(self.policy.user_agent, url):
            raise RobotsDisallowedError(f"Disallowed by robots.txt: {url}")
        return delay

    async def _fetch_robots(self, origin: str) -> tuple[RobotFileParser | None, float | None]:
        robots_url = f"{origin}/robots.txt"
        try:
            await validate_url_ssrf_async(
                robots_url, allow_local_hosts=self.policy.allow_local_hosts
            )
            client = self._ensure_client()
            resp = await client.get(robots_url, timeout=min(5.0, self.policy.timeout_seconds))
            if resp.status_code == 200 and resp.content:
                if len(resp.content) > 512_000:
                    return None, None
                parser = RobotFileParser()
                parser.set_url(robots_url)
                parser.parse(resp.text.splitlines())
                raw_delay = parser.crawl_delay(self.policy.user_agent)
                delay = min(float(raw_delay), 5.0) if raw_delay is not None else None
                return parser, delay
        except Exception:
            return None, None
        return None, None

    async def _read_bounded_response(self, resp: httpx.Response) -> bytes:
        max_bytes = self.policy.max_response_bytes
        content_length = resp.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_bytes:
                    raise ResponseTooLargeError(
                        f"Response Content-Length {content_length} exceeds cap {max_bytes} bytes."
                    )
            except ValueError:
                pass

        chunks: list[bytes] = []
        total = 0
        async for chunk in resp.aiter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise ResponseTooLargeError(
                    f"Streaming response exceeded max_response_bytes ({max_bytes})."
                )
            chunks.append(chunk)
        return b"".join(chunks)

    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
        skip_robots: bool = False,
    ) -> HttpResponse:
        """Perform a polite, SSRF-validated, size-bounded GET request with retries."""
        await validate_url_ssrf_async(url, allow_local_hosts=self.policy.allow_local_hosts)

        blocked_reason = self.is_host_blocked(url)
        if blocked_reason is not None:
            raise SourceBlockedError(
                f"Host circuit breaker open ({blocked_reason}) for {url}",
                reason="circuit_open",
                url=url,
            )

        crawl_delay = None if skip_robots else await self.check_robots(url)
        req_headers: dict[str, str] = {"User-Agent": self.policy.user_agent}
        if headers:
            req_headers.update(headers)
        if etag:
            req_headers["If-None-Match"] = etag
        if last_modified:
            req_headers["If-Modified-Since"] = last_modified

        host = (urlsplit(url).netloc or "").lower()
        sem = self._host_semaphores.setdefault(
            host, asyncio.Semaphore(self.policy.max_concurrency_per_host)
        )

        last_exc: Exception | None = None
        for attempt in range(self.policy.max_retries + 1):
            await self._wait_for_rate_limit(host, crawl_delay)
            async with sem:
                try:
                    return await self._execute_with_redirects(url, req_headers)
                except (
                    SSRFBlockedError,
                    RobotsDisallowedError,
                    ResponseTooLargeError,
                ):
                    raise
                except SourceBlockedError as exc:
                    if exc.status_code == 429 and attempt < self.policy.max_retries:
                        last_exc = exc
                        backoff = min(0.25 * (2**attempt), 4.0)
                        await asyncio.sleep(backoff)
                        continue
                    self.trip_host_circuit(exc.url or url, exc.reason)
                    raise
                except httpx.HTTPError as exc:
                    last_exc = exc
                    if attempt < self.policy.max_retries:
                        await asyncio.sleep(min(0.2 * (2**attempt), 3.0))
                        continue
                    raise CrawlerError(f"HTTP request failed for {url}: {exc}") from exc

        raise CrawlerError(f"Exhausted retries for {url}: {last_exc}")

    async def _execute_with_redirects(
        self,
        start_url: str,
        req_headers: dict[str, str],
    ) -> HttpResponse:
        client = self._ensure_client()
        current_url = start_url
        active_headers = dict(req_headers)

        for _ in range(_MAX_REDIRECTS + 1):
            await validate_url_ssrf_async(
                current_url, allow_local_hosts=self.policy.allow_local_hosts
            )
            async with client.stream("GET", current_url, headers=active_headers) as resp:
                status = resp.status_code
                resp_headers = {k: v for k, v in resp.headers.items()}

                if status in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        break
                    next_url = urljoin(current_url, location)
                    cur_parts = urlsplit(current_url)
                    next_parts = urlsplit(next_url)
                    next_path = next_parts.path.lower()
                    if any(marker in next_path for marker in _LOGIN_URL_MARKERS):
                        raise SourceBlockedError(
                            f"Redirected to login wall: {next_url}",
                            reason="login_wall",
                            status_code=status,
                            url=next_url,
                        )
                    if (cur_parts.scheme.lower(), cur_parts.netloc.lower()) != (
                        next_parts.scheme.lower(),
                        next_parts.netloc.lower(),
                    ):
                        active_headers = {
                            k: v
                            for k, v in active_headers.items()
                            if k.lower() not in {"if-none-match", "if-modified-since"}
                        }
                    current_url = next_url
                    continue

                if status == 304:
                    return HttpResponse(
                        url=start_url,
                        final_url=current_url,
                        status_code=304,
                        headers=resp_headers,
                        body=b"",
                        not_modified=True,
                        etag=resp.headers.get("etag"),
                        last_modified=resp.headers.get("last-modified"),
                    )

                body = await self._read_bounded_response(resp)
                text_preview = body[:65536].decode("utf-8", errors="replace")

                if status == 429:
                    retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                    if retry_after is not None and retry_after > 0:
                        await asyncio.sleep(retry_after)
                    raise SourceBlockedError(
                        f"HTTP 429 Too Many Requests from {current_url}",
                        reason="http_429",
                        status_code=429,
                        url=current_url,
                    )

                block_reason = detect_block_reason(status, current_url, resp_headers, text_preview)
                if block_reason is not None:
                    raise SourceBlockedError(
                        f"Blocked ({block_reason}, HTTP {status}) at {current_url}",
                        reason=block_reason,
                        status_code=status,
                        url=current_url,
                    )

                if status >= 500:
                    raise httpx.HTTPStatusError(
                        f"Server error HTTP {status} for {current_url}",
                        request=resp.request,
                        response=resp,
                    )

                if status >= 400:
                    raise CrawlerError(f"HTTP {status} error for {current_url}")

                # Respect X-RateLimit-Remaining gently when low
                remaining = resp.headers.get("x-ratelimit-remaining")
                if remaining is not None:
                    try:
                        if int(remaining) <= 1:
                            await asyncio.sleep(0.25)
                    except ValueError:
                        pass

                return HttpResponse(
                    url=start_url,
                    final_url=current_url,
                    status_code=status,
                    headers=resp_headers,
                    body=body,
                    not_modified=False,
                    etag=resp.headers.get("etag"),
                    last_modified=resp.headers.get("last-modified"),
                )

        raise CrawlerError(f"Too many redirects fetching {start_url}")
