"""One monitoring run. A receipt is persisted after each successful delivery."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .classifier import LLMReviewer, RulesEngine
from .collectors import (BISCommerceCollector, CongressCollector, DoDCollector,
                         FederalRegisterCollector, FinCENCollector, OFACCollector, collect_all)
from .collectors.base import clean_text, default_client, empty_or_social, soup
from .collectors.congress import LAW_PACKAGE, PACKAGE, VERSION_STAGES, action_stage
from .collectors.federal_register import primary_agency, strip_fr_boilerplate
from .config import Settings
from .models import (AGENCY_LABELS, FR_AGENCIES, Article, LEGISLATIVE_STAGES, SOURCE_CONFIG,
                     RuleResult, deduplicate, parse_date)
from .notifiers import NotificationOutcome, Notifier, build_notifiers
from .publisher import FeedBuilder, SourceHealthStore, StateStore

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


def _restore_stage(article: Article) -> bool:
    """Read the v1 collector's original version/action without changing the archived ID."""
    metadata = article.source_metadata
    if article.source in ("govinfo_bills", "govinfo_plaw"):
        law = article.source == "govinfo_plaw"
        match = (LAW_PACKAGE if law else PACKAGE).search(
            f"{metadata.get('packageId', '')} {article.url}")
        if match:
            kind = "plaw" if law else match["kind"].lower()
            metadata.setdefault("bill_id", f"{match['congress']}-{kind}-{match['number']}")
            metadata.setdefault("congress", int(match["congress"]))
            metadata.setdefault("version", "publ" if law else match["version"].lower())
    if article.legislative_stage:
        return True
    if article.source == "govinfo_bills":
        version = metadata.get("version") or article.raw_category
        article.legislative_stage = VERSION_STAGES.get(version.lower(), "")
        known = bool(version)
    elif article.source == "govinfo_plaw":
        article.legislative_stage = "SIGNED_INTO_LAW"
        known = True
    elif article.source == "congress_api":
        action = metadata.get("latest_action") or metadata.get("latestAction") or {}
        text = action if isinstance(action, str) else action.get("text") or ""
        article.legislative_stage = action_stage(text)
        known = bool(text)
    else:
        return False
    article.legislative_stage_label = LEGISLATIVE_STAGES.get(article.legislative_stage, "")
    return known


def _restore_bill_history(store: StateStore, feed: FeedBuilder) -> None:
    # A v1 Congress.gov receipt stores only a URL reused by every subsequent stage.
    for key, record in store.seen_ids.items():
        if "legislative_stage" in record or not key.startswith(("govinfo-", "congress-")):
            continue
        try:
            old = feed.load_article(key)
            if _restore_stage(old):
                store.index_bill(old)
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            logger.warning("旧法案归档读取失败，保留原有去重记录")


def _send_pending(
    result: RunResult, store: StateStore, feed: FeedBuilder, now: datetime,
    selected: set[str], active: dict[str, Notifier], limit: int, min_congress: int,
) -> None:
    fresh = {a.id: a for a in result.hits}
    queue = []
    for key, missing in store.pending(active, now=now):
        try:
            article = fresh.get(key) or feed.load_article(key)
            if article.source not in selected:
                continue
            if article.agency_group == "CONGRESS":
                _restore_stage(article)
                if (not article.legislative_stage
                        or int(article.source_metadata.get("congress", min_congress)) < min_congress):
                    continue
            queue.append((article, missing))
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            logger.warning("补推归档读取失败，保留原有记录")
            result.retry_load_errors += 1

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


_STAGE_ORDER = {stage: i for i, stage in enumerate(LEGISLATIVE_STAGES)}


def _ordered_key(article: Article) -> tuple[str, int]:
    return article.published_at, _STAGE_ORDER.get(article.legislative_stage, -1)


def _review_batch(settings: Settings, candidates: list[tuple[Article, RuleResult]]) -> list[dict]:
    if not candidates:
        return []
    workers = settings.rules["llm_review"]["max_concurrency"]
    with LLMReviewer(settings) as reviewer:
        if len(candidates) > 1 and workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                return list(pool.map(lambda pair: reviewer.review(*pair), candidates))
        return [reviewer.review(*pair) for pair in candidates]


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
    errors = {}
    collected = collect_all(settings, sources=selected, since_days=since_days, now=now, errors_out=errors)
    if not dry_run:
        health = SourceHealthStore(state_dir)
        checked = selected if settings.congress_api_key else selected - {"congress_api"}
        health.update(checked, errors)
        threshold = settings.rules["general"]["source_failure_alert_threshold"]
        for source in sorted(checked.intersection(errors)):
            count = health.failures[source]["consecutive_failures"]
            if count == threshold:
                logger.warning("采集告警 %s 连续失败 %d 次，最近错误 %s", source, count, errors[source])
    result = RunResult(collected=len(collected))
    distinct = deduplicate(collected)
    result.duplicates = len(collected) - len(distinct)
    if any(a.legislative_stage for a in distinct):
        _restore_bill_history(store, feed)
    # RSS is newest first. Apply earlier milestones before later ones even
    # when both are seen for the first time in the same collection window.
    candidates = []
    for article in sorted(distinct, key=_ordered_key):
        if store.is_seen(article):
            result.duplicates += 1
            continue
        rules = engine.classify(article)
        if rules.matched:
            candidates.append((article, rules))
    result.candidates = len(candidates)
    decisions = _review_batch(settings, candidates)
    for (article, _), decision in zip(candidates, decisions):
        if decision["decision"] == "keep":
            if store.is_seen(article):
                result.duplicates += 1
                continue
            store.record(article, now=now)
            result.hits.append(article)

    result.hits.sort(key=lambda a: a.published_at, reverse=True)
    if dry_run:
        return result

    index = feed.publish(result.hits, now=now)
    store.save(now=now)
    if not no_notify:
        if notifiers is None:
            notifiers = build_notifiers(settings, base_web_url=index["base_web_url"])
        active = {n.channel: n for n in notifiers if n.enabled}
        if active:
            _send_pending(result, store, feed, now, selected, active, limit,
                          settings.rules["sources"]["congress"]["min_congress"])
    return result


