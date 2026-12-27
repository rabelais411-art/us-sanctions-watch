"""Durable SPEC 2.7 identities and per-channel delivery receipts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..models import Article, canonical_url, iso_utc, parse_date
from .feed_builder import write_json_atomic

RETRY_WINDOW = timedelta(hours=48)


def _title_key(article: Article) -> str:
    # The v1 record has no separate agency/date fields. Include both in the digest.
    scope = f"{article.published_at[:10]}\n{article.agency_group}\n{article.title_hash}"
    return hashlib.sha1(scope.encode("utf-8"), usedforsecurity=False).hexdigest()


class StateStore:
    def __init__(self, state_dir: str | Path):
        self.path = Path(state_dir) / "state.json"
        self.seen_ids: dict[str, dict] = {}
        self.seen_urls: dict[str, str] = {}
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
        self.seen_ids = data["seen_ids"]
        for key, record in self.seen_ids.items():
            parse_date(record["first_seen_at"])
            channels = record["pushed_channels"]
            if (not isinstance(channels, list) or not all(isinstance(c, str) for c in channels)
                    or type(record["notified"]) is not bool
                    or not isinstance(record["title_hash"], str)):
                raise ValueError("Invalid notification history")
            self._titles[record["title_hash"]] = key
            self.seen_urls[canonical_url(record["url"])] = key
        for url, key in data["seen_urls"].items():
            normalized = canonical_url(url)
            if key not in self.seen_ids or self.seen_urls.get(normalized, key) != key:
                raise ValueError("Inconsistent state URL index")
            self.seen_urls[normalized] = key

    def find_id(self, article: Article) -> str | None:
        if article.id in self.seen_ids:
            return article.id
        return self.seen_urls.get(canonical_url(article.url)) or self._titles.get(_title_key(article))

    def is_seen(self, article: Article) -> bool:
        return self.find_id(article) is not None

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
        })
        self._dirty = False
