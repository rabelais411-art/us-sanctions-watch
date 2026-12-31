"""One notification is one article on one channel. Never expose a provider's error body."""

from __future__ import annotations

import os
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from urllib.parse import urlsplit

import httpx

from ..classifier.rules_engine import _CHINESE_BANK, _CHINESE_COMPANY, _ChinaSignals
from ..config import Settings, load_config
from ..models import (AGENCY_SHORT_LABELS, CONGRESS_INVESTIGATIONS, EXTERNAL_AGENCIES,
                      MEDIA_AGENCIES, OFFICIAL_AGENCIES, OSINT_AGENCIES, SOURCE_LABELS, Article)
from ..text_format import clean_english_punctuation_in_zh, strip_invisible

TRACK_LABELS = {
    "CHINA_SANCTIONS": "涉华焦点",
    "GLOBAL_SANCTIONS_CONTROL": "全球制裁·管制",
    "GLOBAL_SANCTIONS_GUIDANCE": "合规提示·分析",
}


@dataclass(frozen=True)
class ArticleLabels:
    prefix: str
    stage: str
    focus: str


@lru_cache(maxsize=1)
def _default_signals() -> _ChinaSignals:
    return _ChinaSignals(load_config(environ={}).rules)


def is_incidental_china(article: Article | Mapping, settings: Settings | None = None) -> bool:
    """Only suppress mentions when the review explicitly describes a group reference."""
    item = vars(article) if isinstance(article, Article) else article
    if item.get("agency_group") not in OFFICIAL_AGENCIES or not (
        item.get("is_china_related") or "CHINA_SANCTIONS" in item.get("match_tracks", ())
    ):
        return False
    focus = item.get("china_focus_zh") or ""
    if not (re.search(r"未载明具体中国|未点名任何中国", focus)
            and re.search(r"D\s*[:：]\s*5(?!\d)|国家组|并列", focus, re.I)):
        return False
    signals = _ChinaSignals(settings.rules) if settings else _default_signals()
    headline = signals.mask(f"{item.get('title', '')}\n{item.get('ai_title_zh', '')}")
    if re.search(r"中国|涉华|对华|中资|中企|香港|澳门|新疆|北京|上海|深圳|广州", headline):
        return False
    if any(pattern.search(headline) for pattern in signals.standard):
        return False
    # Full articles and older index rows expose different amounts of evidence.
    evidence = "\n".join((headline, item.get("raw_category", ""),
                          item.get("content_text") or item.get("content_excerpt", ""),
                          *item.get("matched_rules", ())))
    return not any(pattern.search(evidence)
                   for pattern in (*signals.precise, _CHINESE_COMPANY, _CHINESE_BANK))


def _is_removal(item: Mapping) -> bool:
    en = item.get("title", "")
    zh = item.get("ai_title_zh", "")
    return bool((re.search(r"\b(?:removal of|removed from|delist(?:s|ed|ings?)?|unblocking)\b", en, re.I)
                 and not re.search(r"\b(?:additions?|designations? and)\b", en, re.I))
                or (re.search(r"移出|移除|解除封锁", zh) and not re.search(r"列入|增列", zh)))


def is_congress_investigation(article: Article | Mapping) -> bool:
    item = vars(article) if isinstance(article, Article) else article
    return item.get("source") in CONGRESS_INVESTIGATIONS or bool(
        item.get("source_metadata", {}).get("congress_investigation"))


def article_labels(article: Article | Mapping, settings: Settings | None = None) -> ArticleLabels:
    """Use the same badges for notifications, full articles and legacy index rows."""
    item = vars(article) if isinstance(article, Article) else article
    matched = item["match_tracks"]
    stage = ""
    if label := item.get("legislative_stage_label"):
        status = "立法推进" if item.get("is_stage_update") else "立法环节"
        stage = f"【{status}：{label}】"
    focus = ""
    if item.get("is_china_related") or "CHINA_SANCTIONS" in matched:
        group = item.get("agency_group")
        if group in OSINT_AGENCIES:
            prefix = "🕵️【开源调查·涉华】"
        elif group in MEDIA_AGENCIES:
            prefix = "📰【外媒·涉华】"
        else:
            prefix = "🔴【涉华】"
        original = "原文" if group in EXTERNAL_AGENCIES else "官方原文"
        focus = (item.get("china_focus_zh") or "").strip() or f"涉华主体和具体措施请核对{original}。"
    elif "GLOBAL_SANCTIONS_CONTROL" in matched:
        prefix = "🌐【全球制裁·管制】"
    else:
        prefix = "📌【合规提示】"
    if is_congress_investigation(item):
        prefix += "【USCC研究报告】" if item.get("source") == "uscc_research" else "【国会调查函】"
    if (item.get("story_update_note_zh") or "").strip():
        prefix += "【进展更新】"
    if _is_removal(item):
        prefix += "【清单移除】"
    if is_incidental_china(item, settings):
        prefix += "【附带提及】"
    if item.get("source_metadata", {}).get("public_inspection") or "提前公示" in item.get("raw_category", ""):
        prefix += "【提前公示】"
    return ArticleLabels(prefix + stage, stage, focus)