@dataclass
class RepairResult:
    removed: int = 0
    repaired: int = 0
    translated: int = 0


def _refetch(settings: Settings, article: Article, client) -> tuple[str, list[dict]]:
    source, url, meta = article.source, article.url, article.source_metadata
    if source in OFACCollector.sources:
        return OFACCollector(settings, client=client)._detail(source, url)
    if source in FinCENCollector.sources:
        return FinCENCollector(settings, client=client)._read(source, url, article.title, soup(""), url)
    if source == "bis_news":
        return BISCommerceCollector(settings, client=client).detail(url)
    if source == "dod_rss":
        return DoDCollector(settings, client=client).detail(
            source, article.title, url, meta.get("description", ""), list(article.attachments))
    if source == "federal_register":
        response = FederalRegisterCollector(settings, client=client).get(meta.get("body_html_url") or url)
        page = soup(response.text)
        return strip_fr_boilerplate(clean_text(page.select_one("article, main") or page)), []
    collector = CongressCollector(settings, client=client)
    if source == "congress_api" and settings.congress_api_key and meta.get("bill_id"):
        path = "/".join(meta["bill_id"].split("-"))
        return collector._summary({}, path), []
    return collector.govinfo_text(url), []


def _repair_text(settings: Settings, article: Article, client) -> None:
    try:
        text, links = _refetch(settings, article, client)
        if empty_or_social(text):
            raise ValueError("No body")
    except Exception as exc:
        logger.warning("正文重抓失败 %s %s", article.id, type(exc).__name__)
        return
    limit = settings.rules["general"]["max_content_chars"]
    article.content_text = text[:limit]
    article.content_truncated = len(text) > limit
    files = {link["url"]: link for link in article.attachments + links}
    article.attachments = list(files.values())


def repair_feed(
    settings: Settings, *, state_dir: str | Path = "data", feed_dir: str | Path = "feed",
    base_web_url: str | None = None, dry_run: bool = False, now: datetime | None = None,
) -> RepairResult:
    """Rebuild only the active listing. A preview performs no network or disk writes."""
    feed = FeedBuilder(feed_dir, base_web_url or "")
    index = feed.read_index()
    result = RepairResult()
    if not index:
        return result
    store = StateStore(state_dir)
    engine = RulesEngine(settings)
    original = [feed.load_article(row["id"]) for row in index["items"]]
    eligible = []
    rules = {}
    legacy = set()
    with ExitStack() as stack:
        client = None
        for item in original:
            meta = item.source_metadata
            if item.agency_group == "CONGRESS":
                if not item.legislative_stage:
                    legacy.add(item.id)
                _restore_stage(item)
                minimum = settings.rules["sources"]["congress"]["min_congress"]
                if not item.legislative_stage or int(meta.get("congress", minimum)) < minimum:
                    continue
            before = item.content_text
            if item.source == "federal_register":
                slugs = [a.get("slug") if isinstance(a, dict) else a for a in meta.get("agencies") or []]
                if primary := primary_agency(slugs, settings.rules["sources"]["federal_register"]["agencies"]):
                    meta["primary_slug"] = primary
                    item.agency_group = FR_AGENCIES[primary]
                    item.agency_label = AGENCY_LABELS[item.agency_group]
                item.content_text = strip_fr_boilerplate(before)
                if meta.get("abstract"):
                    meta["abstract"] = strip_fr_boilerplate(meta["abstract"])
            if not dry_run and empty_or_social(item.content_text):
                if client is None:
                    client = stack.enter_context(default_client())
                _repair_text(settings, item, client)
            if before != item.content_text:
                result.repaired += 1
            match = engine.classify(item)
            if match.matched:
                rules[item.id] = match
                eligible.append(item)

    # Prefer an existing milestone archive over a v1 package copy on equal content.
    kept = deduplicate(sorted(eligible, key=lambda item: item.id in legacy))
    result.removed = len(original) - len(kept)
    if dry_run:
        return result
    if settings.llm_api_key and settings.rules["llm_review"]["enabled_when_api_key_present"]:
        missing = [item for item in kept if not item.ai_translation_zh.strip()
                   or "未取得有效复核结果" in item.ai_reason_zh]
        # A failed or vetoed backfill must not erase earlier translations or rule hits.
        candidates = [(deepcopy(item), rules[item.id]) for item in missing]
        decisions = _review_batch(settings, candidates)
        for item, (reviewed, _), decision in zip(missing, candidates, decisions):
            if decision["decision"] != "keep" or not reviewed.ai_translation_zh.strip():
                continue
            for key in ("ai_title_zh", "ai_translation_zh", "ai_summary_zh", "ai_reason_zh", "china_focus_zh"):
                if value := getattr(reviewed, key):
                    setattr(item, key, value)
            result.translated += 1
    ordered = sorted(kept, key=_ordered_key)
    prior = set()
    for item in ordered:
        if item.bill_ids:
            item.is_stage_update |= bool(prior.intersection(item.bill_ids))
            prior.update(item.bill_ids)
    store.reconcile(original, ordered)
    feed.publish(kept, now=now, replace_index=True)
    store.save(now=now)
    return result
