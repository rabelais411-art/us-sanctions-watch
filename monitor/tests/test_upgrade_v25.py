"""End-to-end v2.5 contracts shared by collectors, review, storage and publication."""

import json
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import httpx
import pytest
from bs4 import BeautifulSoup

from sanctions_watch import config, pipeline
from sanctions_watch.config import DINGTALK_DEFAULTS, load_config, validate_rules
from sanctions_watch.models import (AGENCY_LABELS, AGENCY_SHORT_LABELS, EXTERNAL_AGENCIES, FR_AGENCIES,
                                    MEDIA_AGENCIES, OFFICIAL_AGENCIES, OSINT_AGENCIES, Article)
from sanctions_watch.notifiers import DingTalkNotifier
from sanctions_watch.publisher import FeedBuilder, SourceHealthStore, StateStore


NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
SITE = "https://example.test/"


@pytest.fixture
def settings():
    config = load_config(environ={"LLM_API_KEY": "fixture", "LLM_MODEL": "fixture", "LLM_API_BASE": SITE})
    config.rules["llm_review"].update(max_retries=0, max_concurrency=1)
    return config


def _item(key, source="doj_news", **fields):
    return Article(source, f"ZTE sanctions {key}", SITE + key, NOW, fetched_at=NOW, **fields)


def _run_paths(tmp_path):
    return dict(state_dir=tmp_path / "data", feed_dir=tmp_path / "feed", now=NOW)


def _reply(url, **fields):
    return httpx.Response(200, request=httpx.Request("POST", url),
                          json={"choices": [{"message": {"content": json.dumps(fields)}}]})


def test_agency_and_default_source_contract(settings):
    assert list(AGENCY_SHORT_LABELS) == list(AGENCY_LABELS)
    assert list(AGENCY_SHORT_LABELS.values()) == [
        "国会", "白宫", "OFAC", "FinCEN", "国务院", "国防部", "BIS", "司法部", "国土部", "OCC", "美联储",
        "WikIran", "Kharon", "IranWatch", "C4ADS", "OCCRP", "ICIJ", "The Insider",
        "TRM Labs", "Chainalysis", "Sayari", "FT", "NYT", "彭博", "SCMP"]
    assert OSINT_AGENCIES == {"WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER", "TRMLABS", "CHAINALYSIS", "SAYARI"}
    assert MEDIA_AGENCIES == {"FT", "NYT", "BLOOMBERG", "SCMP"}
    assert EXTERNAL_AGENCIES == OSINT_AGENCIES | MEDIA_AGENCIES
    assert OFFICIAL_AGENCIES == set(list(AGENCY_LABELS)[:11])
    assert set(FR_AGENCIES.values()) == OFFICIAL_AGENCIES - {"CONGRESS", "OCC", "FED"}
    sources = settings.rules["sources"]
    assert sources["federal_register"]["agencies"] == list(FR_AGENCIES)
    for name, group, label, count in (
        ("whitehouse_rss", "WHITEHOUSE", "白宫 / 总统令", 25),
        ("doj_news", "DOJ", "美国司法部 / NSD", 30),
        ("kharon_rss", "KHARON", "Kharon 制裁情报", 25),
    ):
        item = _item(name, name)
        assert item.id.startswith(group.lower() + "-20261229-")
        assert item.agency_group == group and item.agency_label == label
        assert name in settings.rules["llm_review"]["allow_llm_drop_for_sources"]
        assert sources[name]["max_items_per_run"] == count
    assert sources["bis_news"]["failure_alert_threshold"] == 3
    assert settings.rules["dingtalk"]["quiet_hours_bj"] == "23:00-08:00"
    assert settings.rules["dingtalk"]["ops_alerts_enabled"] is True
    assert settings.rules["dingtalk"]["ops_alerts_require_ops_webhook"] is True
    assert settings.rules["dingtalk"]["ops_mirror_articles"] is True
    assert {**settings.rules["dingtalk"], "quiet_hours_bj": "",
            "ops_alerts_require_ops_webhook": False, "ops_mirror_articles": False} == DINGTALK_DEFAULTS
    assert (DINGTALK_DEFAULTS["quiet_hours_bj"] == ""
            and DINGTALK_DEFAULTS["ops_alerts_enabled"] is True
            and DINGTALK_DEFAULTS["inline_translation_max_chars"] == 650)


def test_installed_monitor_resolves_checkout_rules(tmp_path, monkeypatch):
    monkeypatch.chdir(config.DEFAULT_RULES_PATH.parents[1])
    monkeypatch.setattr(config, "DEFAULT_RULES_PATH", tmp_path / "absent.yaml")
    assert load_config(environ={}).rules["dingtalk"] == {
        **DINGTALK_DEFAULTS, "quiet_hours_bj": "23:00-08:00", "ops_alerts_require_ops_webhook": True,
        "ops_mirror_articles": True,
    }


