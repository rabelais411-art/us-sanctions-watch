"""Durable SPEC 2.7 identities and per-channel delivery receipts."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..models import (LEGISLATIVE_STAGES, SOURCE_CONFIG, Article, canonical_url, iso_utc,
                      normalized_title_key, parse_date, treasury_key)
from .feed_builder import write_json_atomic

RETRY_WINDOW = timedelta(hours=48)
VETO_RETENTION = timedelta(days=60)


def _title_key(article: Article) -> str:
    return treasury_key(article) or _legacy_title_key(article, article.agency_group, article.title)


def _legacy_title_key(article: Article, group: str, title: str) -> str:
    # The v1 record has no separate agency/date fields. Include both in the digest.
    digest = hashlib.sha1(title.casefold().encode("utf-8"), usedforsecurity=False).hexdigest()
    scope = f"{article.published_at[:10]}\n{group}\n{digest}"
    if article.legislative_stage:
        scope += f"\n{article.legislative_stage}"
    return hashlib.sha1(scope.encode("utf-8"), usedforsecurity=False).hexdigest()


class StateStore:
    def __init__(self, state_dir: str | Path):
        self.path = Path(state_dir) / "state.json"
        self.seen_ids: dict[str, dict] = {}
        self.seen_urls: dict[str, str] = {}
        self.bill_stages: dict[str, list[str]] = {}
        self.source_polled_at: dict[str, str] = {}
        self._stage_ids: dict[tuple[str, str], str] = {}
        self._titles: dict[str, str] = {}
        self._fr_docs: dict[str, str] = {}
        self._fr_hashes: dict[str, str] = {}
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
        polled = data.get("source_polled_at", {})
        if not isinstance(polled, dict):
            raise ValueError("Invalid source_polled_at")
        for source, stamp in polled.items():
            if not source or not isinstance(stamp, str):
                raise ValueError("Invalid source_polled_at entry")
            try:
                self.source_polled_at[source] = iso_utc(stamp)
            except (ValueError, OverflowError, OSError) as exc:
                raise ValueError("Invalid source_polled_at timestamp") from exc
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
        self._reindex(data["seen_urls"])

    def _reindex(self, aliases: dict[str, str]) -> None:
        """Reconstruct derived indexes after loading, merging or expiring vetoes."""
        self._stage_ids.clear()
        self._titles.clear()
        self._fr_docs.clear()
        self._fr_hashes.clear()
        self.seen_urls = {}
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
                        or stage not in LEGISLATIVE_STAGES or any(not isinstance(b, str) for b in bills)
                        or (not record.get("vetoed")
                            and any(stage not in self.bill_stages.get(b, ()) for b in bills))):
                    raise ValueError("Inconsistent bill_stages")
                for bill in bills:
                    if not record.get("retired") or (bill, stage) not in self._stage_ids:
                        self._stage_ids[bill, stage] = key
            if not record.get("retired") or record["title_hash"] not in self._titles:
                self._titles[record["title_hash"]] = key
            self.seen_urls[canonical_url(record["url"])] = key
            self._index_fr(key)
        for url, key in aliases.items():
            normalized = canonical_url(url)
            if (key not in self.seen_ids
                    or (normalized in self.seen_urls and canonical_url(self.seen_ids[key]["url"]) != normalized)):
                raise ValueError("Inconsistent state URL index")
            self.seen_urls[normalized] = key

    def _index_fr(self, key: str, number: str = "", *, survivor: bool = False) -> None:
        if not key.startswith("fr-"):
            return
        record = self.seen_ids[key]
        if number and record.get("document_number") != number:
            record["document_number"] = number
            self._dirty = True
        number = str(record.get("document_number") or "")
        suffix = key.rsplit("-", 1)[-1]
        # Older schema-1 records have only the native ID digest in the key.
        prefer = survivor or not record.get("retired")
        if number and (prefer or number not in self._fr_docs):
            self._fr_docs[number] = key
        if re.fullmatch(r"[a-f0-9]{10}", suffix) and (prefer or suffix not in self._fr_hashes):
            self._fr_hashes[suffix] = key

    def find_id(self, article: Article) -> str | None:
        if number := article.fr_document_number:
            if previous := self._fr_docs.get(number):
                return previous
            digest = hashlib.sha1(number.encode("utf-8"), usedforsecurity=False).hexdigest()[:10]
            if previous := self._fr_hashes.get(digest):
                if not self.seen_ids[previous].get("document_number"):
                    return previous
        if article.id in self.seen_ids:
            return article.id
        stage = article.legislative_stage
        previous = self.seen_urls.get(canonical_url(article.url))
        if stage:
            for bill in article.bill_ids:
                if key := self._stage_ids.get((bill, stage)):
                    return key
                if stage in self.bill_stages.get(bill, ()):
                    # A schema-1 store may have a stage list without per-ID metadata.
                    return article.id
            # Congress.gov keeps one URL across stages. Preserve normal URL
            # deduplication for legacy entries without a known milestone.
            if previous:
                record = self.seen_ids[previous]
                known = "legislative_stage" in record or any(self.bill_stages.get(b) for b in article.bill_ids)
                if known and record.get("legislative_stage") != stage:
                    previous = None
        existing = previous or self._titles.get(_title_key(article))
        if existing or not treasury_key(article):
            return existing
        # Older stores only kept a scoped digest. Test common forwarding variants
        # without mutating history on a read-only run.
        title = normalized_title_key(article.title)
        for group in ("OFAC", "FINCEN"):
            for variant in (article.title, title, "Treasury Press Release: " + title,
                            "Press Release: " + title, "FinCEN: " + title, "OFAC: " + title):
                if key := self._titles.get(_legacy_title_key(article, group, variant)):
                    return key
        return None

    def is_seen(self, article: Article) -> bool:
        return self.find_id(article) is not None

    def update_fr_url(self, article: Article) -> None:
        """Keep the inspection URL as an alias and leave all receipts untouched."""
        record = self.seen_ids[article.id]
        prior = record["title_hash"]
        if self._titles.get(prior) == article.id:
            self._titles.pop(prior)
        record.update(url=article.url, title_hash=_title_key(article))
        self._titles[record["title_hash"]] = article.id
        self.seen_urls[article.url] = article.id
        self._index_fr(article.id, article.fr_document_number)
        self._dirty = True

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
        return self._register(article, now, vetoed=False)

    def record_veto(self, article: Article, *, now: datetime | None = None) -> str:
        """Cache a model veto without adding a published legislative milestone."""
        return self._register(article, now, vetoed=True)

    def record_merged(self, article: Article, parent_id: str, *, now: datetime | None = None) -> str:
        """Persist a cross-source duplicate attached to parent_id without enqueuing delivery."""
        return self._register(article, now, vetoed=False, merged_into=parent_id)

    def _register(
        self, article: Article, now: datetime | None, *, vetoed: bool, merged_into: str = "",
    ) -> str:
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
        if merged_into:
            self.seen_ids[article.id].update(retired=True, merged_into=merged_into)
        elif vetoed:
            record = self.seen_ids[article.id]
            record.update(retired=True, vetoed=True)
            if article.legislative_stage and article.bill_ids:
                record.update(legislative_stage=article.legislative_stage, bill_ids=list(article.bill_ids))
                for bill in article.bill_ids:
                    self._stage_ids[bill, article.legislative_stage] = article.id
        elif article.legislative_stage:
            article.is_stage_update = any(self.bill_stages.get(bill) for bill in article.bill_ids)
            self.index_bill(article)
        self.seen_urls[url] = self._titles[fingerprint] = article.id
        self._index_fr(article.id, article.fr_document_number)
        self._dirty = True
        return article.id

    def pending(self, channels: Iterable[str], *, now: datetime | None = None
                ) -> Iterator[tuple[str, list[str]]]:
        """Include deferred and failed deliveries, even after the source drops the item."""
        current = parse_date(now or datetime.now(timezone.utc))
        active = list(dict.fromkeys(channels))
        for key, record in self.seen_ids.items():
            if record.get("retired"):
                continue
            missing = [c for c in active if c not in record["pushed_channels"]]
            if missing and timedelta(0) <= current - parse_date(record["first_seen_at"]) < RETRY_WINDOW:
                yield key, missing

    def reconcile(self, original: list[Article], kept: list[Article]) -> None:
        """Keep receipts outside the active index. Never enqueue rediscovered archives."""
        remaining = {a.id for a in kept}
        for old in original:
            if old.id not in remaining and (record := self.seen_ids.get(old.id)):
                if not record.get("retired"):
                    record["retired"] = True
                    self._dirty = True
                if old.agency_group == "CONGRESS" and old.bill_ids and "legislative_stage" not in record:
                    self.index_bill(old)
        for item in kept:
            record = self.seen_ids.get(item.id)
            if record is None:
                record = self.seen_ids[item.id] = {
                    "url": item.url, "first_seen_at": item.fetched_at, "notified": False,
                    "pushed_channels": [], "retired": True,
                }
                self._dirty = True
            digest = _title_key(item)
            if record.get("title_hash") != digest:
                record["title_hash"] = digest
                self._dirty = True
            self._titles[digest] = item.id
            self._index_fr(item.id, item.fr_document_number, survivor=True)
            if item.bill_ids and (record.get("legislative_stage") != item.legislative_stage
                                  or record.get("bill_ids") != list(item.bill_ids)):
                self.index_bill(item)
        # Congress.gov reuses a URL. Compare only the final stage to avoid
        # dirtying the store on each subsequent repair.
        for url, key in {item.url: item.id for item in kept}.items():
            if self.seen_urls.get(url) != key:
                self.seen_urls[url] = key
                self._dirty = True
        # A removed copy may have already reached some of the survivor's channels.
        fr_survivors = {a.fr_document_number: a.id for a in kept if a.fr_document_number}
        for old in original:
            if old.id in remaining or old.id not in self.seen_ids:
                continue
            old_record = self.seen_ids[old.id]
            number = old.fr_document_number or old_record.get("document_number")
            if target := fr_survivors.get(number):
                for channel in old_record["pushed_channels"]:
                    self.mark_pushed(target, channel)
                continue
            for item in kept:
                if (old.legislative_stage == item.legislative_stage and
                        (old.url == item.url or _title_key(old) == _title_key(item)
                         or set(old.bill_ids).intersection(item.bill_ids))):
                    for channel in self.seen_ids[old.id]["pushed_channels"]:
                        self.mark_pushed(item.id, channel)
                    break

    def mark_pushed(self, key: str, channel: str) -> None:
        record = self.seen_ids[key]
        if channel not in record["pushed_channels"]:
            record["pushed_channels"].append(channel)
            record["notified"] = True
            self._dirty = True

    def is_poll_due(self, source: str, interval_hours: float | int, now: datetime) -> bool:
        stamp = self.source_polled_at.get(source)
        return stamp is None or (parse_date(now) - parse_date(stamp)).total_seconds() >= interval_hours * 3600

    def mark_polled(self, source: str, now: datetime) -> None:
        stamp = iso_utc(now)
        if stamp > self.source_polled_at.get(source, ""):
            self.source_polled_at[source] = stamp
            self._dirty = True

    def merge_from(self, other_dir: str | Path) -> bool:
        """Join delivery histories without reverting a formal FR URL to its filing."""
        other = StateStore(other_dir)
        changed = False
        for source, stamp in other.source_polled_at.items():
            if stamp > self.source_polled_at.get(source, ""):
                self.source_polled_at[source] = stamp
                changed = True
        for key, incoming in other.seen_ids.items():
            current = self.seen_ids.get(key)
            if current is None:
                self.seen_ids[key] = incoming
                changed = True
                continue
            merged = {**incoming, **current}
            merged["first_seen_at"] = min(current["first_seen_at"], incoming["first_seen_at"], key=parse_date)
            for field in ("pushed_channels", "bill_ids"):
                if field in merged:
                    merged[field] = list(dict.fromkeys([*current.get(field, []), *incoming.get(field, [])]))
            for field in ("notified", "retired", "vetoed"):
                if incoming.get(field):
                    merged[field] = True
            if incoming.get("merged_into") and not current.get("merged_into"):
                merged["merged_into"] = incoming["merged_into"]
            # Only the upgraded side knows both the old and new URL.
            if (key.startswith("fr-") and current["url"] != incoming["url"]
                    and other.seen_urls.get(current["url"]) == key
                    and self.seen_urls.get(incoming["url"]) != key):
                merged.update(url=incoming["url"], title_hash=incoming["title_hash"])
            if merged != current:
                self.seen_ids[key] = merged
                changed = True
        for bill, stages in other.bill_stages.items():
            if bill not in self.bill_stages:
                changed = True
            existing = self.bill_stages.setdefault(bill, [])
            for stage in stages:
                if stage not in existing:
                    existing.append(stage)
                    changed = True
        aliases = other.seen_urls | self.seen_urls
        if not changed and aliases == self.seen_urls:
            return False
        self._reindex(aliases)
        self._dirty = True
        return True

    def save(self, *, now: datetime | None = None) -> None:
        current = parse_date(now or datetime.now(timezone.utc))
        expired = {key for key, row in self.seen_ids.items()
                   if row.get("vetoed") and not row["notified"]
                   and current - parse_date(row["first_seen_at"]) > VETO_RETENTION}
        if expired:
            for key in expired:
                self.seen_ids.pop(key)
            self._reindex({url: key for url, key in self.seen_urls.items() if key not in expired})
            self._dirty = True
        if not self._dirty and self.path.exists():
            return
        write_json_atomic(self.path, {
            "schema_version": 1,
            "updated_at": iso_utc(current),
            "seen_ids": self.seen_ids,
            "seen_urls": self.seen_urls,
            "bill_stages": self.bill_stages,
            **({"source_polled_at": self.source_polled_at} if self.source_polled_at else {}),
        })
        self._dirty = False


@dataclass(frozen=True)
class OpsAlert:
    kind: str
    source: str
    consecutive_failures: int = 0
    last_error: str = ""


class SourceHealthStore:
    """Keep failure streaks and unacknowledged recoveries across CI jobs."""

    def __init__(self, state_dir: str | Path):
        self.path = Path(state_dir) / "health.json"
        self.failures = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}
        if not isinstance(self.failures, dict):
            raise ValueError("Invalid source health")

    def update(self, sources: Iterable[str], errors: dict[str, str]) -> None:
        self.evaluate(sources, errors)

    def save(self) -> None:
        write_json_atomic(self.path, self.failures)

    def merge_from(self, other_dir: str | Path) -> bool:
        """Preserve delivered alerts, including recoveries removed since the CI base."""
        other = SourceHealthStore(other_dir)
        base_path = Path(other_dir) / "health_base.json"
        base = json.loads(base_path.read_text("utf-8")) if base_path.exists() else {}
        before = self.failures.copy()
        for source in sorted(base.keys() | other.failures.keys()):
            local = other.failures.get(source)
            remote = self.failures.get(source)
            if local == base.get(source) or local == remote:
                continue
            if local is None:
                if remote == base[source]:
                    self.failures.pop(source)
                continue
            if not remote or remote == base.get(source):
                self.failures[source] = local
                continue
            # An acknowledged alert supersedes a stale pending copy. Preserve
            # any additional consecutive failures observed by either worker.
            newest = max((remote, local), key=lambda row: (
                parse_date(row.get("last_alerted_at") or "1970-01-01"),
                row.get("consecutive_failures", 0), bool(row.get("pending_alert"))))
            merged = newest.copy()
            streak = max((remote, local), key=lambda row: row.get("consecutive_failures", 0))
            if newest.get("consecutive_failures") and newest["consecutive_failures"] < streak["consecutive_failures"]:
                merged.update(consecutive_failures=streak["consecutive_failures"], last_error=streak.get("last_error", ""))
            self.failures[source] = merged
        return self.failures != before

    def evaluate(self, sources, errors, *, review=None, threshold: int | None = None,
                 cooldown_hours: int = 24, now: datetime | None = None, source_configs=None) -> None:
        """No LLM calls means no evidence of either an outage or a recovery."""
        before = self.failures.copy()
        checked = set(sources)
        errors = dict(errors)
        current = parse_date(now or datetime.now(timezone.utc))
        hard = False
        if review and review.total_calls:
            checked.add("_llm_review")
            hard = review.hard_auth_or_quota_error
            if hard or review.failed_calls == review.total_calls:
                errors["_llm_review"] = review.last_error
        for source in sorted(checked):
            old = self.failures.get(source, {})
            last = old.get("last_alerted_at")
            row = {"last_alerted_at": last} if last else {}
            if source in errors:
                count = old.get("consecutive_failures", 0) + 1
                error = errors[source]
                if not re.fullmatch(r"HTTP [0-9]{3}|[a-zA-Z][a-zA-Z0-9_]{0,63}", error):
                    error = "SourceError"
                row.update(consecutive_failures=count, last_error=error)
                llm = source == "_llm_review"
                due = not last or current - parse_date(last) >= timedelta(hours=cooldown_hours)
                config = (source_configs or {}).get(SOURCE_CONFIG.get(source, source), {})
                limit = config.get("failure_alert_threshold", threshold)
                reached = (hard or count >= 2) if llm else (limit is not None and count >= limit)
                if old.get("pending_alert", "").endswith("_down") or (threshold is not None and reached and due):
                    row["pending_alert"] = "llm_down" if llm else "source_down"
            elif last:
                kind = "llm_recovered" if source == "_llm_review" else "source_recovered"
                row.update(consecutive_failures=0, last_error="", pending_alert=kind)
            else:
                self.failures.pop(source, None)
                continue
            self.failures[source] = row
        if self.failures != before:
            self.save()

    def pending_alerts(self, *, sources: set[str] | None = None) -> list[OpsAlert]:
        # Only a new observation can start a reminder after cooldown. The
        # delivery job must not infer an outage just because time has passed.
        alerts = []
        for source, row in sorted(self.failures.items()):
            if source != "_llm_review" and sources is not None and source not in sources:
                continue
            if kind := row.get("pending_alert"):
                alerts.append(OpsAlert(kind, source, row["consecutive_failures"], row["last_error"]))
        return alerts

    def mark_alerted(self, alerts: Iterable[OpsAlert], *, now: datetime) -> None:
        changed = False
        for alert in alerts:
            if alert.kind.endswith("_recovered"):
                self.failures.pop(alert.source, None)
            else:
                row = self.failures[alert.source]
                row.pop("pending_alert", None)
                row["last_alerted_at"] = iso_utc(now)
            changed = True
        if changed:
            self.save()
