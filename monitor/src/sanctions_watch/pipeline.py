"""One monitoring run. A receipt is persisted after each successful delivery."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .classifier import LLMReviewer, RulesEngine, StoryDeduplicator
from .collectors import (BISCommerceCollector, C4ADSCollector, ChainalysisCollector, CongressCollector,
                         DoDCollector, FedEnforcementCollector, OCCCollector, SayariCollector,
                         TRMLabsCollector, USCCCollector,
                         DOJCollector, FederalRegisterCollector, FinCENCollector, HouseCCPCollector,
                         ICIJCollector, IranWatchCollector, KharonCollector, MediaCollector, OCCRPCollector,
                         OFACCollector, StateDepartmentCollector, TheInsiderCollector, WhiteHouseCollector,
                         WikIranCollector, collect_all)
from .collectors.base import clean_text, default_client, empty_or_social, soup
from .collectors.congress import LAW_PACKAGE, PACKAGE, VERSION_STAGES, action_stage
from .collectors.federal_register import primary_agency, strip_fr_boilerplate
from .config import Settings
from .models import (AGENCY_LABELS, BANK_REGULATOR_AGENCIES, FR_AGENCIES, EXTERNAL_AGENCIES,
                     Article, LEGISLATIVE_STAGES, SOURCE_CONFIG,
                     RuleResult, deduplicate, make_related_coverage_entry, merge_related_coverage,
                     parse_date, source_authority_tier)
from .notifiers import DingTalkNotifier, NotificationOutcome, Notifier, build_notifiers
from .publisher import FeedBuilder, SourceHealthStore, StateStore
from .text_format import clean_english_punctuation_in_zh, clean_reason_zh, strip_invisible

logger = logging.getLogger(__name__)


@dataclass
class RunResult:
    collected: int = 0
    duplicates: int = 0
    merged: int = 0
    candidates: int = 0
    hits: list[Article] = field(default_factory=list)
    attempted: int = 0
    deferred: int = 0
    retry_load_errors: int = 0
    outcomes: list[NotificationOutcome] = field(default_factory=list)
    pending_notifications: bool = False
    ops_alerts_sent: int = 0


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


def _is_dingtalk(notifier) -> bool:
    # Mock(spec=DingTalkNotifier) spoofs __class__, so also check the concrete type.
    return isinstance(notifier, DingTalkNotifier) and issubclass(type(notifier), DingTalkNotifier)


def _dingtalk_notifier(notifiers) -> DingTalkNotifier | None:
    # Alerts and self-tests share one operations target, regardless of article mirrors.
    return next((n for n in notifiers if _is_dingtalk(n)), None)


def _send_pending(
    result: RunResult, store: StateStore, feed: FeedBuilder, now: datetime,
    selected: set[str], active: dict[str, Notifier], limit: int, settings: Settings,
    health: SourceHealthStore, *, no_notify: bool = False, ding_ops: DingTalkNotifier | None = None,
) -> None:
    min_congress = settings.rules["sources"]["congress"]["min_congress"]
    if ding_ops is None:
        ding_ops = _dingtalk_notifier(active.values())
    alerts = health.pending_alerts(sources=selected) if ding_ops and ding_ops.ops_enabled else []
    fresh = {a.id: a for a in result.hits}
    queue = []
    for key, missing in store.pending(active, now=now):
        try:
            article = fresh.get(key) or feed.load_article(key)
            if article.source not in selected:
                continue
            if article.is_congress_bill:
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
    if no_notify:
        result.pending_notifications = bool(queue or alerts or result.retry_load_errors)
        return

    def receipt(channel, ids, outcome):
        result.outcomes.append(outcome)
        if outcome.sent:
            for key in ids:
                store.mark_pushed(key, channel)
            store.save(now=now)

    ding_items: dict[str, list[Article]] = {k: [] for k, n in active.items() if _is_dingtalk(n)}
    result.deferred = max(0, len(queue) - limit)
    for article, missing in queue[:limit]:
        result.attempted += 1
        for channel in missing:
            if channel in ding_items:
                ding_items[channel].append(article)
                continue
            try:
                outcome = active[channel].send(article)
            except Exception as exc:
                # A transport error must neither leak a webhook URL nor stop other channels.
                outcome = NotificationOutcome(channel, failed=1, errors=[type(exc).__name__])
            receipt(channel, [article.id], outcome)
    for channel, items in ding_items.items():
        if not items:
            continue
        try:
            deliveries = active[channel].send_batch(items)
        except Exception as exc:
            deliveries = [([], NotificationOutcome(channel, failed=1, errors=[type(exc).__name__]))]
        for ids, outcome in deliveries:
            receipt(channel, ids, outcome)
    if alerts:
        try:
            fr = health.failures.get("federal_register", {})
            outcome = ding_ops.send_ops_alerts(alerts, federal_register_down=bool(
                fr.get("consecutive_failures") or not settings.rules["sources"]["federal_register"]["enabled"]))
        except Exception as exc:
            outcome = NotificationOutcome("dingtalk", failed=1, errors=[type(exc).__name__])
        result.outcomes.append(outcome)
        if outcome.sent:
            health.mark_alerted(alerts, now=now)
            result.ops_alerts_sent = len(alerts)
    result.pending_notifications = bool(
        result.retry_load_errors or len(alerts) > result.ops_alerts_sent
        or any(channel not in store.seen_ids[a.id]["pushed_channels"]
               for a, missing in queue for channel in missing))


_STAGE_ORDER = {stage: i for i, stage in enumerate(LEGISLATIVE_STAGES)}


def _ordered_key(article: Article) -> tuple[str, int]:
    return article.published_at, _STAGE_ORDER.get(article.legislative_stage, -1)


def _authority_key(article: Article) -> tuple[int, datetime, int, int, str]:
    return (
        source_authority_tier(article),
        parse_date(article.published_at),
        _STAGE_ORDER.get(article.legislative_stage, -1),
        -article.content_length,
        article.id,
    )


def _dedup_stories(
    settings: Settings, store: StateStore, feed: FeedBuilder, accepted: list[Article],
    *, dry_run: bool, now: datetime, result: RunResult,
) -> list[Article]:
    """Resolve cross-source duplicates in authority order and return modified parent archives."""
    if not accepted:
        return []
    ordered = sorted(accepted, key=_authority_key)
    max_related = settings.rules["story_dedup"]["max_related_coverage"]
    hits_by_id: dict[str, Article] = {}
    related_updates: dict[str, Article] = {}
    pool: dict[str, Article | dict] = {}
    with StoryDeduplicator(settings) as deduper:
        if deduper.enabled:
            for row in feed.read_index().get("items", []):
                pool[row["id"]] = row
        for article in ordered:
            if store.is_seen(article):
                result.duplicates += 1
                continue
            decision = deduper.evaluate(article, pool.values()) if deduper.enabled else None
            if decision and decision["relation"] == "SAME_EVENT_NO_NEW_INFO" and decision["matched_id"]:
                parent_id = decision["matched_id"]
                parent = hits_by_id.get(parent_id) or related_updates.get(parent_id)
                if parent is None:
                    try:
                        parent = feed.load_article(parent_id)
                    except (OSError, KeyError, ValueError, TypeError, AttributeError):
                        logger.warning("主条目读取失败，跨源报道降级为独立收录 %s -> %s", article.id, parent_id)
                        parent = None
                if parent is not None:
                    parent.related_coverage = merge_related_coverage(
                        parent.related_coverage,
                        [make_related_coverage_entry(article, relation="coverage")],
                        limit=max_related,
                    )
                    if parent.id not in hits_by_id:
                        related_updates[parent.id] = parent
                        pool[parent.id] = parent
                    if not dry_run:
                        store.record_merged(article, parent.id, now=now)
                    result.merged += 1
                    continue
            if decision and decision["relation"] == "SAME_EVENT_MATERIAL_UPDATE" and decision["matched_id"]:
                article.story_parent_id = decision["matched_id"]
                article.story_update_note_zh = decision["update_note_zh"]
            elif decision and decision["prior_report_ids"]:
                priors = []
                for prior_id in decision["prior_report_ids"]:
                    prior = hits_by_id.get(prior_id) or related_updates.get(prior_id)
                    if prior is None:
                        try:
                            prior = feed.load_article(prior_id)
                        except (OSError, KeyError, ValueError, TypeError, AttributeError):
                            continue
                    priors.append(make_related_coverage_entry(prior, relation="prior_report"))
                if priors:
                    article.related_coverage = merge_related_coverage(
                        article.related_coverage, priors, limit=max_related)
            store.record(article, now=now)
            result.hits.append(article)
            hits_by_id[article.id] = article
            pool[article.id] = article
    return list(related_updates.values())


def _review_batch(settings: Settings, candidates: list[tuple[Article, RuleResult]]
                  ) -> tuple[list[dict], LLMReviewer | None]:
    if not candidates:
        return [], None
    workers = settings.rules["llm_review"]["max_concurrency"]
    with LLMReviewer(settings) as reviewer:
        if len(candidates) > 1 and workers > 1:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                return list(pool.map(lambda pair: reviewer.review(*pair), candidates)), reviewer
        return [reviewer.review(*pair) for pair in candidates], reviewer


def _notification_scope(settings, sources, max_notify_per_run):
    selected = {s for s in select_sources(sources)
                if settings.rules["sources"][SOURCE_CONFIG[s]]["enabled"]}
    limit = (settings.rules["general"]["max_notify_per_run"]
             if max_notify_per_run is None else max_notify_per_run)
    if type(limit) is not int or limit < 0:
        raise ValueError("Invalid notification cap")
    return selected, limit


def _upgrade_inspection(feed: FeedBuilder, store: StateStore, key: str, article: Article) -> Article | None:
    """Refresh an earlier filing without changing its identity, review or receipts."""
    try:
        old = feed.load_article(key)
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        logger.warning("联邦公报归档读取失败，保留原有去重记录 %s", key)
        return None
    if (old.source != "federal_register" or old.source_metadata.get("public_inspection") is not True
            or (old.fr_document_number and old.fr_document_number != article.fr_document_number)):
        return None
    old.url, old.title, old.raw_category = article.url, article.title, article.raw_category
    if article.content_text.strip():
        old.content_text = article.content_text
        old.content_truncated = article.content_truncated
    if article.attachments:
        old.attachments = article.attachments
    old.source_metadata.update(article.source_metadata)
    old.source_metadata.update(public_inspection=False, previously_public_inspection=True,
                               formal_publication_date=article.published_at[:10])
    store.update_fr_url(old)
    return old


def _clean_review_fields(item: Article) -> bool:
    changed = False
    for key in ("ai_reason_zh", "china_focus_zh", "ai_summary_zh", "ai_translation_zh"):
        value = getattr(item, key)
        cleaned = (clean_reason_zh(value) if key == "ai_reason_zh"
                   else clean_english_punctuation_in_zh(strip_invisible(value)))
        if cleaned != value:
            setattr(item, key, cleaned)
            changed = True
    return changed


def _backfill_review(item: Article, reviewed: Article, decision: dict, *, promotion: bool = False) -> bool:
    """Copy only useful new text, never a timeout fallback or an empty field."""
    if decision["decision"] != "keep" or "未取得有效复核结果" in decision.get("reason_zh", ""):
        return False
    _clean_review_fields(reviewed)
    changed = _clean_review_fields(item)
    for key in ("ai_title_zh", "ai_translation_zh", "ai_summary_zh", "ai_reason_zh", "china_focus_zh"):
        value = getattr(reviewed, key)
        previous = getattr(item, key)
        if promotion and previous.strip() and key not in ("ai_reason_zh", "ai_translation_zh"):
            continue
        if value.strip() and value != previous:
            setattr(item, key, value)
            changed = True
    return changed


def run_pipeline(
    settings: Settings, *, state_dir: str | Path = "data", feed_dir: str | Path = "feed",
    base_web_url: str | None = None, sources: Iterable[str] | None = None,
    since_days: int | None = None, max_notify_per_run: int | None = None,
    dry_run: bool = False, no_notify: bool = False, now: datetime | None = None,
    notifiers: Iterable[Notifier] | None = None, force_poll: bool = False,
) -> RunResult:
    """Dry runs only collect and screen. No-notify runs archive without sending this run."""
    now = parse_date(now or datetime.now(timezone.utc))
    selected, limit = _notification_scope(settings, sources, max_notify_per_run)
    if base_web_url is None:
        base_web_url = os.getenv("FEED_BASE_WEB_URL", "")
    store = StateStore(state_dir)
    feed = FeedBuilder(feed_dir, base_web_url)
    engine = RulesEngine(settings)
    errors = {}
    source_configs = settings.rules["sources"]
    due_sources = selected.copy()
    throttled = set()
    if sources is None and not dry_run and not force_poll:
        for source in selected:
            interval = source_configs[SOURCE_CONFIG[source]].get("poll_interval_hours")
            if interval is None:
                continue
            if store.is_poll_due(source, interval, now):
                throttled.add(source)
            else:
                due_sources.remove(source)
    collected = collect_all(settings, sources=due_sources, since_days=since_days, now=now, errors_out=errors)
    for source in throttled:
        store.mark_polled(source, now=now)
    result = RunResult(collected=len(collected))
    distinct = deduplicate(collected)
    result.duplicates = len(collected) - len(distinct)
    if any(a.legislative_stage for a in distinct):
        _restore_bill_history(store, feed)
    # RSS is newest first. Apply earlier milestones before later ones even
    # when both are seen for the first time in the same collection window.
    candidates = []
    upgrades = []
    for article in sorted(distinct, key=_ordered_key):
        existing_id = store.find_id(article)
        if existing_id is not None:
            result.duplicates += 1
            if (not dry_run and article.fr_document_number and not article.source_metadata.get("public_inspection")
                    and not store.seen_ids[existing_id].get("retired")):
                if upgraded := _upgrade_inspection(feed, store, existing_id, article):
                    upgrades.append(upgraded)
            continue
        rules = engine.classify(article)
        if rules.matched:
            candidates.append((article, rules))
    result.candidates = len(candidates)
    # Review copies of upgrades in the same batch for health accounting. They
    # never enter hits or acquire new delivery records, even after a veto.
    missing = [item for item in upgrades if settings.llm_api_key
               and settings.rules["llm_review"]["enabled_when_api_key_present"]
               and item.content_text.strip() and (not item.ai_translation_zh.strip()
                                                   or "未取得有效复核结果" in item.ai_reason_zh)]
    supplements = []
    for item in missing:
        copy = deepcopy(item)
        rules = engine.classify(copy)
        if not rules.matched and item.match_tracks:
            rules = RuleResult(item.match_tracks, item.matched_rules, True, False)
        supplements.append((copy, rules))
    decisions, review = _review_batch(settings, candidates + supplements)
    for item, (reviewed, _), decision in zip(missing, supplements, decisions[len(candidates):]):
        _backfill_review(item, reviewed, decision, promotion=True)
    accepted = []
    for (article, _), decision in zip(candidates, decisions):
        if decision["decision"] == "keep":
            accepted.append(article)
        elif (not dry_run and decision["decision"] == "drop" and review is not None
              and article.id in review.llm_vetoed_ids):
            store.record_veto(article, now=now)

    related_updates = _dedup_stories(settings, store, feed, accepted, dry_run=dry_run, now=now, result=result)

    result.hits.sort(key=lambda a: a.published_at, reverse=True)
    if dry_run:
        return result

    archive_by_id: dict[str, Article] = {item.id: item for item in upgrades}
    for parent in related_updates:
        if existing := archive_by_id.get(parent.id):
            existing.related_coverage = merge_related_coverage(
                existing.related_coverage, parent.related_coverage,
                limit=settings.rules["story_dedup"]["max_related_coverage"])
        else:
            archive_by_id[parent.id] = parent
    for hit in result.hits:
        archive_by_id[hit.id] = hit
    archive = list(archive_by_id.values())
    index = feed.publish(archive, now=now) if archive else feed.read_index()
    if store.seen_ids or store.source_polled_at or store.path.exists():
        store.save(now=now)
    if notifiers is None:
        notifiers = build_notifiers(settings, base_web_url=base_web_url or index.get("base_web_url", ""))
    notifiers = list(notifiers)
    ding_ops = _dingtalk_notifier(notifiers)
    active = {n.channel: n for n in notifiers if n.enabled}
    health = SourceHealthStore(state_dir)
    checked = due_sources if settings.congress_api_key else due_sources - {"congress_api"}
    if not settings.nyt_api_key:
        checked = checked - {"nyt_api"}
    threshold = settings.rules["general"]["source_failure_alert_threshold"]
    ding = settings.rules["dingtalk"]
    alerts_enabled = bool(ding_ops and ding_ops.ops_enabled)
    health.evaluate(checked, errors, review=review, threshold=threshold if alerts_enabled else None,
                    source_configs=source_configs,
                    cooldown_hours=ding["ops_alert_cooldown_hours"], now=now)
    for source in sorted(checked.intersection(errors)):
        row = health.failures[source]
        alert_at = source_configs[SOURCE_CONFIG[source]].get("failure_alert_threshold", threshold)
        if row["consecutive_failures"] == alert_at:
            logger.warning("采集告警 %s 连续失败 %d 次，最近错误 %s", source, alert_at, row["last_error"])

    _send_pending(result, store, feed, now, selected, active, limit, settings, health,
                  no_notify=no_notify, ding_ops=ding_ops)
    return result


def notify_pending(
    settings: Settings, *, state_dir: str | Path = "data", feed_dir: str | Path = "feed",
    base_web_url=None, sources=None, max_notify_per_run=None, now=None, notifiers=None,
) -> RunResult:
    """Dispatch persisted articles and health events without collecting or reviewing."""
    now = parse_date(now or datetime.now(timezone.utc))
    selected, limit = _notification_scope(settings, sources, max_notify_per_run)
    feed = FeedBuilder(feed_dir)
    if notifiers is None:
        base = base_web_url or os.getenv("FEED_BASE_WEB_URL") or feed.read_index().get("base_web_url", "")
        notifiers = build_notifiers(settings, base_web_url=base)
    notifiers = list(notifiers)
    ding_ops = _dingtalk_notifier(notifiers)
    active = {n.channel: n for n in notifiers if n.enabled}
    result = RunResult()
    _send_pending(result, StateStore(state_dir), feed, now, selected, active, limit, settings,
                  SourceHealthStore(state_dir), ding_ops=ding_ops)
    return result


class MissingOpsWebhook(ValueError):
    """The operations test never falls back to a production channel."""


def run_ops_test(
    settings: Settings, *, state_dir: str | Path = "data", feed_dir: str | Path = "feed",
    base_web_url=None, preview_count=0, now=None, notifiers=None,
) -> list[NotificationOutcome]:
    """Read the current archive and health snapshot without touching delivery receipts."""
    if type(preview_count) is not int or preview_count < 0:
        raise ValueError("preview_count 必须为非负整数")
    feed = FeedBuilder(feed_dir)
    index = feed.read_index()
    if notifiers is None:
        base = base_web_url or os.getenv("FEED_BASE_WEB_URL") or index.get("base_web_url", "")
        notifiers = build_notifiers(settings, base_web_url=base)
    ding = _dingtalk_notifier(notifiers)
    if ding is None or not ding.ops_url:
        raise MissingOpsWebhook("未配置 DINGTALK_OPS_WEBHOOK_URL")
    items = index.get("items", [])
    failures = SourceHealthStore(state_dir).failures
    outcomes = [ding.send_ops_test(health_failures=failures, archive_count=len(items), now=now)]
    if preview_count and items:
        # FeedBuilder publishes the index in descending publication order.
        articles = [feed.load_article(row["id"]) for row in items[:preview_count]]
        outcomes.extend(outcome for _, outcome in ding.send_ops_preview(articles))
    return outcomes


def run_weekly_digest(
    settings: Settings, *, state_dir: str | Path = "data", feed_dir: str | Path = "feed",
    base_web_url=None, days=None, dry_run=False, now=None, notifiers=None,
) -> NotificationOutcome:
    config = settings.rules["dingtalk"]
    days = config["weekly_digest_days"] if days is None else days
    if type(days) is not int or days < 1:
        raise ValueError("Invalid digest days")
    end = parse_date(now or datetime.now(timezone.utc))
    start = end - timedelta(days=days)
    feed = FeedBuilder(feed_dir)
    index = feed.read_index()
    articles = [feed.load_article(row["id"]) for row in index.get("items", [])
                if start <= parse_date(row.get("fetched_at") or row["published_at"]) <= end]
    failures = SourceHealthStore(state_dir).failures
    if dry_run or (not articles and not config["weekly_heartbeat_when_empty"]):
        return NotificationOutcome("dingtalk")
    if notifiers is None:
        base = base_web_url or os.getenv("FEED_BASE_WEB_URL") or index.get("base_web_url", "")
        notifiers = build_notifiers(settings, base_web_url=base)
    for channel in notifiers:
        if channel.channel == "dingtalk" and channel.enabled:
            return channel.send_weekly_digest(
                articles, start_dt=start, end_dt=end, health_failures=failures,
                heartbeat_when_empty=config["weekly_heartbeat_when_empty"])
    return NotificationOutcome("dingtalk")


@dataclass
class RepairResult:
    removed: int = 0
    repaired: int = 0
    translated: int = 0


def _refetch(settings: Settings, article: Article, client) -> tuple[str, list[dict]]:
    source, url, meta = article.source, article.url, article.source_metadata
    if source in MediaCollector.sources:
        return article.content_text, article.attachments
    if source == "wikiran":
        _, body, files = WikIranCollector(settings, client=client).detail(url)
        return body, files
    if source in OFACCollector.sources:
        return OFACCollector(settings, client=client)._detail(source, url)
    if source in FinCENCollector.sources:
        return FinCENCollector(settings, client=client)._read(source, url, article.title, soup(""), url)
    if source == "bis_news":
        return BISCommerceCollector(settings, client=client).detail(url)
    if source == "state_rss":
        return StateDepartmentCollector(settings, client=client).detail(url)
    if source == "whitehouse_rss":
        return WhiteHouseCollector(settings, client=client).detail(url)
    if source == "doj_api":
        if not empty_or_social(article.content_text):
            return article.content_text, article.attachments
        return DOJCollector(settings, client=client).detail(url)
    if source == "doj_news":
        if not DOJCollector.needs_detail(article.title, article.content_text):
            return article.content_text, article.attachments
        return DOJCollector(settings, client=client).detail(url)
    for collector_type in (KharonCollector, HouseCCPCollector, IranWatchCollector, C4ADSCollector,
                           OCCRPCollector, ICIJCollector, TheInsiderCollector, OCCCollector,
                           FedEnforcementCollector, USCCCollector, TRMLabsCollector,
                           ChainalysisCollector, SayariCollector):
        if source in collector_type.sources:
            return collector_type(settings, client=client).detail(url)
    if source == "dod_rss":
        return DoDCollector(settings, client=client).detail(
            source, article.title, url, meta.get("description", ""), list(article.attachments))
    if source == "federal_register":
        collector = FederalRegisterCollector(settings, client=client)
        if meta.get("public_inspection") is True:
            pdf = next((a["url"] for a in article.attachments
                        if "pdf" in a.get("label", "").lower() or ".pdf" in a["url"].lower()), "")
            return collector.pi_text(meta.get("raw_text_url"), pdf), article.attachments
        response = collector.get(meta.get("body_html_url") or url)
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
    original = []
    retired_legacy_ids = []
    for row in index["items"]:
        if row.get("agency_group") not in AGENCY_LABELS:
            retired_legacy_ids.append(row["id"])
            continue
        original.append(feed.load_article(row["id"]))
    eligible = []
    rules = {}
    legacy = set()
    with ExitStack() as stack:
        client = None
        for item in original:
            meta = item.source_metadata
            if item.is_congress_bill:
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
            review_changed = _clean_review_fields(item)
            if before != item.content_text or review_changed:
                result.repaired += 1
            match = engine.classify(item)
            if match.matched:
                rules[item.id] = match
                eligible.append(item)

    # Prefer an existing milestone archive over a v1 package copy on equal content.
    kept = deduplicate(sorted(eligible, key=lambda item: item.id in legacy))
    result.removed = len(original) + len(retired_legacy_ids) - len(kept)
    if dry_run:
        return result
    if settings.llm_api_key and settings.rules["llm_review"]["enabled_when_api_key_present"]:
        allowed = settings.rules["llm_review"]["allow_llm_drop_for_sources"]
        strict_review = {
            item.id for item in kept if rules[item.id].gray_zone and (
                item.agency_group in EXTERNAL_AGENCIES or item.agency_group in BANK_REGULATOR_AGENCIES
                or item.source == "uscc_research")
        }
        missing = [item for item in kept if item.id in strict_review or not item.ai_translation_zh.strip()
                   or "未取得有效复核结果" in item.ai_reason_zh
                   or (item.is_china_related and (not item.china_focus_zh.strip()
                       or "规则检测到涉华线索" in item.china_focus_zh
                       or "未载明具体中国大陆或香港实体的完整名称" in item.china_focus_zh))]
        # Review copies so a failed request cannot erase earlier translations.
        candidates = [(deepcopy(item), rules[item.id]) for item in missing]
        decisions, review = _review_batch(settings, candidates)
        vetoed = set()
        for item, (reviewed, _), decision in zip(missing, candidates, decisions):
            if ((item.id in strict_review or item.source in allowed)
                    and review is not None and item.id in review.llm_vetoed_ids):
                vetoed.add(item.id)
                if item.id not in store.seen_ids:
                    store.record_veto(item, now=now)
            elif _backfill_review(item, reviewed, decision):
                result.translated += 1
        kept = [item for item in kept if item.id not in vetoed]
        result.removed += len(vetoed)
    ordered = sorted(kept, key=_ordered_key)
    prior = set()
    for item in ordered:
        if item.bill_ids:
            item.is_stage_update |= bool(prior.intersection(item.bill_ids))
            prior.update(item.bill_ids)
    store.reconcile(original, ordered)
    for legacy_id in retired_legacy_ids:
        if (record := store.seen_ids.get(legacy_id)) and not record.get("retired"):
            record["retired"] = True
            store._dirty = True
    feed.publish(kept, now=now, replace_index=True)
    store.save(now=now)
    return result
