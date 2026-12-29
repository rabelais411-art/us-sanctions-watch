"""Delivery channels. Credentials are read at construction, never at import time."""

from __future__ import annotations

from collections.abc import Mapping

from ..config import Settings
from .base import NotificationOutcome, Notifier, web_url
from .dingtalk import DingTalkNotifier, OpsDingTalkNotifier
from .email_smtp import EmailSMTPNotifier
from .feishu import FeishuNotifier


def build_notifiers(
    settings: Settings, *, base_web_url: str = "", environ: Mapping[str, str] | None = None,
) -> list[Notifier]:
    notifiers: list[Notifier] = [
        EmailSMTPNotifier(
            environ=environ,
            base_web_url=base_web_url,
            email_attachment_threshold_bytes=settings.rules["general"]["email_attachment_threshold_bytes"],
        ),
        FeishuNotifier(environ=environ, base_web_url=base_web_url),
    ]
    options = dict(environ=environ, base_web_url=base_web_url,
                   dingtalk_config=settings.rules.get("dingtalk"), settings=settings)
    main_dingtalk = DingTalkNotifier(**options)
    notifiers.append(main_dingtalk)
    if main_dingtalk.config["ops_mirror_articles"]:
        ops_notifier = OpsDingTalkNotifier(**options)
        # CI availability markers are not webhook addresses.
        if ops_notifier.enabled and ops_notifier.url != web_url(main_dingtalk.url):
            notifiers.append(ops_notifier)
    return notifiers


__all__ = [
    "NotificationOutcome", "Notifier", "EmailSMTPNotifier",
    "FeishuNotifier", "DingTalkNotifier", "OpsDingTalkNotifier", "build_notifiers",
]
