"""One notification is one article on one channel. Never expose a provider's error body."""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from ..models import EXTERNAL_AGENCIES, Article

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


def article_labels(article: Article | Mapping) -> ArticleLabels:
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
        if group == "WIKIRAN":
            prefix = "🕵️【开源调查·涉华】"
        elif group in EXTERNAL_AGENCIES:
            prefix = "📰【外媒·涉华】"
        else:
            prefix = "🔴【涉华】"
        original = "原文" if group in EXTERNAL_AGENCIES else "官方原文"
        focus = (item.get("china_focus_zh") or "").strip() or f"涉华主体和具体措施请核对{original}。"
    elif "GLOBAL_SANCTIONS_CONTROL" in matched:
        prefix = "🌐【全球制裁·管制】"
    else:
        prefix = "📌【合规提示】"
    return ArticleLabels(prefix + stage, stage, focus)


def original_label(article: Article) -> str:
    if article.agency_group == "WIKIRAN":
        return "打开 WikIran 调查原文"
    if article.agency_group in EXTERNAL_AGENCIES:
        return "打开外媒原文"
    return "打开官方原文"


def inspection_notice(article: Article) -> str:
    meta = article.source_metadata
    if meta.get("public_inspection") is True and meta.get("scheduled_publication_date"):
        return f"联邦公报提前公示，预计正式刊登日期 {meta['scheduled_publication_date']}"
    return ""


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
    ):
        env = os.environ if environ is None else environ
        prefix = self.channel.upper() + "_WEBHOOK_"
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
