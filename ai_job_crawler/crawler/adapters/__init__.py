"""Source adapter Protocol, registry across all 12 source types, and ATS URL detector."""

from __future__ import annotations

from typing import Protocol

from ai_job_crawler.config import SourceConfig
from ai_job_crawler.crawler.adapters.aggregators import (
    ArbeitnowAdapter,
    HimalayasAdapter,
    HNAlgoliaAdapter,
    JobicyAdapter,
    RemoteOKAdapter,
)
from ai_job_crawler.crawler.adapters.ashby import AshbyAdapter
from ai_job_crawler.crawler.adapters.generic import GenericCareerAdapter, detect_ats_from_url
from ai_job_crawler.crawler.adapters.greenhouse import GreenhouseAdapter
from ai_job_crawler.crawler.adapters.lever import LeverAdapter
from ai_job_crawler.crawler.adapters.rss import RSSAdapter
from ai_job_crawler.crawler.adapters.smartrecruiters import SmartRecruitersAdapter
from ai_job_crawler.crawler.adapters.workable import WorkableAdapter
from ai_job_crawler.crawler.browser import PlaywrightBrowserClient
from ai_job_crawler.crawler.http import PoliteHttpClient
from ai_job_crawler.models import RawJob
from ai_job_crawler.storage.repository import JobRepository


class SourceAdapter(Protocol):
    """Protocol implemented by every job source adapter."""

    source_type: str

    async def fetch(
        self,
        source: SourceConfig,
        http: PoliteHttpClient,
        repo: JobRepository | None = None,
        browser: PlaywrightBrowserClient | None = None,
    ) -> list[RawJob]: ...


ADAPTER_REGISTRY: dict[str, SourceAdapter] = {
    "greenhouse": GreenhouseAdapter(),
    "lever": LeverAdapter(),
    "ashby": AshbyAdapter(),
    "workable": WorkableAdapter(),
    "smartrecruiters": SmartRecruitersAdapter(),
    "himalayas": HimalayasAdapter(),
    "jobicy": JobicyAdapter(),
    "hn_algolia": HNAlgoliaAdapter(),
    "remoteok": RemoteOKAdapter(),
    "arbeitnow": ArbeitnowAdapter(),
    "rss": RSSAdapter(),
    "generic": GenericCareerAdapter(),
}


def get_adapter(source_type: str) -> SourceAdapter:
    """Return the registered adapter for ``source_type``."""
    key = source_type.strip().lower()
    if key not in ADAPTER_REGISTRY:
        raise KeyError(f"Unsupported source adapter type: '{source_type}'.")
    return ADAPTER_REGISTRY[key]


__all__ = [
    "ADAPTER_REGISTRY",
    "ArbeitnowAdapter",
    "AshbyAdapter",
    "GenericCareerAdapter",
    "GreenhouseAdapter",
    "HNAlgoliaAdapter",
    "HimalayasAdapter",
    "JobicyAdapter",
    "LeverAdapter",
    "RSSAdapter",
    "RemoteOKAdapter",
    "SmartRecruitersAdapter",
    "SourceAdapter",
    "WorkableAdapter",
    "detect_ats_from_url",
    "get_adapter",
]