@pytest.mark.parametrize("field,bad", [
    ("first_timeout_seconds", [False, 0, -1, float("inf"), "2"]),
    ("fallback_timeout_seconds", [True, 0.0, float("nan"), None]),
    ("failure_alert_threshold", [True, -1, 0, 1.5, "2"]),
])
def test_source_specific_validation(settings, field, bad):
    row = settings.rules["sources"]["doj_news"]
    row[field] = 2
    validate_rules(settings.rules)
    for value in bad:
        row[field] = value
        with pytest.raises(ValueError, match="doj_news." + field):
            validate_rules(settings.rules)


@pytest.mark.parametrize("field,bad", [
    ("quiet_hours_bj", ["7:00-09:00", "24:00-09:00", "00:60-08:00", "08:00", "08:00-12:00 ", None]),
    ("inline_translation_max_chars", [True, -1, 1.5, "650"]),
])
def test_dingtalk_config_validation(settings, field, bad):
    row = settings.rules["dingtalk"]
    row.update(quiet_hours_bj="23:30-06:00", inline_translation_max_chars=0)
    for policy in ("direct_china_and_major_law", "china_and_major_law", "china_only", "all", "none"):
        row["mention_policy"] = policy
        validate_rules(settings.rules)
    for value in bad:
        row[field] = value
        with pytest.raises(ValueError, match=field):
            validate_rules(settings.rules)


def test_source_threshold_and_fallback_health_across_ci_jobs(settings, tmp_path, monkeypatch):
    def fail(*args, errors_out, **kwargs):
        errors_out.update(bis_news="ReadTimeout", federal_register="ConnectError")
        return []

    settings.rules["sources"]["bis_news"]["enabled"] = True
    settings.rules["sources"]["bis_news"]["failure_alert_threshold"] = 1
    settings.rules["dingtalk"]["ops_alerts_enabled"] = True
    monkeypatch.setattr(pipeline, "collect_all", fail)
    bot = DingTalkNotifier(environ={"DINGTALK_OPS_WEBHOOK_URL": "dummy"},
                           dingtalk_config=settings.rules["dingtalk"])
    sent = []
    monkeypatch.setattr(bot, "_post_payload", lambda payload, **kwargs: sent.append(payload))
    opts = dict(**_run_paths(tmp_path), sources=["bis_news", "federal_register"], notifiers=[bot])
    assert pipeline.run_pipeline(settings, no_notify=True, **opts).pending_notifications
    assert not sent
    assert pipeline.notify_pending(settings, **opts).ops_alerts_sent == 1
    assert "商务部" in sent[0]["markdown"]["text"] and "正常兜底" not in sent[0]["markdown"]["text"]
    health = SourceHealthStore(opts["state_dir"])
    assert "last_alerted_at" in health.failures["bis_news"]
    assert "last_alerted_at" not in health.failures["federal_register"]


def test_only_actual_veto_is_cached_and_failure_retries(settings, tmp_path, monkeypatch):
    calls = []
    dropped = _item("drop")
    delayed = _item("retry", "ft_rss")

    def post(self, url, **kwargs):
        source = json.loads(kwargs["json"]["messages"][-1]["content"])["source"]
        calls.append(source)
        if source == "ft_rss":
            raise httpx.ReadTimeout("offline")
        return _reply(url, decision="drop", reason_zh="未取得有效复核结果也可能是模型原话", match_tracks=[])

    monkeypatch.setattr(httpx.Client, "post", post)
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: deepcopy([dropped, delayed]))
    opts = dict(**_run_paths(tmp_path), notifiers=[])
    assert not pipeline.run_pipeline(settings, dry_run=True, **opts).hits
    assert not list(tmp_path.iterdir())
    calls.clear()
    for _ in range(2):
        assert not pipeline.run_pipeline(settings, **opts).hits
    assert calls == ["doj_news", "ft_rss", "ft_rss"]
    state = StateStore(opts["state_dir"])
    assert set(state.seen_ids) == {dropped.id}
    row = state.seen_ids[dropped.id]
    assert row["retired"] and row["vetoed"] and not row["notified"] and not row["pushed_channels"]
    assert not list(state.pending(["email"], now=NOW))
    assert not opts["feed_dir"].exists()


