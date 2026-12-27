"""Durable SPEC 2.7 identities and per-channel delivery receipts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..models import LEGISLATIVE_STAGES, Article, canonical_url, iso_utc, parse_date
from .feed_builder import write_json_atomic

RETRY_WINDOW = timedelta(hours=48)


def _title_key(article: Article) -> str:
    # The v1 record has no separate agency/date fields. Include both in the digest.
    scope = f"{article.published_at[:10]}\n{article.agency_group}\n{article.title_hash}"
    if article.legislative_stage:
        scope += f"\n{article.legislative_stage}"
    return hashlib.sha1(scope.encode("utf-8"), usedforsecurity=False).hexdigest()


class StateStore:
    def __init__(self, state_dir: str | Path):
        self.path = Path(state_dir) / "state.json"
        self.seen_ids: dict[str, dict] = {}
        self.seen_urls: dict[str, str] = {}
        self.bill_stages: dict[str, list[str]] = {}
        self._stage_ids: dict[tuple[str, str], str] = {}
        self._titles: dict[str, str] = {}
        self._dirty = False
        if self.path.exists():
            self._load()

    def _load(self) -> None:
        # Never replace a damaged history with a blank one and re-send the feed.
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("schema_version") != 1
                or not isinstance(data.get("seen_ids"), dict)
                or not isinstance(data.get("seen_urls"), dict)):
            raise ValueError("Invalid state schema")
        parse_date(data["updated_at"])
        history = data.get("bill_stages", {})
        if not isinstance(history, dict):
            raise ValueError("Invalid bill_stages")
        for bill, stages in history.items():
            if (not bill or not isinstance(stages, list)
                    or any(not isinstance(stage, str) or stage not in LEGISLATIVE_STAGES
                           for stage in stages) or len(stages) != len(set(stages))):
                raise ValueError("Invalid bill_stages")
        self.bill_stages = history
        self.seen_ids = data["seen_ids"]
        for key, record in self.seen_ids.items():
            parse_date(record["first_seen_at"])
            channels = record["pushed_channels"]
            if (not isinstance(channels, list) or not all(isinstance(c, str) for c in channels)
                    or type(record["notified"]) is not bool
                    or not isinstance(record["title_hash"], str)):
                raise ValueError("Invalid notification history")
            if stage := record.get("legislative_stage"):
                bills = record.get("bill_ids")
                if (not isinstance(bills, list) or not bills
                        or any(not isinstance(b, str) or stage not in history.get(b, ()) for b in bills)):
                    raise ValueError("Inconsistent bill_stages")
                for bill in bills:
                    self._stage_ids[bill, stage] = key
            self._titles[record["title_hash"]] = key
            self.seen_urls[canonical_url(record["url"])] = key
        for url, key in data["seen_urls"].items():
            normalized = canonical_url(url)
            if (key not in self.seen_ids
                    or (normalized in self.seen_urls and canonical_url(self.seen_ids[key]["url"]) != normalized)):
                raise ValueError("Inconsistent state URL index")
            self.seen_urls[normalized] = key

    def find_id(self, article: Article) -> str | None:
        if article.id in self.seen_ids:
            return article.id
        stage = article.legislative_stage
        previous = self.seen_urls.get(canonical_url(article.url))
        if stage:
            for bill in article.bill_ids:
                if stage in self.bill_stages.get(bill, ()):
                    # A schema-1 store may have a stage list without per-ID metadata.
                    return self._stage_ids.get((bill, stage), article.id)
            # Congress.gov keeps one URL across stages. Preserve normal URL
            # deduplication for legacy entries without a known milestone.
            if previous:
                record = self.seen_ids[previous]
                known = "legislative_stage" in record or any(self.bill_stages.get(b) for b in article.bill_ids)
                if known and record.get("legislative_stage") != stage:
                    previous = None
        return previous or self._titles.get(_title_key(article))

    def is_seen(self, article: Article) -> bool:
        return self.find_id(article) is not None

    def index_bill(self, article: Article) -> None:
        """Attach a verified milestone or an explicitly identified pre-milestone action."""
        bills = article.bill_ids
        if not bills:
            return
        stage = article.legislative_stage
        self.seen_ids[article.id].update(legislative_stage=stage, bill_ids=list(bills))
        if stage:
            for bill in bills:
                stages = self.bill_stages.setdefault(bill, [])
                if stage not in stages:
                    stages.append(stage)
                self._stage_ids.setdefault((bill, stage), article.id)
        self._dirty = True

    def record(self, article: Article, *, now: datetime | None = None) -> str:
        """Register an archived hit once. Repeated sightings never extend its window."""
        existing = self.find_id(article)
        if existing is not None:
            return existing
        url = canonical_url(article.url)
        fingerprint = _title_key(article)
        self.seen_ids[article.id] = {
            "url": url,
            "title_hash": fingerprint,
            "first_seen_at": iso_utc(now or datetime.now(timezone.utc)),
            "notified": False,
            "pushed_channels": [],
        }
        if article.legislative_stage:
            article.is_stage_update = any(self.bill_stages.get(bill) for bill in article.bill_ids)
            self.index_bill(article)
        self.seen_urls[url] = self._titles[fingerprint] = article.id
        self._dirty = True
        return article.id

    def pending(self, channels: Iterable[str], *, now: datetime | None = None
                ) -> Iterator[tuple[str, list[str]]]:
        """Include deferred and failed deliveries, even after the source drops the item."""
        current = parse_date(now or datetime.now(timezone.utc))
        active = list(dict.fromkeys(channels))
        for key, record in self.seen_ids.items():
            missing = [c for c in active if c not in record["pushed_channels"]]
            if missing and timedelta(0) <= current - parse_date(record["first_seen_at"]) < RETRY_WINDOW:
                yield key, missing

    def mark_pushed(self, key: str, channel: str) -> None:
        record = self.seen_ids[key]
        if channel not in record["pushed_channels"]:
            record["pushed_channels"].append(channel)
            record["notified"] = True
            self._dirty = True

    def save(self, *, now: datetime | None = None) -> None:
        if not self._dirty and self.path.exists():
            return
        write_json_atomic(self.path, {
            "schema_version": 1,
            "updated_at": iso_utc(now or datetime.now(timezone.utc)),
            "seen_ids": self.seen_ids,
            "seen_urls": self.seen_urls,
            "bill_stages": self.bill_stages,
        })
        self._dirty = False
