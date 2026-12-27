"""Provider wire formats and failure semantics, including the 60 KB boundary."""

import json
import ssl
from email import policy
from email.parser import BytesParser
from unittest.mock import MagicMock

import httpx
import pytest

from sanctions_watch.config import load_config
from sanctions_watch.models import Article
from sanctions_watch.notifiers import (
    DingTalkNotifier, EmailSMTPNotifier, FeishuNotifier, NotificationOutcome, build_notifiers,
)

MAIL = {"SMTP_USER": "sender@example.test", "SMTP_PASS": "sample"}
BASE = "https://pages.test/watch/"
HOOK = "https://bot.test/events?tenant=demo"


@pytest.fixture
def entry():
    return Article(
        "ofac_recent", "PRC sanctions <alert>", "https://agency.test/update?id=1&view=2",
        "2026-12-26", "First line\nFinal paragraph & <script>unsafe()</script>",
        match_tracks=["CHINA_SANCTIONS"], matched_rules=["china:PRC", "sanctions:sanctions"],
        ai_summary_zh="涉华动态。", ai_reason_zh="机构指定 & 规则。",
        attachments=[{"label": "附件 <1>", "url": "https://agency.test/file.pdf"},
                     {"label": "不可点击", "url": "javascript:alert(1)"}],
    )


def test_build_notifiers_uses_settings_and_skips_missing_credentials(entry):
    settings = load_config(environ={})
    settings.rules["general"]["email_attachment_threshold_bytes"] = 1234
    channels = build_notifiers(settings, environ={"SMTP_USER": MAIL["SMTP_USER"], "SMTP_PORT": "?"})
    assert [n.channel for n in channels] == ["email", "feishu", "dingtalk"]
    assert channels[0].threshold == 1234
    for channel in channels:
        assert not channel.enabled
        assert channel.send(entry) == channel.send_test() == NotificationOutcome(channel.channel)


def smtp_stub():
    factory = MagicMock()
    server = factory.return_value.__enter__.return_value
    server.send_message.return_value = {}
    return factory, server


def parse_message(server):
    message = server.send_message.call_args.args[0]
    return BytesParser(policy=policy.default).parsebytes(message.as_bytes(policy=policy.SMTP))


def test_ssl_mail_recipients_labels_original_and_escaping(entry):
    factory, server = smtp_stub()
    env = dict(MAIL, SMTP_TO="one@example.test, two@example.test, one@example.test")
    channel = EmailSMTPNotifier(environ=env, smtp_factory=factory)
    assert channel.send(entry) == NotificationOutcome("email", sent=1)
    assert factory.call_args.args == ("smtp.qq.com", 465)
    assert factory.call_args.kwargs["context"].verify_mode == ssl.CERT_REQUIRED
    server.login.assert_called_once_with(MAIL["SMTP_USER"], MAIL["SMTP_PASS"])
    message = parse_message(server)
    assert str(message["To"]) == "one@example.test, two@example.test"
    assert entry.title in str(message["Subject"])
    assert not list(message.iter_attachments())
    html = message.get_body(("html",)).get_content()
    for value in ("涉华制裁", entry.agency_label, "打开官方原文", "涉华动态。", "机构指定 &amp; 规则。",
                  "附件 &lt;1&gt;", "https://agency.test/file.pdf", "?id=1&amp;view=2",
                  "First line", "Final paragraph &amp; &lt;script&gt;", "&lt;alert&gt;"):
        assert value in html
    assert "<script>" not in html and "javascript:" not in html
    assert MAIL["SMTP_PASS"] not in html


@pytest.mark.parametrize("extra", ["", "a"])
def test_mail_limit_is_utf8_bytes_and_attachment_round_trips(entry, extra):
    factory, server = smtp_stub()
    channel = EmailSMTPNotifier(environ=MAIL, smtp_factory=factory)
    entry.content_text = "份" * 19_999 + "end" + extra
    assert len(entry.content_text.encode("utf-8")) == 60_000 + len(extra)
    assert channel.send(entry).sent == 1
    message = parse_message(server)
    assert str(message["To"]) == MAIL["SMTP_USER"]
    html = message.get_body(("html",)).get_content()
    if extra:
        part, = message.iter_attachments()
        assert part.get_filename() == f"{entry.id}.txt"
        assert part.get_content_type() == "text/plain" and part.get_content_charset() == "utf-8"
        assert part.get_payload(decode=True) == entry.content_text.encode("utf-8")
        assert "前段摘录" in html and "end" not in html and "份份" in html and "�" not in html
    else:
        assert not list(message.iter_attachments())
        assert entry.content_text in html


