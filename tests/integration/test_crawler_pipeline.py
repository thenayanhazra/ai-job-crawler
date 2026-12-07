"""Offline integration tests for CrawlEngine, all adapters, ETag, robots, XXE, and Playwright."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from ai_job_crawler.config import AppConfig, CrawlPolicyConfig, SourceConfig
from ai_job_crawler.crawler.engine import CrawlEngine
from ai_job_crawler.storage import JobRepository


class _MiniMockHandler(http.server.BaseHTTPRequestHandler):
    hits: dict[str, int] = {}

    def log_message(self, format: str, *args: Any) -> None:
        del format, args

    def _send(self, code: int, body: bytes, content_type: str, extra: dict[str, str] | None = None):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        self.__class__.hits[path] = self.__class__.hits.get(path, 0) + 1

        if path == "/robots.txt":
            self._send(200, b"User-agent: *\nDisallow: /disallowed/\n", "text/plain")
            return

        if path == "/disallowed/jobs":
            self._send(200, b"<html><h1>Secret</h1></html>", "text/html")
            return

        if path == "/v1/boards/acme/jobs":
            if self.headers.get("If-None-Match") == '"gh-v1"':
                self._send(304, b"", "application/json", {"ETag": '"gh-v1"'})
                return
            payload = {
                "jobs": [
                    {
                        "id": 101,
                        "title": "Principal AI Security Architect",
                        "absolute_url": f"http://127.0.0.1:{self.server.server_port}/gh/101",
                        "location": {"name": "Remote - UK"},
                        "departments": [{"name": "Security"}],
                    }
                ]
            }
            self._send(
                200,
                json.dumps(payload).encode(),
                "application/json",
                {"ETag": '"gh-v1"'},
            )
            return

        if path == "/v1/boards/acme/jobs/101":
            detail = {
                "id": 101,
                "title": "Principal AI Security Architect",
                "content": "<p>Lead AI security architecture in Python and Kubernetes.</p>",
            }
            self._send(200, json.dumps(detail).encode(), "application/json")
            return

        if path == "/posting-api/job-board/ashbyco":
            payload = {
                "jobs": [
                    {
                        "id": "ash-1",
                        "title": "Head of AI Security",
                        "jobUrl": f"http://127.0.0.1:{self.server.server_port}/ash/1",
                        "location": "Remote",
                        "isRemote": True,
                        "descriptionPlain": "Own AI governance and threat modelling.",
                        "compensation": {
                            "summaryComponents": [
                                {
                                    "compensationType": "Salary",
                                    "minValue": 240000,
                                    "maxValue": 300000,
                                    "currencyCode": "USD",
                                }
                            ]
                        },
                    }
                ]
            }
            self._send(200, json.dumps(payload).encode(), "application/json")
            return

        if path == "/feed.rss":
            rss = (
                '<?xml version="1.0"?><rss version="2.0"><channel><title>Jobs</title>'
                "<item><title>CloudSec: Staff Security Engineer</title>"
                f"<link>http://127.0.0.1:{self.server.server_port}/rss/1</link>"
                "<guid>rss-1</guid><description>Remote cloud security role.</description>"
                "</item></channel></rss>"
            )
            self._send(200, rss.encode(), "application/rss+xml")
            return

        if path == "/xxe.rss":
            xxe = (
                '<?xml version="1.0"?>'
                '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
                "<rss><channel><item><title>&xxe;</title></item></channel></rss>"
            )
            self._send(200, xxe.encode(), "application/rss+xml")
            return

        if path == "/captcha":
            body = '<html><body><div class="g-recaptcha">Verify you are human</div></body></html>'
            self._send(200, body.encode(), "text/html")
            return

        if path == "/jsonld":
            html_page = """
            <html><head>
            <script type="application/ld+json">
            {"@context":"https://schema.org","@type":"JobPosting",
             "title":"Director of AI Governance",
             "hiringOrganization":{"@type":"Organization","name":"Vertex AI"},
             "jobLocationType":"TELECOMMUTE",
             "description":"Lead enterprise AI governance."}
            </script></head><body><h1>Director of AI Governance</h1></body></html>
            """
            self._send(200, html_page.encode(), "text/html")
            return

        if path == "/huge":
            self._send(200, b"A" * 50_000, "text/plain")
            return

        self._send(404, b"not found", "text/plain")


@pytest.fixture()
def mini_server():
    _MiniMockHandler.hits = {}
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MiniMockHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}", _MiniMockHandler.hits
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.asyncio
async def test_crawl_engine_multi_source_isolation_etag_and_guards(
    tmp_path: Path,
    mini_server: tuple[str, dict[str, int]],
) -> None:
    base_url, hits = mini_server
    db_path = tmp_path / "crawl.db"
    cfg = AppConfig(
        database_path=str(db_path),
        crawl=CrawlPolicyConfig(
            allow_local_hosts=True,
            respect_robots=True,
            requests_per_second=50.0,
            min_delay_seconds=0.0,
            max_retries=0,
            max_response_bytes=10_000,
        ),
        sources=[
            SourceConfig(name="acme_gh", type="greenhouse", slug="acme", api_base_url=base_url),
            SourceConfig(name="ashby_co", type="ashby", slug="ashbyco", api_base_url=base_url),
            SourceConfig(name="wwr_rss", type="rss", url=f"{base_url}/feed.rss"),
            SourceConfig(name="jsonld_site", type="generic", url=f"{base_url}/jsonld"),
            # Isolated error sources:
            SourceConfig(name="xxe_feed", type="rss", url=f"{base_url}/xxe.rss"),
            SourceConfig(name="robots_blocked", type="generic", url=f"{base_url}/disallowed/jobs"),
            SourceConfig(name="captcha_site", type="generic", url=f"{base_url}/captcha"),
            SourceConfig(name="huge_site", type="generic", url=f"{base_url}/huge"),
        ],
    )

    with JobRepository(db_path) as repo:
        engine = CrawlEngine(cfg, repo)
        summary = await engine.run()

        assert summary.status == "partial"
        assert summary.jobs_fetched == 4
        assert summary.jobs_new == 4
        assert hits.get("/v1/boards/acme/jobs/101") == 1

        error_sources = {e.source_name: e.error_type for e in summary.errors}
        assert "robots_blocked" in error_sources
        assert "RobotsDisallowedError" in error_sources["robots_blocked"]
        assert "captcha_site" in error_sources
        assert "SourceBlockedError" in error_sources["captcha_site"]
        assert "huge_site" in error_sources
        assert "ResponseTooLargeError" in error_sources["huge_site"]
        assert "xxe_feed" in error_sources

        # Second run on Greenhouse hits 304 Not Modified via cached ETag -> zero detail fetches!
        summary2 = await engine.run(source_names=["acme_gh"])
        assert summary2.status == "completed"
        assert summary2.jobs_fetched == 0
        assert hits.get("/v1/boards/acme/jobs/101") == 1
