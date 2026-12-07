"""Async multi-source crawl engine with bounded concurrency and per-source error isolation."""

from __future__ import annotations

import asyncio

from ai_job_crawler.config import AppConfig, SourceConfig
from ai_job_crawler.crawler.adapters import get_adapter
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import (
    CrawlerError,
    PoliteHttpClient,
    ResponseTooLargeError,
    RobotsDisallowedError,
    SourceBlockedError,
    SSRFBlockedError,
)
from ai_job_crawler.crawler.normalizer import JobNormaliser
from ai_job_crawler.models import CrawlError, CrawlRunSummary, RawJob, utc_now
from ai_job_crawler.storage.repository import JobRepository


class CrawlEngine:
    """Coordinates polite HTTP/Playwright adapters, normalisation, and deduplicated persistence."""

    def __init__(
        self,
        config: AppConfig,
        repo: JobRepository | None = None,
        *,
        normaliser: JobNormaliser | None = None,
    ) -> None:
        self.config = config
        self.repo = repo
        self.normaliser = normaliser or JobNormaliser()

    def _select_sources(self, source_names: list[str] | None) -> list[SourceConfig]:
        if source_names:
            wanted = {name.strip().lower() for name in source_names if name.strip()}
            selected = [s for s in self.config.sources if s.name.lower() in wanted]
            found = {s.name.lower() for s in selected}
            missing = sorted(wanted - found)
            if missing:
                raise ValueError(f"Unknown source name(s): {', '.join(missing)}")
            return selected
        return [s for s in self.config.sources if s.enabled]

    async def run(
        self,
        *,
        source_names: list[str] | None = None,
        browser_enabled: bool | None = None,
        dry_run: bool = False,
    ) -> CrawlRunSummary:
        """Execute a full bounded async crawl run with per-source error isolation."""
        sources = self._select_sources(source_names)
        policy = self.config.crawl
        if browser_enabled is not None:
            policy = policy.model_copy(update={"browser_enabled": browser_enabled})

        summary = CrawlRunSummary(
            started_at=utc_now(),
            sources=[s.name for s in sources],
            status="running",
        )

        run_id: int | None = None
        if not dry_run and self.repo is not None:
            run_id = self.repo.start_crawl_run(summary.sources)
            summary.run_id = run_id

        if not sources:
            summary.finished_at = utc_now()
            summary.status = "completed"
            if not dry_run and self.repo is not None and run_id is not None:
                self.repo.finish_crawl_run(summary)
            return summary

        sem = asyncio.Semaphore(policy.max_concurrent_sources)
        need_browser = policy.browser_enabled or any(s.render_js for s in sources)

        async with PoliteHttpClient(policy) as http:
            browser: PlaywrightBrowserClient | None = (
                PlaywrightBrowserClient(policy, http_client=http) if need_browser else None
            )
            try:

                async def _crawl_one(src: SourceConfig) -> tuple[SourceConfig, list[RawJob]]:
                    async with sem:
                        adapter = get_adapter(src.type)
                        raw_jobs = await adapter.fetch(
                            src,
                            http,
                            repo=None if dry_run else self.repo,
                            browser=browser,
                        )
                        return src, raw_jobs

                results = await asyncio.gather(
                    *(_crawl_one(src) for src in sources),
                    return_exceptions=True,
                )
            finally:
                if browser is not None:
                    await browser.aclose()

        succeeded_sources = 0
        for src, res in zip(sources, results, strict=True):
            if isinstance(res, BaseException):
                status_code = res.status_code if isinstance(res, SourceBlockedError) else None
                error_type = type(res).__name__
                if isinstance(res, SourceBlockedError):
                    error_type = f"SourceBlockedError:{res.reason}"
                elif isinstance(
                    res,
                    (RobotsDisallowedError, SSRFBlockedError, ResponseTooLargeError, CrawlerError),
                ):
                    error_type = type(res).__name__
                summary.errors.append(
                    CrawlError(
                        source_name=src.name,
                        url=src.url or src.api_base_url or "",
                        error_type=error_type,
                        message=str(res),
                        status_code=status_code,
                    )
                )
                continue

            _, raw_jobs = res
            succeeded_sources += 1
            for raw in raw_jobs:
                summary.jobs_fetched += 1
                try:
                    normalised = self.normaliser.normalize(raw)
                    if dry_run or self.repo is None:
                        summary.jobs_new += 1
                    else:
                        _, outcome = self.repo.upsert_job(normalised, run_id=run_id)
                        if outcome == "new":
                            summary.jobs_new += 1
                        elif outcome == "updated":
                            summary.jobs_updated += 1
                        else:
                            summary.jobs_deduplicated += 1
                except Exception as exc:
                    summary.errors.append(
                        CrawlError(
                            source_name=src.name,
                            url=raw.url,
                            error_type=type(exc).__name__,
                            message=f"Failed to normalise/store job '{raw.title}': {exc}",
                        )
                    )

        summary.finished_at = utc_now()
        if not summary.errors:
            summary.status = "completed"
        elif succeeded_sources > 0 or summary.jobs_fetched > 0:
            summary.status = "partial"
        else:
            summary.status = "failed"

        if not dry_run and self.repo is not None and run_id is not None:
            self.repo.finish_crawl_run(summary)

        return summary
