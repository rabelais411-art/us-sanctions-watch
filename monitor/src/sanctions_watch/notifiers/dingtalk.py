"""DingTalk custom robot with a signed query and Markdown links."""

from __future__ import annotations

import base64
import hmac
import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from ..models import Article
from .base import WebhookNotifier, tracks


def _markdown(value: str) -> str:
    text = " ".join(value.split())
    return re.sub(r"([\\*_{}\[\]()<>#!|`])", r"\\\1", text)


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
        else:
            title = f"{tracks(article)} | {article.title[:240]}"
            parts = [
                f"### {_markdown(title)}",
                f"**{article.agency_label}** · {article.published_at}",
            ]
            if article.ai_summary_zh:
                parts.append("**中文导读**　" + _markdown(article.ai_summary_zh[:1200]))
            if article.content_excerpt:
                parts.append("**原文摘录**　" + _markdown(article.content_excerpt))
            for label, url in self.links(article):
                link = quote(url, safe=":/?&=%+#@!$'*,;")
                parts.append(f"[{label}]({link})")
            text = "\n\n".join(parts)
        self._post(self._signed_url(), {
            "msgtype": "markdown", "markdown": {"title": title, "text": text},
        })
