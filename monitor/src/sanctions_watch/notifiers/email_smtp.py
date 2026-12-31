"""QQ Mail via SMTP over TLS, with a byte-exact UTF-8 attachment for long releases."""

from __future__ import annotations

import os
import smtplib
import ssl
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from html import escape

from ..models import EXTERNAL_AGENCIES, Article, canonical_url
from ..text_format import clean_reason_zh
from .base import (Notifier, TRACK_LABELS, article_labels, inspection_notice, original_label,
                   related_coverage_summary, source_display, story_update_notice, web_url)


def _prose(text: str) -> str:
    return escape(text).replace("\n", "<br>\n")


def _headline(article: Article) -> str:
    # Keep model-generated line breaks out of the Subject header.
    return " ".join(article.ai_title_zh.split()) or article.title


def _bodies(article: Article, text: str, attached: bool, base_web_url: str = "") -> tuple[str, str]:
    display = article_labels(article)
    labels = [TRACK_LABELS[track] for track in article.match_tracks]
    if display.stage:
        labels.append(display.stage)
    badges = " ".join(
        f'<span style="background:#e4f3f7;color:#115b73;padding:4px 8px;border-radius:4px">'
        f'{escape(label)}</span>' for label in labels
    )
    title = f"{display.prefix} {_headline(article)}"
    plain = [title]
    html = [
        '<div lang="zh-CN" style="max-width:680px;margin:auto;padding:20px;line-height:1.7;'
        'color:#14334a;font:16px/1.7 Arial,sans-serif;word-break:normal;overflow-wrap:break-word">',
        f'<h2 style="line-height:1.35">{escape(title)}</h2>',
    ]
    if article.ai_title_zh.strip():
        plain.append(f"原标题：{article.title}")
        html.append(f'<p style="color:#536c7b">原标题：<span lang="en">{escape(article.title)}</span></p>')
    plain.append(" · ".join([article.agency_label, *labels, article.published_at]))
    source = f"来源：{source_display(article)}"
    plain.append(source)
    html.extend([
        f'<span style="background:#073956;color:white;padding:4px 8px;border-radius:4px">'
        f'{escape(article.agency_label)}</span> {badges}',
        f'<p style="color:#536c7b">发布时间　{escape(article.published_at)}</p>',
        f'<p style="color:#536c7b">{escape(source)}</p>',
    ])
    if notice := inspection_notice(article):
        plain.append(notice)
        html.append(f"<p>{escape(notice)}</p>")
    if update := story_update_notice(article):
        plain.append(f"进展更新\n{update}")
        html.append('<div style="background:#eef7f1;color:#185538;border-left:4px solid #2b7a52;'
                    f'padding:12px"><strong>进展更新</strong><br>{_prose(update)}</div>')
    if coverage := related_coverage_summary(article):
        plain.append(coverage)
        html.append(f'<p style="color:#274c6b">{escape(coverage)}</p>')
    if display.focus:
        plain.append(f"涉华专项标注\n{display.focus}")
        html.append('<div style="background:#fff1ef;color:#962c21;border-left:4px solid #b02a20;'
                    f'padding:12px"><strong>涉华专项标注</strong><br>{_prose(display.focus)}</div>')
    for label, value in (("中文导读", article.ai_summary_zh), ("研判理由", clean_reason_zh(article.ai_reason_zh))):
        if value:
            plain.append(f"{label}\n{value}")
            html.append(f'<div style="background:#f1f7fa;padding:12px"><b>{label}</b><br>'
                        f'{_prose(value)}</div>')
    original = original_label(article)
    plain.append(original + "\n" + article.url)
    html.append(
        f'<p><a style="display:inline-block;color:#fff;background:#00658a;text-decoration:none;'
        f'padding:12px 24px;border-radius:6px" href="{escape(article.url)}">{original}</a></p>'
    )
    if base_web_url:
        archive = f"{base_web_url}/{article.web_archive_path}"
        plain.append("查看云端双语全文页\n" + archive)
        html.append(f'<p><a href="{escape(archive)}">查看云端双语全文页</a></p>')
    if article.ai_translation_zh.strip():
        plain.append(f"中文译文\n{article.ai_translation_zh}")
        html.append(f'<h3>中文译文</h3><div style="white-space:pre-wrap">'
                    f'{escape(article.ai_translation_zh)}</div>')
    notices = []
    if attached:
        notices.append("下方为前段摘录，完整采集文本见随信 UTF-8 文本附件。")
    if article.content_truncated:
        notices.append("采集文本已达长度上限，请点击原文链接查看全文。")
    if notices:
        plain.extend(notices)
        html.append(f'<p style="color:#934819">{"".join(notices)}</p>')
    heading = "英文原文摘录" if attached else "英文原文"
    body = text or "请点击原文链接阅读。"
    plain.append(f"{heading}\n{body}")
    html.append(f'<h3>{heading}</h3><div lang="en" style="white-space:pre-wrap">{escape(body)}</div>')
    files = [(f["label"] or "附件", f["url"]) for f in article.attachments if web_url(f["url"])]
    if files:
        heading = "原文附件" if article.agency_group in EXTERNAL_AGENCIES else "官方附件"
        plain.append(heading)
        html.append(f"<h3>{heading}</h3><ul>")
        for label, url in files:
            plain.append(f"{label}\n{url}")
            html.append(f'<li><a href="{escape(url)}">{escape(label)}</a></li>')
        html.append("</ul>")
    html.append("</div>")
    return "\n\n".join(plain), "".join(html)


