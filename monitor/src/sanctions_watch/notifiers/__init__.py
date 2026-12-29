"""Delivery channels. Credentials are read at construction, never at import time."""

from __future__ import annotations

from collections.abc import Mapping

from ..config import Settings
from .base import NotificationOutcome, Notifier
from .dingtalk import DingTalkNotifier
from .email_smtp import EmailSMTPNotifier
from .feishu import FeishuNotifier


def build_notifiers(
    settings: Settings, *, base_web_url: str = "", environ: Mapping[str, str] | None = None,
) -> list[Notifier]:
    return [
        EmailSMTPNotifier(
            environ=environ,
            base_web_url=base_web_url,
            email_attachment_threshold_bytes=settings.rules["general"]["email_attachment_threshold_bytes"],
        ),
        FeishuNotifier(environ=environ, base_web_url=base_web_url),
        DingTalkNotifier(environ=environ, base_web_url=base_web_url,
                         dingtalk_config=settings.rules.get("dingtalk"), settings=settings),
    ]


__all__ = [
    "NotificationOutcome", "Notifier", "EmailSMTPNotifier",
    "FeishuNotifier", "DingTalkNotifier", "build_notifiers",
]