def test_veto_expiry_cleans_aliases_and_preserves_real_receipts(tmp_path):
    store = StateStore(tmp_path)
    veto = _item("veto", "federal_register", agency_group="DOJ",
                 source_metadata={"document_number": "2026-0001"})
    sent = _item("sent")
    store.record_veto(veto, now=NOW)
    store.seen_urls[SITE + "alias"] = veto.id
    store.record_veto(sent, now=NOW)
    store.mark_pushed(sent.id, "email")
    store.save(now=NOW + timedelta(days=60))
    other = StateStore(tmp_path)
    assert other.is_seen(veto)
    other.save(now=NOW + timedelta(days=60, seconds=1))
    for checked in (other, StateStore(tmp_path)):
        assert not checked.is_seen(veto) and veto.id not in checked.seen_urls.values()
        assert checked.is_seen(sent) and checked.seen_ids[sent.id]["notified"]
        assert not checked.is_seen(_item("other", "federal_register", agency_group="DOJ",
                                         source_metadata=veto.source_metadata))


def test_vetoed_stage_does_not_block_later_milestone_or_create_false_update(tmp_path):
    def bill(stage):
        return _item("bill", "congress_api", legislative_stage=stage, source_metadata={"bill_id": "119-s-10"})

    first, next_stage = bill("PASSED_HOUSE"), bill("PASSED_SENATE")
    state = StateStore(tmp_path)
    state.record_veto(first, now=NOW)
    state.save(now=NOW)
    state = StateStore(tmp_path)
    assert state.is_seen(first) and not state.is_seen(next_stage)
    state.record(next_stage, now=NOW)
    assert not next_stage.is_stage_update
    state.save(now=NOW + timedelta(days=61))
    checked = StateStore(tmp_path)
    assert not checked.is_seen(first) and checked.is_seen(next_stage)
    assert checked.bill_stages == {"119-s-10": ["PASSED_SENATE"]}


def test_repair_non_media_veto_and_no_body_backfill(settings, tmp_path, monkeypatch):
    opts = _run_paths(tmp_path)
    feed, state = FeedBuilder(opts["feed_dir"]), StateStore(opts["state_dir"])
    dropped, empty, timeout = (_item("veto", "kharon_rss", content_text="Huawei sanctions"),
                               _item("empty", "whitehouse_rss"),
                               _item("timeout", ai_summary_zh="保留原导读", ai_reason_zh="既有依据"))
    # An old import may have a feed archive without a corresponding state row.
    for item in (empty, timeout):
        state.record(item, now=NOW)
    state.save(now=NOW)
    feed.publish([dropped, empty, timeout], now=NOW)
    monkeypatch.setattr(pipeline, "_refetch", lambda *args: ("", []))

    def post(self, url, **kwargs):
        material = json.loads(kwargs["json"]["messages"][1]["content"])
        if material["source"] == "kharon_rss":
            return _reply(url, decision="drop", reason_zh="仅顺带提及", match_tracks=[])
        if material["source"] == "doj_news":
            raise httpx.ReadTimeout("offline")
        assert not material["content"]
        return _reply(url, decision="keep", match_tracks=material["match_tracks"], reason_zh="依据",
                      title_zh="标题", summary_zh="新导读", translation_zh="", is_china_related=True,
                      china_focus_zh="中兴通讯")

    monkeypatch.setattr(httpx.Client, "post", post)
    result = pipeline.repair_feed(settings, **opts)
    assert (result.removed, result.translated) == (1, 1)
    assert StateStore(opts["state_dir"]).seen_ids[dropped.id]["retired"]
    assert (opts["feed_dir"] / dropped.article_path).exists()
    assert {i["id"] for i in feed.read_index()["items"]} == {empty.id, timeout.id}
    assert feed.load_article(timeout.id).ai_reason_zh == timeout.ai_reason_zh
    filled = feed.load_article(empty.id)
    assert not filled.ai_translation_zh and filled.ai_title_zh == "标题" and filled.ai_summary_zh == "新导读"
    assert filled.china_focus_zh == "中兴通讯"


