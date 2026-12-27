"""Feishu custom bot, interactive card schema 1.0."""

from __future__ import annotations

import base64
import hmac
import time

from ..models import Article
from .base import WebhookNotifier, tracks


def _plain(content: str) -> dict:
    return {"tag": "plain_text", "content": content}


class FeishuNotifier(WebhookNotifier):
    channel = "feishu"
    status_keys = ("code", "StatusCode")

    def _card(self, article: Article | None) -> dict:
        if article is None:
            return {
                "header": {"template": "turquoise", "title": _plain("美制裁动态 · 推送测试")},
                "elements": [{"tag": "div", "text": _plain("飞书通知已连通。")}],
            }
        intro = article.ai_summary_zh[:1200] or article.content_excerpt
        rules = "、".join(article.matched_rules)[:800]
        info = f"{article.agency_label} · {article.published_at}\n命中规则　{rules}"
        buttons = [
            {"tag": "button", "text": _plain(label), "url": url,
             "type": "primary" if index == 0 else "default"}
            for index, (label, url) in enumerate(self.links(article))
        ]
        return {
            "header": {
                "template": "red" if "CHINA_SANCTIONS" in article.match_tracks else "turquoise",
                "title": _plain(f"{tracks(article)} | {article.title[:240]}"),
            },
            "elements": [
                {"tag": "div", "text": _plain(info)},
                {"tag": "hr"},
                {"tag": "div", "text": _plain(intro or "请点击官方原文阅读。")},
                {"tag": "action", "actions": buttons},
            ],
        }

    def _deliver(self, article: Article | None) -> None:
        payload = {"msg_type": "interactive", "card": self._card(article)}
        if self.secret:
            stamp = str(int(time.time()))
            # Feishu uses the entire string as the HMAC key and an empty message.
            key = f"{stamp}\n{self.secret}".encode("utf-8")
            sign = base64.b64encode(hmac.digest(key, b"", "sha256")).decode("ascii")
            payload.update(timestamp=stamp, sign=sign)
        self._post(self.url, payload)
