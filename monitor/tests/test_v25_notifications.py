"""Offline checks for v2.5 cross-channel labels and DingTalk delivery."""

from datetime import datetime, timezone

import pytest

from sanctions_watch.config import DINGTALK_DEFAULTS, load_config
from sanctions_watch.models import AGENCY_SHORT_LABELS, Article
from sanctions_watch.notifiers import DingTalkNotifier, FeishuNotifier
from sanctions_watch.notifiers.base import article_labels, is_incidental_china, original_label
from sanctions_watch.notifiers.dingtalk import _in_quiet_hours
from sanctions_watch.notifiers.dingtalk_cards import (
    build_article_payload, build_ops_alert_payload, safe_structured_markdown,
)
from sanctions_watch.notifiers.email_smtp import _bodies
from sanctions_watch.publisher.state_store import OpsAlert


def _article(source="bis_news", title="Export restrictions", **kwargs):
    return Article(source, title, "https://example.test/update", "2026-12-29",
                   match_tracks=["CHINA_SANCTIONS"], is_china_related=True, **kwargs)


@pytest.mark.parametrize("source,label,prefix", [
    ("wikiran", "打开 WikIran 调查原文", "🕵️【开源调查·涉华】"),
    ("kharon_rss", "打开 Kharon 调查原文", "🕵️【开源调查·涉华】"),
    ("nyt_rss", "打开外媒原文", "📰【外媒·涉华】"),
    ("ft_rss", "打开外媒原文", "📰【外媒·涉华】"),
    ("whitehouse_rss", "打开官方原文", "🔴【涉华】"),
    ("doj_news", "打开官方原文", "🔴【涉华】"),
])
def test_original_links_and_push_title(source, label, prefix):
    item = _article(source, source_metadata={"paywalled": True})
    label += "（example.test）"
    assert original_label(item) == label and article_labels(item).prefix == prefix
    assert all(label in text for text in _bodies(item, "", False))
    assert FeishuNotifier(environ={}).links(item)[0] == (label, item.url)
    rendered = build_article_payload(item)["actionCard"]
    assert rendered["title"].startswith(prefix) and AGENCY_SHORT_LABELS[item.agency_group] in rendered["title"]
    assert rendered["btns"][0]["title"].endswith(label)
    assert ("外媒报道仅收录" in rendered["text"]) == (source in {"nyt_rss", "ft_rss"})


def test_breaks_lists_and_markdown_injection():
    text = "概览 (EAR)\r\n措施\r\n- 甲\n• 乙\n2. 丙\n\n下一段\n1. 丁\n2. 戊"
    assert safe_structured_markdown(text) == "概览 (EAR)  \n措施\n\n- 甲\n• 乙\n2. 丙\n\n下一段\n\n1. 丁\n2. 戊"
    assert safe_structured_markdown("[外链](url)\n<内容>") == "\\[外链\\](url)  \n\\<内容\\>"
    assert safe_structured_markdown("标题\n\n  - 一\n  - 二") == "标题\n\n  - 一\n  - 二"


@pytest.mark.parametrize("en,zh,removal", [
    ("Removal of entities", "", True), ("Firms Removed From List", "", True),
    ("Delisting", "", True), ("Unblocking property", "", True),
    ("Addition and Removal of Entities", "", False),
    ("Designation and Delisting", "", False), ("Updates", "将两家企业移出清单", True),
    ("Updates", "移除受限企业", True), ("Updates", "解除封锁", True),
    ("Updates", "列入与移除", False), ("Updates", "增列并移出", False),
])
def test_removal_and_public_inspection_badges(en, zh, removal):
    item = _article("federal_register", en, agency_group="DHS", ai_title_zh=zh,
                    source_metadata={"public_inspection": True, "scheduled_publication_date": "2026-12-31"})
    prefix = "🔴【涉华】" + ("【清单移除】" if removal else "") + "【提前公示】"
    assert article_labels(item).prefix == prefix
    card = build_article_payload(item, use_action_card=False)["markdown"]
    assert card["title"].startswith(prefix) and "国土部" in card["title"]
    assert "预计正式刊登日期 2026-12-31" in card["text"]


@pytest.mark.parametrize("focus", ["未载明具体中国主体，属于 D:5组", "国家组名单中未点名任何中国实体",
                                    "与其他国家并列，未载明具体中国企业"])
def test_incidental_reference_is_silent_by_default(focus, monkeypatch):
    item = _article(china_focus_zh=focus, content_text="China is one of several destinations.")
    assert is_incidental_china(item)
    assert article_labels(item).prefix == "🔴【涉华】【附带提及】"
    bot = DingTalkNotifier(environ={"DINGTALK_AT_ALL": "true"}, dingtalk_config={})
    assert DINGTALK_DEFAULTS["mention_policy"] == "none"
    bot.config["mention_policy"] = "direct_china_and_major_law"
    assert not bot.should_mention(item)
    sent = []
    monkeypatch.setattr(bot, "_post_payload", sent.append)
    bot._deliver(item)
    assert sent[0]["msgtype"] == "actionCard" and "at" not in sent[0]
    bot.config["mention_policy"] = "china_and_major_law"
    assert bot.should_mention(item)