@pytest.mark.parametrize("response", ["keep", "timeout", "drop"])
def test_formal_publication_silent_review_keeps_receipts(settings, tmp_path, monkeypatch, response):
    opts = _run_paths(tmp_path)
    feed, state = FeedBuilder(opts["feed_dir"]), StateStore(opts["state_dir"])
    pi = _item("filing", "federal_register", agency_group="DOJ", content_text="Filing",
               source_metadata={"public_inspection": True, "document_number": "2026-12345"},
               ai_title_zh="原中文标题", ai_reason_zh="未取得有效复核结果", ai_translation_zh="初译" if response == "keep" else "")
    official = Article("federal_register", "IEEPA final action", SITE + "formal", NOW + timedelta(days=1),
                       "Final text", agency_group="DOJ", source_metadata={"document_number": "2026-12345"})
    feed.publish([pi], now=NOW)
    state.mark_pushed(state.record(pi, now=NOW), "email")
    old_digest = state.seen_ids[pi.id]["title_hash"]
    state.save(now=NOW)
    bot = Mock(channel="email", enabled=True)
    calls = []

    def post(self, url, **kwargs):
        material = json.loads(kwargs["json"]["messages"][1]["content"])
        calls.append(material["content"])
        if response == "timeout":
            raise httpx.ReadTimeout("offline")
        if response == "drop":
            return _reply(url, decision="drop", match_tracks=[], reason_zh="无关")
        return _reply(url, decision="keep", match_tracks=material["match_tracks"],
                      reason_zh="已复核", translation_zh="正式译文", title_zh="重新拟定的标题")

    monkeypatch.setattr(httpx.Client, "post", post)
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [official])
    for _ in range(2):
        result = pipeline.run_pipeline(settings, notifiers=[bot], **opts)
        assert not result.hits and not result.attempted and not result.pending_notifications
    bot.send.assert_not_called()
    assert calls == ["Final text"]
    saved = feed.load_article(pi.id)
    assert saved.ai_title_zh == pi.ai_title_zh and saved.published_at == pi.published_at
    assert saved.ai_translation_zh == ("正式译文" if response == "keep" else "")
    assert saved.source_metadata["formal_publication_date"] == "2026-12-30"
    assert "联邦公报正式刊登日期 2026-12-30" in (opts["feed_dir"] / saved.web_archive_path).read_text("utf-8")
    state = StateStore(opts["state_dir"])
    record = state.seen_ids[pi.id]
    assert record["title_hash"] != old_digest and record["pushed_channels"] == ["email"]
    assert not record.get("retired") and state.find_id(official) == pi.id
    assert state.is_seen(Article("doj_news", official.title, SITE + "another", pi.published_at))
    assert not state.is_seen(Article("doj_news", pi.title, SITE + "another", pi.published_at))


@pytest.mark.parametrize("incoming_promotion", [True, False])
def test_merge_preserves_formal_title_urls_flags_and_bill_stages(tmp_path, incoming_promotion):
    left, right = StateStore(tmp_path / "left"), StateStore(tmp_path / "right")
    pi = _item("filing", "federal_register", agency_group="DOJ", source_metadata={"document_number": "x"})
    formal = deepcopy(pi)
    formal.url, formal.title = SITE + "formal", "Official sanctions"
    common = _item("both")
    for state, channel, stage in ((left, "email", "PASSED_HOUSE"), (right, "feishu", "PASSED_SENATE")):
        state.record(pi, now=NOW)
        if (state is right) == incoming_promotion:
            state.update_fr_url(formal)
            assert state.find_id(_item("filing", "doj_news")) == pi.id
            assert not state.is_seen(Article("doj_news", pi.title, SITE + "other", NOW))
        state.mark_pushed(pi.id, channel)
        state.record(_item("bill", "congress_api", legislative_stage=stage,
                           source_metadata={"bill_id": "119-s-1"}), now=NOW)
        if state is left:
            state.mark_pushed(state.record(common, now=NOW), channel)
        else:
            state.record_veto(common, now=NOW)
        state.save(now=NOW)
    assert left.merge_from(right.path.parent)
    left.save(now=NOW)
    merged = StateStore(left.path.parent)
    assert not merged.merge_from(right.path.parent)
    assert merged.seen_urls[pi.url] == merged.seen_urls[formal.url] == pi.id
    assert merged.seen_ids[pi.id]["url"] == formal.url
    assert merged.is_seen(Article("doj_news", formal.title, SITE + "other", NOW))
    assert merged.seen_ids[pi.id]["pushed_channels"] == ["email", "feishu"]
    assert merged.bill_stages["119-s-1"] == ["PASSED_HOUSE", "PASSED_SENATE"]
    assert all(merged.seen_ids[common.id][flag] for flag in ("retired", "notified", "vetoed"))


def test_web_pure_date_and_investigation_label(tmp_path):
    article = Article("kharon_rss", "Investigation", SITE + "study", "2026-12-29",
                      match_tracks=["CHINA_SANCTIONS"], source_metadata={"paywalled": True})
    feed = FeedBuilder(tmp_path)
    feed.publish([article, _item("timed")], now=NOW)
    index = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    assert [t.text for t in index.select("time")] == ["2026-12-29 12:00 UTC", "2026-12-29"]
    page = BeautifulSoup((tmp_path / article.web_archive_path).read_text("utf-8"), "html.parser")
    assert page.time.text == "2026-12-29" and "Kharon 调查原文" in page.select_one(".button").text
    assert "外媒公开导语" not in page.text
