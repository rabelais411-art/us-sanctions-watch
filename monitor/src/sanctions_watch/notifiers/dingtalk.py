"""Signed DingTalk delivery with rate limiting and legacy Markdown support."""

from __future__ import annotations

import base64
import hmac
import os
import re
import time
from datetime import datetime, timedelta, timezone
from threading import Lock
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx

from ..config import DINGTALK_DEFAULTS
from ..models import AGENCY_SHORT_LABELS, EXTERNAL_AGENCIES, Article
from .base import (NotificationOutcome, WebhookNotifier, WebhookRejected, article_labels,
                   is_congress_investigation, is_incidental_china, source_display, tracks)
from .dingtalk_cards import (_LIMIT, _card, _home, _markdown, _shorten, _size, build_article_payload,
                             build_burst_digest_payload, build_ops_alert_payload,
                             build_ops_test_payload, build_weekly_digest_payload)


_TRANSLATION_LABEL = "**中文译文**\n\n"
_NOTICE = "译文较长，点击下方查看云端全文阅读完整中英对照。"
_BEIJING = timezone(timedelta(hours=8))


def _in_quiet_hours(window: str, now: datetime | None = None) -> bool:
    if not window:
        return False
    local = (now.astimezone(_BEIJING) if now else datetime.now(_BEIJING)).strftime("%H:%M")
    start, end = window.split("-")
    return start <= local < end if start <= end else local >= start or local < end


def _message(article: Article, links: list[tuple[str, str]]) -> dict:
    labels = article_labels(article)
    zh = " ".join(article.ai_title_zh.split())
    headline = f"{labels.prefix} {zh or article.title}"
    title = f"{labels.prefix} {AGENCY_SHORT_LABELS[article.agency_group]} · {zh or article.title}"[:240]
    parts = {"title": "### " + _markdown(headline)}
    if zh:
        parts["original"] = "原标题：" + _markdown(article.title)
    parts["meta"] = f"**{article.agency_label}** · {article.published_at} · {tracks(article)}"
    if labels.stage:
        parts["meta"] += f" · **{_markdown(labels.stage)}**"
    parts["meta"] += f"\n\n来源：{_markdown(source_display(article))}"
    if labels.focus:
        parts["focus"] = "**涉华专项标注**\n\n" + _markdown(labels.focus, multiline=True)
    if article.ai_summary_zh.strip():
        parts["guide"] = "**中文导读**\n\n" + _markdown(article.ai_summary_zh)
    translation = _markdown(article.ai_translation_zh, multiline=True)
    if translation.strip():
        parts["translation"] = _TRANSLATION_LABEL + translation
    if article.content_excerpt:
        parts["excerpt"] = "**英文原文摘录**\n\n" + _markdown(article.content_excerpt, multiline=True)
    footer = []
    for label, url in links:
        link = quote(url, safe=":/?&=%+#@!$'*,;")
        footer.append(f"[{label}]({link})")
    if footer:
        parts["links"] = " · ".join(footer)

    def payload() -> dict:
        return {"msgtype": "markdown", "markdown": {"title": title, "text": "\n\n".join(parts.values())}}

    result = payload()
    excess = _size(result) - _LIMIT
    if excess <= 0:
        return result
    suffix = "…\n\n" + (_NOTICE if len(links) > 1 else "译文较长，请查看官方原文。")
    if "translation" in parts and _size(translation) > _size(suffix):
        parts["translation"] = _TRANSLATION_LABEL + _shorten(translation, excess, suffix)
        result = payload()
        if _size(result) <= _LIMIT:
            return result

    # Shorten the focus only after the translation, guide and titles. Never
    # truncate the stage, original excerpt or links.
    keys = [key for key in ("guide", "original", "title") if key in parts]
    keys.sort(key=lambda k: _size(parts[k]), reverse=True)
    if "focus" in parts:
        keys.append("focus")
    for key in keys:
        excess = _size(result) - _LIMIT
        parts[key] = _shorten(parts[key], excess, "…", minimum=96)
        result = payload()
        if _size(result) <= _LIMIT:
            return result
    raise ValueError("DingTalk links exceed message budget")


