"""One monitoring run. A receipt is persisted after each successful delivery."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .classifier import LLMReviewer, RulesEngine
from .collectors import collect_all
from .config import Settings
from .models import Article, SOURCE_CONFIG, deduplicate, parse_date
from .notifiers import NotificationOutcome, Notifier, build_notifiers
from .publisher import FeedBuilder, StateStore

logger = logging.getLogger(__name__)


@dataclass
class RunResult:
    collected: int = 0
    duplicates: int = 0
    candidates: int = 0
    hits: list[Article] = field(default_factory=list)
    attempted: int = 0
    deferred: int = 0
    retry_load_errors: int = 0
    outcomes: list[NotificationOutcome] = field(default_factory=list)


def select_sources(sources: Iterable[str] | None) -> set[str]:
    if sources is None:
        return set(SOURCE_CONFIG)
    names = set(sources)
    if not names or names.difference(SOURCE_CONFIG, SOURCE_CONFIG.values()):
        raise ValueError("Unknown source")
    return {s for s, family in SOURCE_CONFIG.items() if s in names or family in names}


def _send_pending(
    result: RunResult, store: StateStore, feed: FeedBuilder, now: datetime,
    selected: set[str], active: dict[str, Notifier], limit: int,
) -> None:
    fresh = {a.id: a for a in result.hits}
    queue = []
    for key, missing in store.pending(active, now=now):
        try:
            article = fresh.get(key) or feed.load_article(key)
        except (OSError, KeyError, ValueError, TypeError):
            logger.warning("补推归档读取失败，保留原有记录")
            result.retry_load_errors += 1
            continue
        if article.source in selected:
            queue.append((article, missing))

    # The cap counts distinct articles across channels. New hits precede old retries.
    queue.sort(key=lambda pair: (pair[0].id in fresh, pair[0].published_at), reverse=True)
    result.deferred = max(0, len(queue) - limit)
    for article, missing in queue[:limit]:
        result.attempted += 1
        for channel in missing:
            try:
                outcome = active[channel].send(article)
            except Exception as exc:
                # A transport error must neither leak a webhook URL nor stop other channels.
                outcome = NotificationOutcome(channel, failed=1, errors=[type(exc).__name__])
            result.outcomes.append(outcome)
            if outcome.sent:
                store.mark_pushed(article.id, channel)
                store.save(now=now)


def run_pipeline(
    settings: Settings, *, state_dir: str | Path = "data", feed_dir: str | Path = "feed",
    base_web_url: str | None = None, sources: Iterable[str] | None = None,
    since_days: int | None = None, max_notify_per_run: int | None = None,
    dry_run: bool = False, no_notify: bool = False, now: datetime | None = None,
    notifiers: Iterable[Notifier] | None = None,
) -> RunResult:
    """Dry runs only collect and screen. No-notify runs archive without sending this run."""
    now = parse_date(now or datetime.now(timezone.utc))
    selected = {s for s in select_sources(sources)
                if settings.rules["sources"][SOURCE_CONFIG[s]]["enabled"]}
    limit = (settings.rules["general"]["max_notify_per_run"]
             if max_notify_per_run is None else max_notify_per_run)
    if type(limit) is not int or limit < 0:
        raise ValueError("Invalid notification cap")
    if base_web_url is None:
        base_web_url = os.getenv("FEED_BASE_WEB_URL", "")
    store = StateStore(state_dir)
    feed = FeedBuilder(feed_dir, base_web_url)
    engine = RulesEngine(settings)
    reviewer = LLMReviewer(settings)
    collected = collect_all(settings, sources=selected, since_days=since_days, now=now)
    result = RunResult(collected=len(collected))
    distinct = deduplicate(collected)
    result.duplicates = len(collected) - len(distinct)
    for article in distinct:
        if store.is_seen(article):
            result.duplicates += 1
            continue
        rules = engine.classify(article)
        if rules.matched:
            result.candidates += 1
            if reviewer.review(article, rules)["decision"] == "keep":
                result.hits.append(article)

    result.hits.sort(key=lambda a: a.published_at, reverse=True)
    if dry_run:
        return result

    index = feed.publish(result.hits, now=now)
    for article in result.hits:
        store.record(article, now=now)
    store.save(now=now)
    if not no_notify:
        if notifiers is None:
            notifiers = build_notifiers(settings, base_web_url=index["base_web_url"])
        active = {n.channel: n for n in notifiers if n.enabled}
        if active:
            _send_pending(result, store, feed, now, selected, active, limit)
    return result
