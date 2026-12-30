"""Standalone collectors and one in-memory pass over all enabled inputs."""

from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx

from ..config import Settings, load_config
from ..models import Article, SOURCE_CONFIG, deduplicate
from .base import BaseCollector, Fetch
from .bank_regulators import FedEnforcementCollector, OCCCollector
from .bis_commerce import BISCommerceCollector
from .congress import CongressCollector
from .dod import DoDCollector
from .doj import DOJCollector
from .federal_register import FederalRegisterCollector
from .fincen import FinCENCollector
from .house_ccp import HouseCCPCollector
from .kharon import KharonCollector
from .media_rss import MediaCollector
from .ofac import OFACCollector
from .osint_rss import (C4ADSCollector, ChainalysisCollector, ICIJCollector, IranWatchCollector,
                        OCCRPCollector, SayariCollector, TheInsiderCollector, TRMLabsCollector)
from .state_dept import StateDepartmentCollector
from .uscc import USCCCollector
from .whitehouse import WhiteHouseCollector
from .wikiran import WikIranCollector

COLLECTORS = (WhiteHouseCollector, OFACCollector, FinCENCollector, StateDepartmentCollector, DoDCollector,
              BISCommerceCollector, DOJCollector, FederalRegisterCollector, CongressCollector,
              OCCCollector, FedEnforcementCollector, HouseCCPCollector, USCCCollector,
              WikIranCollector, KharonCollector, IranWatchCollector, C4ADSCollector, OCCRPCollector,
              ICIJCollector, TheInsiderCollector, TRMLabsCollector, ChainalysisCollector,
              SayariCollector, MediaCollector)


def collect_all(
    settings: Settings | None = None, *, since_days: int | None = None,
    sources: Iterable[str] | None = None, now: datetime | None = None,
    fetch: Fetch | None = None, client: httpx.Client | None = None,
    errors_out: dict[str, str] | None = None,
) -> list[Article]:
    settings = settings or load_config()
    now = now or datetime.now(timezone.utc)
    selected = {s for s in (SOURCE_CONFIG if sources is None else sources)
                if s in SOURCE_CONFIG and settings.rules["sources"][SOURCE_CONFIG[s]]["enabled"]}
    targets = [cls for cls in COLLECTORS if selected.intersection(cls.sources)]

    def run(collector):
        errors = {}
        instance = collector(settings, client=client, fetch=fetch, now=now)
        return instance.collect(since_days, sources=selected, errors_out=errors), errors

    if client is None and fetch is None and len(selected) > 1 and targets:
        with ThreadPoolExecutor(max_workers=len(targets)) as pool:
            batches = list(pool.map(run, targets))
    else:
        batches = map(run, targets)
    items = []
    for entries, errors in batches:
        items.extend(entries)
        if errors_out is not None:
            errors_out.update(errors)
    return deduplicate(items)


__all__ = [
    "BaseCollector", "BISCommerceCollector", "CongressCollector", "DoDCollector",
    "FederalRegisterCollector", "FinCENCollector", "OFACCollector", "WikIranCollector",
    "MediaCollector", "StateDepartmentCollector", "WhiteHouseCollector", "DOJCollector",
    "HouseCCPCollector", "KharonCollector", "IranWatchCollector", "C4ADSCollector",
    "OCCRPCollector", "ICIJCollector", "TheInsiderCollector", "collect_all",
    "OCCCollector", "FedEnforcementCollector", "USCCCollector",
    "TRMLabsCollector", "ChainalysisCollector", "SayariCollector",
]