def test_smtp_test_message_partial_accept_and_login_error_are_redacted(entry):
    factory, server = smtp_stub()
    channel = EmailSMTPNotifier(
        environ=dict(MAIL, SMTP_PORT="994", SMTP_HOST="mx.test", SMTP_TO="a@a.test,b@a.test"),
        smtp_factory=factory,
    )
    assert channel.send_test().sent == 1
    assert factory.call_args.args == ("mx.test", 994)
    assert "推送测试" in parse_message(server)["Subject"]
    server.send_message.return_value = {"b@a.test": (550, b"denied")}
    partial = channel.send(entry)
    assert partial.sent == 1 and partial.errors and "b@a.test" not in str(partial)
    server.login.side_effect = OSError(MAIL["SMTP_PASS"])
    failed = channel.send(entry)
    assert failed.failed == 1 and not failed.sent and MAIL["SMTP_PASS"] not in str(failed)


def test_smtp_failure_after_acceptance_does_not_trigger_a_retry(entry):
    factory, _ = smtp_stub()
    factory.return_value.__exit__.side_effect = OSError("SMTP QUIT")
    result = EmailSMTPNotifier(environ=MAIL, smtp_factory=factory).send(entry)
    assert result.sent == 1 and result.failed == 0 and result.errors


def webhook_env(channel, signed=True):
    prefix = channel.channel.upper() + "_WEBHOOK_"
    values = {prefix + "URL": HOOK, "FEED_BASE_WEB_URL": BASE}
    if signed:
        values[prefix + "SECRET"] = "sample"
    return values


@pytest.mark.parametrize("china", [True, False])
def test_feishu_signed_card(entry, monkeypatch, china):
    monkeypatch.setattr("time.time", lambda: 1700000000.125)
    if not china:
        entry.match_tracks = ["GLOBAL_SANCTIONS_GUIDANCE"]
        entry.ai_summary_zh = ""

    def handle(request):
        assert str(request.url) == HOOK
        payload = json.loads(request.content)
        assert payload["timestamp"] == "1700000000"
        assert payload["sign"] == "CFz/OqiucB+l0VTT2gEZrW0p7Nb5RWH289Esx/V2Uvg="
        assert payload["msg_type"] == "interactive"
        card = payload["card"]
        assert card["header"]["template"] == ("red" if china else "turquoise")
        content = json.dumps(card, ensure_ascii=False)
        for value in (entry.title, entry.agency_label, entry.published_at, "china:PRC",
                      entry.ai_summary_zh if china else "Final paragraph"):
            assert value in content
        assert [b["url"] for b in card["elements"][-1]["actions"]] == [
            entry.url, BASE + entry.web_archive_path,
        ]
        return httpx.Response(200, json={"code": 0})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        bot = FeishuNotifier(environ=webhook_env(FeishuNotifier), client=client)
        assert bot.send(entry) == NotificationOutcome("feishu", sent=1)
        assert not client.is_closed


def test_dingtalk_signed_markdown(entry, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 1700000000.125)

    def handle(request):
        assert request.url.params["tenant"] == "demo"
        assert request.url.params["timestamp"] == "1700000000125"
        assert request.url.params["sign"] == "znvspNKWVGfRbww/UwNz+cZz/ha4qZV1axiy3IyJaeY="
        assert "%2B" in str(request.url) and "%2F" in str(request.url)
        payload = json.loads(request.content)
        assert payload["msgtype"] == "markdown" and entry.title in payload["markdown"]["title"]
        body = payload["markdown"]["text"]
        for value in (entry.agency_label, "涉华制裁", entry.ai_summary_zh, "Final paragraph",
                      f"]({entry.url})", f"]({BASE}{entry.web_archive_path})"):
            assert value in body
        return httpx.Response(200, json={"errcode": 0})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        bot = DingTalkNotifier(environ=webhook_env(DingTalkNotifier), client=client)
        assert bot.send(entry) == NotificationOutcome("dingtalk", sent=1)


@pytest.mark.parametrize("channel", [FeishuNotifier, DingTalkNotifier])
def test_unsigned_test_message_and_missing_base_url(channel, entry):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        assert str(request.url) == HOOK and "sign" not in calls[-1]
        return httpx.Response(200, json={"StatusCode": 0, "errcode": 0})

    env = webhook_env(channel, signed=False)
    del env["FEED_BASE_WEB_URL"]
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        bot = channel(environ=env, client=client)
        assert bot.send_test().sent == 1
        assert bot.send(entry).sent == 1
    assert "推送测试" in str(calls[0]) and entry.url not in str(calls[0])
    assert entry.url in str(calls[1]) and entry.web_archive_path not in str(calls[1])


@pytest.mark.parametrize("channel", [FeishuNotifier, DingTalkNotifier])
@pytest.mark.parametrize("failure", ["http", "transport", "provider", "malformed", "unknown"])
def test_webhook_errors_redacted(channel, failure, entry):
    def handle(request):
        if failure == "transport":
            raise httpx.ConnectError(str(request.url))
        if failure == "http":
            return httpx.Response(403, text=HOOK)
        if failure == "malformed":
            return httpx.Response(200, text=HOOK)
        data = {"code": 1, "errcode": 1, "msg": HOOK} if failure == "provider" else {}
        return httpx.Response(200, json=data)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = channel(environ=webhook_env(channel), client=client).send(entry)
    assert result.failed == 1 and result.errors and not result.sent
    assert "bot.test" not in str(result) and "sample" not in str(result)
