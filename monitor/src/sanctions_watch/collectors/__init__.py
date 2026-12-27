"""Standalone collectors and one in-memory pass over all enabled inputs."""

from collections.abc import Iterable
from datetime import datetime, timezone

import httpx

from ..config import Settings, load_config
from ..models import Article, deduplicate
from .base import BaseCollector, Fetch
from .bis_commerce import BISCommerceCollector
from .congress import CongressCollector
from .dod import DoDCollector
from .federal_register import FederalRegisterCollector
from .fincen import FinCENCollector
from .ofac import OFACCollector

COLLECTORS = (OFACCollector, FinCENCollector, DoDCollector, BISCommerceCollector,
              FederalRegisterCollector, CongressCollector)


def collect_all(
    settings: Settings | None = None, *, since_days: int | None = None,
    sources: Iterable[str] | None = None, now: datetime | None = None,
    fetch: Fetch | None = None, client: httpx.Client | None = None,
) -> list[Article]:
    settings = settings or load_config()
    now = now or datetime.now(timezone.utc)
    selected = None if sources is None else set(sources)
    items = []
    for collector in COLLECTORS:
        instance = collector(settings, client=client, fetch=fetch, now=now)
        items.extend(instance.collect(since_days, sources=selected))
    return deduplicate(items)


__all__ = [
    "BaseCollector", "BISCommerceCollector", "CongressCollector", "DoDCollector",
    "FederalRegisterCollector", "FinCENCollector", "OFACCollector", "collect_all",
]
