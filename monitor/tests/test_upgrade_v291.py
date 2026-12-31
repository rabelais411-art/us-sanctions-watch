"""Offline source attribution and silent DingTalk delivery contracts."""

from datetime import datetime, timezone

import pytest
from bs4 import BeautifulSoup

from sanctions_watch.config import DINGTALK_DEFAULTS, load_config
from sanctions_watch.models import SOURCE_LABELS, _SOURCES, Article
from sanctions_watch.notifiers import DingTalkNotifier
from sanctions_watch.notifiers.base import original_label, source_display, source_domain
from sanctions_watch.notifiers.dingtalk_cards import (
    build_article_payload, build_burst_digest_payload, build_weekly_digest_payload,
)
from sanctions_watch.publisher import FeedBuilder
from sanctions_watch.publisher.state_store import OpsAlert

NOW = datetime(2026, 12, 27, tzinfo=timezone.utc)
BASE = "https://pages.test/archive"


def law():
    return Article("govinfo_plaw", "Public Law", "https://www.govinfo.gov/law", NOW,
                   legislative_stage="SIGNED_INTO_LAW", match_tracks=["GLOBAL_SANCTIONS_CONTROL"])


def test_source_names_and_fallbacks():
    assert len(SOURCE_LABELS) == 34 and SOURCE_LABELS.keys() == _SOURCES.keys()
    assert all(SOURCE_LABELS.values())
    assert source_domain("https://WWW.Example.gov:443/path?x=1") == "example.gov"
    assert source_domain("https://news.www.example.gov/") == "news.www.example.gov"
    for url in ("", "bad URL", "https://[invalid", "https://bad host/", "https://example.test:bad/"):
        assert source_domain(url) == ""
        assert source_display({"source": "nyt_api", "url": url}) == "纽约时报检索接口"
    assert source_display({"source": "new_key", "url": BASE}) == "new_key (pages.test)"
    assert source_display({"source": "new_key"}) == "new_key"
    item = Article("kharon_rss", "Investigation", "https://www.kharon.com/brief", NOW)
    assert original_label(item) == "打开 Kharon 调查原文（kharon.com）"


def test_cards_and_published_pages_show_channel_and_domain(tmp_path):
    item = law()
    expected = "来源：GovInfo 美国国会公法库 (govinfo.gov)"
    card = build_article_payload(item, BASE)["actionCard"]
    assert f"\n\n{expected}\n\n---" in card["text"]
    assert card["btns"][1]["title"] == "🏛️ 打开官方原文（govinfo.gov）"
    burst, = build_burst_digest_payload([item], BASE)
    weekly = build_weekly_digest_payload([item], start_dt=NOW, end_dt=NOW, base_web_url=BASE,
                                         health_failures={}, heartbeat_when_empty=False)
    for payload in (burst, weekly):
        digest = payload["actionCard"]
        assert expected in digest["text"] and digest["btnOrientation"] == "0"
        assert [b["actionURL"] for b in digest["btns"]] == [BASE + "/"]
        assert item.url in digest["text"] and (BASE + "/" + item.web_archive_path) in digest["text"]
    feed = FeedBuilder(tmp_path, BASE)
    feed.publish([item], now=NOW)
    assert feed.read_index()["schema_version"] == 1
    for path in ("index.html", item.web_archive_path):
        page = BeautifulSoup((tmp_path / path).read_text("utf-8"), "html.parser")
        assert page.select_one("span.source").get_text() == expected
        if path == item.web_archive_path:
            assert page.select_one("a.button").get_text() == "打开官方原文（govinfo.gov） ↗"
            assert page.select_one("a.button")["href"] == item.url


@pytest.mark.parametrize("use_yaml", [False, True])
@pytest.mark.parametrize("base", ["", BASE])
def test_no_mentions_on_any_silent_route(monkeypatch, use_yaml, base):
    config = load_config(environ={}).rules["dingtalk"] if use_yaml else DINGTALK_DEFAULTS
    assert config["mention_policy"] == "none" and config["at_all_on_mention"] is False
    main_key, ops_key = "DINGTALK_WEBHOOK_URL", "DINGTALK_OPS_WEBHOOK_URL"
    env = {main_key: "https://robot.test/main", ops_key: "https://robot.test/ops",
           "DINGTALK_AT_ALL": "true", "DINGTALK_AT_MOBILES": "123,456"}
    bot = DingTalkNotifier(environ=env, base_web_url=base, dingtalk_config=dict(config, quiet_hours_bj=""))
    sent = []
    monkeypatch.setattr(bot, "_post_payload", lambda payload, **kwargs: sent.append(payload))
    items = [Article("ofac_recent", "China", "https://ofac.treasury.gov/update", NOW,
                     is_china_related=True, match_tracks=["CHINA_SANCTIONS"]), law()]
    assert all(not bot.should_mention(item) for item in items)
    regular = [Article("ofac_recent", f"Update {i}", f"https://example.gov/{i}", NOW) for i in range(4)]
    assert len(bot.send_batch(items + regular)) == 3
    assert len(bot.send_ops_preview(items)) == 2
    assert bot.send_test().sent and bot.send_ops_test(now=NOW).sent
    assert bot.send_ops_alerts([OpsAlert("source_down", "bis_news", 4)]).sent
    assert bot.send_weekly_digest(items, start_dt=NOW, end_dt=NOW, health_failures={}).sent
    assert len(sent) == 9
    for idx, payload in enumerate(sent):
        assert "at" not in payload
        body_text = (payload.get("actionCard") or payload.get("markdown"))["text"]
        assert "@123" not in body_text and "@456" not in body_text
        if base or idx in (0, 1, 3, 4):
            assert payload["msgtype"] == "actionCard"
            assert payload["actionCard"]["btnOrientation"] == "0"
            assert payload["actionCard"]["btns"]
        else:
            assert payload["msgtype"] == "markdown"