@pytest.mark.parametrize("changes", [
    {"title": "Controls on China"}, {"ai_title_zh": "对华出口管制"},
    {"matched_rules": ["china:1260H"]}, {"content_text": "PRC-based firm"},
    {"content_text": "Huawei"}, {"matched_rules": ["china:SMIC"]},
    {"china_focus_zh": "未载明具体中国企业"}, {"china_focus_zh": "与其他实体并列"},
])
def test_direct_china_signals_preserve_mentions(changes):
    item = _article(china_focus_zh="未点名任何中国企业，仅列国家组。")
    for key, value in changes.items():
        setattr(item, key, value)
    assert not is_incidental_china(item)
    assert DingTalkNotifier(environ={}, dingtalk_config={
        "mention_policy": "direct_china_and_major_law", "at_all_on_mention": True,
    }).should_mention(item)
    assert not is_incidental_china(_article("kharon_rss", china_focus_zh="未点名任何中国企业，仅列国家组。"))


def test_incidental_uses_active_high_precision_patterns():
    settings = load_config(environ={})
    settings.rules["china_signals"]["high_precision"].append("Example Holdings")
    bot = DingTalkNotifier(environ={}, dingtalk_config={
        "mention_policy": "direct_china_and_major_law", "at_all_on_mention": True,
    }, settings=settings)
    item = _article(china_focus_zh="并列，未点名任何中国实体", content_text="Example Holdings")
    assert bot.should_mention(item)
    assert "附带提及" not in build_article_payload(item, settings=settings)["actionCard"]["title"]


@pytest.mark.parametrize("window,utc,minute,quiet", [
    ("", 15, 0, False), ("23:00-07:00", 14, 0, False), ("23:00-07:00", 15, 0, True),
    ("23:00-07:00", 22, 0, True), ("23:00-07:00", 23, 0, False),
    ("23:00-08:00", 14, 59, False), ("23:00-08:00", 15, 0, True),
    ("23:00-08:00", 23, 59, True), ("23:00-08:00", 0, 0, False),
    ("09:00-12:00", 1, 0, True), ("09:00-12:00", 4, 0, False),
])
def test_quiet_hours_beijing_boundaries(window, utc, minute, quiet):
    assert _in_quiet_hours(window, datetime(2026, 12, 29, utc, minute, tzinfo=timezone.utc)) is quiet


def test_quiet_hours_override_all_and_preserve_action_card(monkeypatch):
    bot = DingTalkNotifier(environ={"DINGTALK_AT_ALL": "true"},
                           dingtalk_config={"quiet_hours_bj": "23:00-07:00", "mention_policy": "all"})
    monkeypatch.setattr("sanctions_watch.notifiers.dingtalk._in_quiet_hours", lambda w: w == "23:00-07:00")
    item = _article()
    assert not bot.should_mention(item)
    sent = []
    monkeypatch.setattr(bot, "_post_payload", sent.append)
    bot._deliver(item)
    assert sent[0]["msgtype"] == "actionCard" and "at" not in sent[0]


def test_compact_translation_and_vertical_buttons(monkeypatch):
    item = _article(ai_translation_zh="译" * 650, ai_summary_zh="摘要",
                    attachments=[{"url": "https://example.test/file(1).pdf", "label": "PDF"}])
    assert "中文译文" not in build_article_payload(item)["actionCard"]["text"]
    bot = DingTalkNotifier(environ={}, base_web_url="https://archive.test", dingtalk_config={})
    sent = []
    monkeypatch.setattr(bot, "_post_payload", sent.append)
    bot._deliver(item)
    card = sent[0]["actionCard"]
    assert item.ai_translation_zh in card["text"] and "BIS" in card["title"]
    assert card["btnOrientation"] == "0"
    assert [button["actionURL"] for button in card["btns"]] == [
        "https://archive.test/" + item.web_archive_path, item.url, "https://example.test/file(1).pdf",
    ]
    item.ai_translation_zh += "。"
    bot._deliver(item)
    assert "中文译文" not in sent[1]["actionCard"]["text"]
    bot.config["card_mode"] = "full"
    bot._deliver(item)
    assert item.ai_translation_zh in sent[2]["actionCard"]["text"]


def test_maintenance_alerts_only_claim_healthy_applicable_fallback():
    alerts = [OpsAlert("source_down", "bis_news", 4), OpsAlert("source_down", "doj_news", 4),
              OpsAlert("source_down", "kharon_rss", 4), OpsAlert("source_down", "govinfo_bills", 4),
              OpsAlert("source_recovered", "dod_rss")]
    text = build_ops_alert_payload(alerts)["markdown"]["text"]
    assert all(label in text for label in ("商务部", "司法部", "Kharon", "美国国会", "国防部"))
    assert text.count("（联邦公报对应通道正常兜底）") == 2
    assert "正常兜底" not in build_ops_alert_payload(alerts, federal_register_down=True)["markdown"]["text"]
    alerts.append(OpsAlert("source_down", "federal_register", 6))
    assert "正常兜底" not in build_ops_alert_payload(alerts)["markdown"]["text"]
