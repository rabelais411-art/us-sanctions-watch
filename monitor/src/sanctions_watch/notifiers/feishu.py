"""Feishu custom bot, interactive card schema 1.0."""

from __future__ import annotations

import base64
import hmac
import json
import time

from ..models import Article
from .base import (WebhookNotifier, article_labels, inspection_notice, related_coverage_summary,
                   source_display, story_update_notice, tracks)


def _plain(content: str) -> dict:
    return {"tag": "plain_text", "content": content}


def _preview(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


class FeishuNotifier(WebhookNotifier):
    channel = "feishu"
    status_keys = ("code", "StatusCode")

    def _card(self, article: Article | None, *, preview_limit: int = 1200) -> dict:
        if article is None:
            return {
                "header": {"template": "turquoise", "title": _plain("美制裁动态 · 推送测试")},
                "elements": [{"tag": "div", "text": _plain("飞书通知已连通。")}],
            }
        labels = article_labels(article)
        zh = " ".join(article.ai_title_zh.split())
        title = _preview(f"{labels.prefix} {zh or article.title}", 240)
        rules = _preview("、".join(article.matched_rules), min(800, preview_limit))
        info = f"{article.agency_label} · {article.published_at} · {tracks(article)}"
        if labels.stage:
            info += f" · {labels.stage}"
        info += f"\n来源：{source_display(article)}"
        if rules:
            info += f"\n命中规则　{rules}"
        blocks = []
        if zh:
            blocks.append("原标题：" + _preview(article.title, min(500, preview_limit)))
        blocks.append(info)
        if notice := inspection_notice(article):
            blocks.append(notice)
        if update := story_update_notice(article):
            blocks.append("进展更新\n" + _preview(update, preview_limit))
        if coverage := related_coverage_summary(article):
            blocks.append(coverage)
        sections = (("涉华专项标注", _preview(labels.focus, preview_limit)),
                    ("中文导读", _preview(article.ai_summary_zh, preview_limit)),
                    ("中文译文节选", _preview(article.ai_translation_zh, preview_limit)),
                    ("英文原文摘录", article.content_excerpt))
        excerpts = [f"{label}\n{text}" for label, text in sections if text.strip()]
        blocks.extend(excerpts or ["请点击原文链接阅读。"])
        buttons = [
            {"tag": "button", "text": _plain(label), "url": url,
             "type": "primary" if index == 0 else "default"}
            for index, (label, url) in enumerate(self.links(article))
        ]
        return {
            "header": {
                "template": "red" if labels.focus else "turquoise",
                "title": _plain(title),
            },
            "elements": [
                *({"tag": "div", "text": _plain(block)} for block in blocks),
                {"tag": "hr"},
                {"tag": "action", "actions": buttons},
            ],
        }

    def _deliver(self, article: Article | None) -> None:
        payload = {"msg_type": "interactive"}
        if self.secret:
            stamp = str(int(time.time()))
            # Feishu uses the entire string as the HMAC key and an empty message.
            key = f"{stamp}\n{self.secret}".encode("utf-8")
            sign = base64.b64encode(hmac.digest(key, b"", "sha256")).decode("ascii")
            payload.update(timestamp=stamp, sign=sign)
        # Long URLs and JSON escapes can exceed the budget even with character caps.
        for limit in (1200, 600, 240):
            payload["card"] = self._card(article, preview_limit=limit)
            if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= 20_000:
                self._post(self.url, payload)
                return
        raise ValueError("Feishu links exceed card budget")
