"""Optional headless Playwright browser renderer with strict anti-bot / CAPTCHA guardrails.

Never solves, clicks through, waits out, or bypasses CAPTCHAs, Cloudflare
challenges, or authentication walls. Detects blocks immediately and trips the
per-host circuit breaker.
"""

from __future__ import annotations

import asyncio
import gc
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from ai_job_crawler.config import CrawlPolicyConfig
from ai_job_crawler.crawler.http import (
    CrawlerError,
    PoliteHttpClient,
    SourceBlockedError,
    detect_block_reason,
    validate_url_ssrf,
)


@dataclass
class BrowserRenderResult:
    """Rendered HTML output returned by :class:`PlaywrightBrowserClient`."""

    url: str
    final_url: str
    status_code: int
    html: str


class PlaywrightBrowserClient:
    """Lazy-initialised headless Chromium/Chrome client for JS-rendered career pages."""

    def __init__(
        self,
        policy: CrawlPolicyConfig,
        http_client: PoliteHttpClient | None = None,
    ) -> None:
        self.policy = policy
        self._http_client = http_client
        self._playwright: Any = None
        self._browser: Any = None
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> PlaywrightBrowserClient:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.aclose()

    async def _ensure_browser(self) -> Any:
        if self._browser is not None:
            return self._browser
        async with self._lock:
            if self._browser is not None:
                return self._browser
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:
                raise CrawlerError(
                    "Playwright is not installed. "
                    "Install with `pip install 'ai-job-crawler[browser]'`."
                ) from exc

            self._playwright = await async_playwright().start()
            launch_args = ["--no-sandbox", "--disable-dev-shm-usage"]
            try:
                self._browser = await self._playwright.chromium.launch(
                    headless=True,
                    channel="chrome",
                    args=launch_args,
                )
            except Exception:
                self._browser = await self._playwright.chromium.launch(
                    headless=True,
                    args=launch_args,
                )
            return self._browser

    async def aclose(self) -> None:
        """Close browser and Playwright runtime if started."""
        closed_any = False
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
            closed_any = True
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
            closed_any = True
        if closed_any:
            # Allow subprocess pipe transports to finalise while the loop is still open.
            await asyncio.sleep(0.15)
            gc.collect()
            await asyncio.sleep(0.05)

    async def render_page(self, url: str) -> BrowserRenderResult:
        """Render ``url`` in headless Chromium with SSRF, robots.txt, and anti-bot checks."""
        validate_url_ssrf(url, allow_local_hosts=self.policy.allow_local_hosts)

        if self._http_client is not None:
            blocked_reason = self._http_client.is_host_blocked(url)
            if blocked_reason is not None:
                raise SourceBlockedError(
                    f"Host circuit breaker open ({blocked_reason}) for {url}",
                    reason="circuit_open",
                    url=url,
                )
            await self._http_client.check_robots(url)

        browser = await self._ensure_browser()
        timeout_ms = int(self.policy.browser_timeout_seconds * 1000)
        context = await browser.new_context(user_agent=self.policy.user_agent)
        page = await context.new_page()

        async def _route_filter(route: Any) -> None:
            if route.request.resource_type in {"image", "media", "font"}:
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", _route_filter)
        try:
            response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            with suppress(Exception):
                # Some pages keep background connections open; DOM content is already loaded.
                await page.wait_for_load_state("networkidle", timeout=min(5000, timeout_ms))

            final_url = page.url or url
            validate_url_ssrf(final_url, allow_local_hosts=self.policy.allow_local_hosts)
            status_code = response.status if response is not None else 200
            headers = dict(response.headers) if response is not None else {}
            html = await page.content()

            block_reason = detect_block_reason(status_code, final_url, headers, html)
            if block_reason is not None:
                if self._http_client is not None:
                    self._http_client.trip_host_circuit(final_url, block_reason)
                raise SourceBlockedError(
                    f"Browser render blocked ({block_reason}, HTTP {status_code}) at {final_url}",
                    reason=block_reason,
                    status_code=status_code,
                    url=final_url,
                )

            return BrowserRenderResult(
                url=url,
                final_url=final_url,
                status_code=status_code,
                html=html,
            )
        finally:
            await context.close()