class EmailSMTPNotifier(Notifier):
    channel = "email"

    def __init__(
        self, *, environ: Mapping[str, str] | None = None,
        base_web_url: str = "",
        email_attachment_threshold_bytes: int = 60_000,
        smtp_factory: Callable | None = None,
    ):
        env = os.environ if environ is None else environ
        self.host = env.get("SMTP_HOST", "").strip() or "smtp.qq.com"
        self.port = env.get("SMTP_PORT", "").strip() or "465"
        self.user = env.get("SMTP_USER", "").strip()
        self.password = env.get("SMTP_PASS", "").strip()
        self.recipients = list(dict.fromkeys(
            x.strip() for x in env.get("SMTP_TO", "").split(",") if x.strip()
        )) or [self.user]
        self.enabled = bool(self.user and self.password)
        self.threshold = email_attachment_threshold_bytes
        base = (base_web_url or env.get("FEED_BASE_WEB_URL", "")).strip()
        try:
            self.base_web_url = canonical_url(base) if base and "?" not in base and "#" not in base else ""
        except ValueError:
            self.base_web_url = ""
        self.smtp_factory = smtp_factory or smtplib.SMTP_SSL

    def _message(self, article: Article | None) -> EmailMessage:
        message = EmailMessage()
        message["From"] = self.user
        message["To"] = ", ".join(self.recipients)
        message["Date"] = formatdate()
        message["Message-ID"] = make_msgid()
        attachment = None
        if article is None:
            message["Subject"] = "美制裁动态 · 邮件推送测试"
            plain = "邮件通知已连通。"
            html = f"<h2>美制裁动态</h2><p>{plain}</p>"
        else:
            message["Subject"] = f"{article_labels(article).prefix} {article.agency_label} | {_headline(article)}"
            text = article.content_text
            raw = text.encode("utf-8")
            if len(raw) > self.threshold:
                attachment = raw
                text = raw[:min(self.threshold, 4800)].decode("utf-8", "ignore") or text[:1]
            plain, html = _bodies(article, text, attachment is not None, self.base_web_url)
        message.set_content(plain, charset="utf-8")
        message.add_alternative(html, subtype="html", charset="utf-8")
        if attachment is not None:
            message.add_attachment(
                attachment, maintype="text", subtype="plain",
                params={"charset": "utf-8"}, filename=f"{article.id}.txt",
            )
        return message

    def _deliver(self, article: Article | None) -> str | None:
        message = self._message(article)
        accepted = False
        try:
            with self.smtp_factory(
                self.host, int(self.port), timeout=20, context=ssl.create_default_context()
            ) as server:
                server.login(self.user, self.password)
                refused = server.send_message(message)
                accepted = True
        except OSError:
            if not accepted:
                raise
            # An SMTP QUIT error does not undo acceptance of DATA.
            return "服务器已接收邮件，关闭连接时出现异常。"
        if refused:
            # smtplib raises SMTPRecipientsRefused when everyone was refused.
            # Once DATA is accepted, don't resend to the successful recipients.
            return "部分收件人被拒收，请核对收件地址。"
        return None