class DingTalkNotifier(WebhookNotifier):
    channel = "dingtalk"
    status_keys = ("errcode",)

    def __init__(self, *, environ=None, base_web_url=None, client=None, dingtalk_config=None,
                 clock=time.monotonic, sleep=time.sleep, settings=None, env_prefix: str | None = None):
        super().__init__(environ=environ, base_web_url=base_web_url, client=client, env_prefix=env_prefix)
        self.settings = settings
        self.legacy = dingtalk_config is None
        self.config = {**DINGTALK_DEFAULTS, **(dingtalk_config or {})}
        self.clock, self.sleep = clock, sleep
        self._lock = Lock()
        self._last_request = None
        env = os.environ if environ is None else environ
        if env_prefix is None:
            self.ops_url = env.get("DINGTALK_OPS_WEBHOOK_URL", "").strip()
            self.ops_secret = env.get("DINGTALK_OPS_WEBHOOK_SECRET", "").strip()
        else:
            self.ops_url, self.ops_secret = self.url, self.secret
        self.at_mobiles = list(dict.fromkeys(
            phone.strip() for phone in env.get("DINGTALK_AT_MOBILES", "").split(",")
            if re.fullmatch(r"\+?[0-9]+", phone.strip())))
        flag = env.get("DINGTALK_AT_ALL", "").strip().lower()
        self.at_all = self.config["at_all_on_mention"]
        if flag in ("true", "1", "yes", "false", "0", "no"):
            self.at_all = flag in ("true", "1", "yes")

    def should_mention(self, article: Article) -> bool:
        if self.config["mention_policy"] == "none":
            return False
        if is_congress_investigation(article):
            return False
        if article.agency_group in EXTERNAL_AGENCIES and not self.config.get("mention_external_sources", False):
            return False
        if self.legacy or not (self.at_mobiles or self.at_all) or _in_quiet_hours(self.config["quiet_hours_bj"]):
            return False
        policy = self.config["mention_policy"]
        china = article.is_china_related or "CHINA_SANCTIONS" in article.match_tracks
        major = article.legislative_stage in ("ENROLLED", "SIGNED_INTO_LAW")
        if policy == "direct_china_and_major_law":
            return (china or major) and not is_incidental_china(article, self.settings)
        return (policy == "all" or (policy == "china_only" and china)
                or (policy == "china_and_major_law" and (china or major)))

    def _options(self, article):
        mention = self.should_mention(article)
        return dict(use_action_card=self.config["message_type"] == "smart" and not mention,
                    at_mobiles=self.at_mobiles if mention else (), at_all=mention and self.at_all)

    @property
    def ops_target(self) -> tuple[str, str]:
        if self.ops_url:
            return self.ops_url, self.ops_secret
        if not self.config["ops_alerts_require_ops_webhook"] and self.url:
            return self.url, self.secret
        return "", ""

    @property
    def ops_enabled(self) -> bool:
        return bool(self.config["ops_alerts_enabled"] and self.ops_target[0])

    def _signed_url(self, url: str | None = None, secret: str | None = None) -> str:
        if url is None:
            url, secret = self.url, self.secret
        if not secret:
            return url
        stamp = str(int(time.time() * 1000))
        message = f"{stamp}\n{secret}".encode("utf-8")
        sign = base64.b64encode(hmac.digest(secret.encode("utf-8"), message, "sha256"))
        parts = urlsplit(url)
        params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                  if k not in {"timestamp", "sign"}]
        params.extend([("timestamp", stamp), ("sign", sign.decode("ascii"))])
        return parts._replace(query=urlencode(params)).geturl()

    def _deliver(self, article: Article | None) -> None:
        if article is None:
            title = "美制裁动态 · 推送测试"
            text = f"### {title}\n\n钉钉通知已连通。"
            use_card = not self.legacy and self.config["message_type"] == "smart"
            payload = _card(title, text, _home(self.base_web_url) if use_card else [], action=use_card)
        elif self.legacy:
            payload = _message(article, self.links(article))
        else:
            payload = build_article_payload(article, self.base_web_url, card_mode=self.config["card_mode"],
                                            inline_translation_max_chars=self.config["inline_translation_max_chars"],
                                            settings=self.settings, **self._options(article))
        self._post_payload(payload)

    def _post_payload(self, payload: dict, *, url: str | None = None, secret: str | None = None) -> None:
        if self.legacy:
            self._post(self._signed_url(url, secret), payload)
            return
        post = self.client.post if self.client is not None else httpx.post
        retries = self.config["max_retries"]
        for attempt in range(retries + 1):
            try:
                with self._lock:
                    if self._last_request is not None:
                        wait = self.config["min_interval_seconds"] - (self.clock() - self._last_request)
                        if wait > 0:
                            self.sleep(wait)
                    self._last_request = self.clock()
                    response = post(self._signed_url(url, secret), json=payload, timeout=20, follow_redirects=False)
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                if attempt == retries or exc.response.status_code not in {429, 500, 502, 503, 504}:
                    raise
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == retries:
                    raise
            else:
                data = response.json()
                if not isinstance(data, dict):
                    raise WebhookRejected
                code = str(data.get("errcode"))
                if code == "0":
                    return
                limited = (code in {"130101", "300001", "410100", "88"}
                           or re.search(r"限流|too fast|freq", str(data.get("errmsg", "")), re.I))
                if attempt == retries or not limited:
                    raise WebhookRejected
            self.sleep(self.config["retry_backoff_seconds"] * 2 ** attempt)

    def _send_card(self, payload: dict | None, *, url: str | None = None,
                   secret: str | None = None) -> NotificationOutcome:
        enabled = self.enabled if url is None else bool(url)
        if not enabled or payload is None:
            return NotificationOutcome(self.channel)
        try:
            self._post_payload(payload, url=url, secret=secret)
        except Exception as exc:
            code = (f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError)
                    else type(exc).__name__)
            return NotificationOutcome(self.channel, failed=1, errors=[code])
        return NotificationOutcome(self.channel, sent=1)

    def send_batch(self, articles) -> list[tuple[list[str], NotificationOutcome]]:
        articles = list(articles)
        threshold = self.config["burst_digest_threshold"]
        individual = {a.id for a in articles if article_labels(a, self.settings).focus or a.legislative_stage
                      or is_congress_investigation(a)}
        regular = [a for a in articles if a.id not in individual]
        if self.legacy or not threshold or len(regular) < threshold:
            return [([a.id], self.send(a)) for a in articles]
        groups = []
        payloads = build_burst_digest_payload(regular, self.base_web_url, id_groups=groups,
                                              **self._options(regular[0]))
        results = [([a.id], self.send(a)) for a in articles if a.id in individual]
        results.extend((ids, self._send_card(payload)) for ids, payload in zip(groups, payloads))
        return results

    def send_weekly_digest(self, articles, *, start_dt, end_dt, health_failures,
                           heartbeat_when_empty=None) -> NotificationOutcome:
        if heartbeat_when_empty is None:
            heartbeat_when_empty = self.config["weekly_heartbeat_when_empty"]
        return self._send_card(build_weekly_digest_payload(
            articles, start_dt=start_dt, end_dt=end_dt, base_web_url=self.base_web_url,
            health_failures=health_failures, heartbeat_when_empty=heartbeat_when_empty,
            use_action_card=self.config["message_type"] == "smart"))

    def send_ops_alerts(self, alerts, *, federal_register_down=False) -> NotificationOutcome:
        if not alerts or not self.ops_enabled:
            return NotificationOutcome(self.channel)
        url, secret = self.ops_target
        return self._send_card(build_ops_alert_payload(
            alerts, self.base_web_url, use_action_card=self.config["message_type"] == "smart",
            federal_register_down=federal_register_down), url=url, secret=secret)

    def send_ops_test(self, *, health_failures=None, archive_count=0, now=None) -> NotificationOutcome:
        if not self.ops_url:
            return NotificationOutcome(self.channel)
        payload = build_ops_test_payload(
            self.base_web_url, health_failures=health_failures, archive_count=archive_count, now=now,
            use_action_card=self.config["message_type"] == "smart")
        return self._send_card(payload, url=self.ops_url, secret=self.ops_secret)

    def send_ops_preview(self, articles) -> list[tuple[list[str], NotificationOutcome]]:
        if not self.ops_url:
            return []
        results = []
        for article in articles:
            payload = build_article_payload(
                article, self.base_web_url, card_mode=self.config["card_mode"], settings=self.settings,
                inline_translation_max_chars=self.config["inline_translation_max_chars"],
                use_action_card=self.config["message_type"] == "smart", at_mobiles=(), at_all=False)
            results.append(([article.id], self._send_card(payload, url=self.ops_url, secret=self.ops_secret)))
        return results


class OpsDingTalkNotifier(DingTalkNotifier):
    channel = "dingtalk_ops"

    def __init__(self, **kwargs):
        kwargs["env_prefix"] = "DINGTALK_OPS_WEBHOOK_"
        super().__init__(**kwargs)