def source_domain(url: str) -> str:
    if not isinstance(url, str) or not url:
        return ""
    try:
        parts = urlsplit(url)
        _ = parts.port  # urlsplit validates the port only on access.
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return ""
    return host if not re.search(r"[\s<>\\]", host) else ""


def source_display(article: Article | Mapping) -> str:
    item = vars(article) if isinstance(article, Article) else article
    source = item.get("source") or ""
    label = SOURCE_LABELS.get(source, source)
    domain = source_domain(item.get("url", ""))
    return f"{label} ({domain})" if label and domain else label or domain


def original_label(article: Article) -> str:
    if article.agency_group in OSINT_AGENCIES:
        name = "Iran Watch" if article.agency_group == "IRANWATCH" else AGENCY_SHORT_LABELS[article.agency_group]
        label = f"打开 {name} 调查原文"
    elif article.agency_group in MEDIA_AGENCIES:
        label = "打开外媒原文"
    else:
        label = "打开官方原文"
    domain = source_domain(article.url)
    return f"{label}（{domain}）" if domain else label


def inspection_notice(article: Article) -> str:
    meta = article.source_metadata
    if meta.get("public_inspection") is True and meta.get("scheduled_publication_date"):
        return f"联邦公报提前公示，预计正式刊登日期 {meta['scheduled_publication_date']}"
    return ""


def story_update_notice(article: Article | Mapping) -> str:
    item = vars(article) if isinstance(article, Article) else article
    note = (item.get("story_update_note_zh") or "").strip()
    return clean_english_punctuation_in_zh(strip_invisible(note)).strip() if note else ""


def related_coverage_summary(article: Article | Mapping) -> str:
    item = vars(article) if isinstance(article, Article) else article
    coverage = item.get("related_coverage") or ()
    if not coverage:
        return ""
    labels = list(dict.fromkeys(
        str(row.get("agency_label") or row.get("agency_group") or "").strip()
        for row in coverage if isinstance(row, Mapping) and (row.get("agency_label") or row.get("agency_group"))
    ))
    if not labels:
        return ""
    relations = {row.get("relation", "coverage") for row in coverage if isinstance(row, Mapping)}
    if relations == {"prior_report"}:
        head = "此前媒体/调查相关报道"
    elif "prior_report" in relations:
        head = "同期及此前其他信源"
    else:
        head = "同期其他信源"
    shown = "、".join(labels[:5])
    extra = f"等 {len(labels)} 家" if len(labels) > 5 else ""
    return f"{head}：{shown}{extra}（详见云端全文）"


def tracks(article: Article) -> str:
    return " · ".join(TRACK_LABELS[track] for track in article.match_tracks)


def web_url(value: str) -> str:
    """Reject active schemes, keeping the original query of signed attachment links."""
    try:
        parts = urlsplit(value)
        if parts.scheme in {"https", "http"} and parts.hostname and parts.username is None:
            return value
    except ValueError:
        pass
    return ""


@dataclass
class NotificationOutcome:
    channel: str
    sent: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)


class Notifier(ABC):
    channel: str
    enabled: bool

    def send(self, article: Article) -> NotificationOutcome:
        return self._send(article)

    def send_test(self) -> NotificationOutcome:
        return self._send(None)

    def _send(self, article: Article | None) -> NotificationOutcome:
        result = NotificationOutcome(self.channel)
        if not self.enabled:
            return result
        try:
            warning = self._deliver(article)
        except Exception as exc:
            # Transport exceptions can embed signed URLs, credentials and recipients.
            result.failed = 1
            result.errors.append(f"HTTP {exc.response.status_code}"
                                 if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__)
        else:
            result.sent = 1
            if warning:
                result.errors.append(warning)
        return result

    @abstractmethod
    def _deliver(self, article: Article | None) -> str | None:
        """Deliver an article or a connectivity test. Return any nonfatal warning."""


class WebhookRejected(Exception):
    """An HTTP 200 can still carry a provider-side rejection."""


class WebhookNotifier(Notifier):
    status_keys: tuple[str, ...]

    def __init__(
        self, *, environ: Mapping[str, str] | None = None,
        base_web_url: str | None = None, client: httpx.Client | None = None,
        env_prefix: str | None = None,
    ):
        env = os.environ if environ is None else environ
        prefix = self.channel.upper() + "_WEBHOOK_" if env_prefix is None else env_prefix
        self.url = env.get(prefix + "URL", "").strip()
        self.secret = env.get(prefix + "SECRET", "").strip()
        self.enabled = bool(self.url)
        self.client = client
        base = base_web_url or env.get("FEED_BASE_WEB_URL", "")
        self.base_web_url = web_url(base.strip().rstrip("/"))

    def links(self, article: Article) -> list[tuple[str, str]]:
        links = [(original_label(article), article.url)]
        if self.base_web_url:
            links.append(("查看云端完整原文页", f"{self.base_web_url}/{article.web_archive_path}"))
        return links

    def _post(self, url: str, payload: dict) -> None:
        post = self.client.post if self.client is not None else httpx.post
        response = post(url, json=payload, timeout=20, follow_redirects=False)
        response.raise_for_status()
        data = response.json()
        codes = [data[key] for key in self.status_keys if key in data] if isinstance(data, dict) else []
        if not codes or any(str(code) != "0" for code in codes):
            raise WebhookRejected
