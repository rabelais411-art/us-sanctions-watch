"""DingTalk custom robot with a signed query and Markdown links."""

from __future__ import annotations

import base64
import hmac
import json
import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from ..models import Article
from .base import WebhookNotifier, article_labels, tracks


_LIMIT = 16_000
_TRANSLATION_LABEL = "**中文译文**\n\n"
_NOTICE = "译文较长，点击下方查看云端全文阅读完整中英对照。"


def _markdown(value: str, *, multiline: bool = False) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n") if multiline else " ".join(value.split())
    text = re.sub(r"([\\*_{}\[\]()<>#!|~`])", r"\\\1", text)
    # Neutralize list and heading markers at the start of individual lines.
    text = re.sub(r"(?m)^([ \t]*)([+=-])", r"\1\\\2", text)
    return re.sub(r"(?m)^([ \t]*[0-9]+)\.(?=\s)", r"\1\\.", text)


def _size(value: dict | str) -> int:
    # Include the envelope, title and JSON escapes in the webhook byte budget.
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _shorten(text: str, excess: int, suffix: str, minimum: int = 0) -> str:
    # Search the escaped text by character, never cutting a UTF-8 sequence.
    budget = _size(text) - excess
    low, high = min(minimum, len(text)), min(len(text), _LIMIT)
    while low < high:
        mid = (low + high + 1) // 2
        if _size(text[:mid] + suffix) <= budget:
            low = mid
        else:
            high = mid - 1
    return text if low == len(text) else text[:low].rstrip("\\ \n") + suffix


def _message(article: Article, links: list[tuple[str, str]]) -> dict:
    labels = article_labels(article)
    zh = " ".join(article.ai_title_zh.split())
    headline = f"{labels.prefix} {zh or article.title}"
    title = headline[:240]
    parts = {"title": "### " + _markdown(headline)}
    if zh:
        parts["original"] = "原标题：" + _markdown(article.title)
    parts["meta"] = f"**{article.agency_label}** · {article.published_at} · {tracks(article)}"
    if labels.stage:
        parts["meta"] += f" · **{_markdown(labels.stage)}**"
    if labels.focus:
        parts["focus"] = "**涉华专项标注**\n\n" + _markdown(labels.focus, multiline=True)
    if article.ai_summary_zh.strip():
        parts["guide"] = "**中文导读**\n\n" + _markdown(article.ai_summary_zh)
    translation = _markdown(article.ai_translation_zh, multiline=True)
    if translation.strip():
        parts["translation"] = _TRANSLATION_LABEL + translation
    if article.content_excerpt:
        parts["excerpt"] = "**英文原文摘录**\n\n" + _markdown(article.content_excerpt, multiline=True)
    for index, (label, url) in enumerate(links):
        link = quote(url, safe=":/?&=%+#@!$'*,;")
        parts[f"link{index}"] = f"[{label}]({link})"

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

    def _signed_url(self) -> str:
        if not self.secret:
            return self.url
        stamp = str(int(time.time() * 1000))
        message = f"{stamp}\n{self.secret}".encode("utf-8")
        sign = base64.b64encode(hmac.digest(self.secret.encode("utf-8"), message, "sha256"))
        parts = urlsplit(self.url)
        params = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                  if k not in {"timestamp", "sign"}]
        params.extend([("timestamp", stamp), ("sign", sign.decode("ascii"))])
        return parts._replace(query=urlencode(params)).geturl()

    def _deliver(self, article: Article | None) -> None:
        if article is None:
            title = "美制裁动态 · 推送测试"
            text = f"### {title}\n\n钉钉通知已连通。"
            payload = {"msgtype": "markdown", "markdown": {"title": title, "text": text}}
        else:
            payload = _message(article, self.links(article))
        self._post(self._signed_url(), payload)
