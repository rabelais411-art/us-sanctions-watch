"""v2.7.0 cross-source story deduplication, coverage attachment, and rendering tests."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import httpx
import pytest
from bs4 import BeautifulSoup

from sanctions_watch import cli, pipeline
from sanctions_watch.classifier import StoryDeduplicator
from sanctions_watch.config import STORY_DEDUP_DEFAULTS, load_config, validate_rules
from sanctions_watch.models import (AGENCY_LABELS, MEDIA_AGENCIES, OFFICIAL_AGENCIES, OSINT_AGENCIES,
                                    Article, make_related_coverage_entry, merge_related_coverage,
                                    source_authority_tier)
from sanctions_watch.notifiers.base import (NotificationOutcome, article_labels, related_coverage_summary,
                                            story_update_notice)
from sanctions_watch.notifiers.dingtalk_cards import _LIMIT, _size, build_article_payload
from sanctions_watch.notifiers.email_smtp import _bodies as email_bodies
from sanctions_watch.notifiers.feishu import FeishuNotifier
from sanctions_watch.publisher.feed_builder import FeedBuilder, write_json_atomic
from sanctions_watch.publisher.state_store import StateStore

NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
SITE = "https://sanctions.test"


def _settings(*, llm: bool = True):
    env = {"LLM_API_BASE": "https://llm.test/v1", "LLM_MODEL": "mock", "LLM_API_KEY": "stub-key"} if llm else {}
    return load_config(environ=env)


def _article(
    source: str,
    title: str,
    url: str,
    *,
    published_at: datetime = NOW,
    content: str = "",
    china: bool = True,
    ai_title_zh: str = "",
    ai_summary_zh: str = "",
    china_focus_zh: str = "",
    **extra,
) -> Article:
    tracks = ["CHINA_SANCTIONS"] if china else ["GLOBAL_SANCTIONS_CONTROL"]
    body = content or (
        "OFAC designated Shandong Teapot Refinery Co., Ltd. and Hong Kong Maritime Ltd. "
        "for facilitating sanctioned Iranian oil shipments to China."
    )
    return Article(
        source=source,
        title=title,
        url=url,
        published_at=published_at.isoformat(),
        content_text=body,
        match_tracks=tracks,
        matched_rules=["china:china", "sanctions:ofac"],
        is_china_related=china,
        ai_title_zh=ai_title_zh,
        ai_summary_zh=ai_summary_zh,
        ai_reason_zh="涉及受制裁中国主体。",
        china_focus_zh=china_focus_zh or ("Shandong Teapot Refinery Co., Ltd.（山东某炼厂）被列入SDN清单。" if china else ""),
        **extra,
    )


def _llm_response(payload: dict) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}]})


def test_story_dedup_config_defaults_and_validation():
    settings = _settings(llm=False)
    assert settings.rules["story_dedup"] == STORY_DEDUP_DEFAULTS
    assert settings.rules["story_dedup"]["window_hours"] == 72

    legacy = copy.deepcopy(settings.rules)
    del legacy["story_dedup"]
    validate_rules(legacy)
    assert legacy["story_dedup"] == STORY_DEDUP_DEFAULTS

    for key, bad in [
        ("enabled", "yes"),
        ("dedup_media_sources", 1),
        ("dedup_osint_sources", None),
        ("window_hours", 0),
        ("window_hours", True),
        ("max_candidates", -1),
        ("timeout_seconds", 0),
        ("max_related_coverage", 0),
        ("max_retries", -1),
        ("retry_backoff_seconds", -0.5),
        ("retry_backoff_seconds", float("nan")),
    ]:
        broken = copy.deepcopy(settings.rules)
        broken["story_dedup"][key] = bad
        with pytest.raises(ValueError):
            validate_rules(broken)


def test_authority_tiers_and_related_coverage_sanitization():
    assert source_authority_tier(_article("ofac_recent", "OFAC", "https://ofac.test/1")) == 1
    assert source_authority_tier(_article("doj_api", "DOJ", "https://doj.test/1")) == 1
    assert source_authority_tier(_article("govinfo_bills", "Bill", "https://govinfo.test/1")) == 1
    assert source_authority_tier(_article("house_ccp_rss", "Letter", "https://house.test/1")) == 2
    assert source_authority_tier(_article("kharon_rss", "Kharon", "https://kharon.test/1")) == 2
    assert source_authority_tier(_article("iranwatch_rss", "IW", "https://iw.test/1")) == 2
    assert source_authority_tier(_article("c4ads_rss", "C4ADS", "https://c4ads.test/1")) == 2
    assert source_authority_tier(_article("occrp_rss", "OCCRP", "https://occrp.test/1")) == 2
    assert source_authority_tier(_article("wikiran", "WikIran", "https://wikiran.test/1")) == 2
    assert source_authority_tier(_article("bloomberg_rss", "BBG", "https://bbg.test/1")) == 3
    assert source_authority_tier(_article("scmp_rss", "SCMP", "https://scmp.test/1")) == 3
    assert source_authority_tier(_article("ft_rss", "FT", "https://ft.test/1")) == 3
    assert source_authority_tier(_article("nyt_rss", "NYT", "https://nyt.test/1")) == 3

    for group in OFFICIAL_AGENCIES:
        assert source_authority_tier({"source": "federal_register", "agency_group": group}) == 1
    for group in OSINT_AGENCIES:
        assert source_authority_tier({"source": "kharon_rss", "agency_group": group}) == 2
    for group in MEDIA_AGENCIES:
        assert source_authority_tier({"source": "ft_rss", "agency_group": group}) == 3
    assert len(AGENCY_LABELS) == 19

    a = _article("scmp_rss", "SCMP report", "https://scmp.test/a?utm_source=x", ai_title_zh="南早报道")
    entry = make_related_coverage_entry(a)
    assert entry["url"] == "https://scmp.test/a"
    assert entry["relation"] == "coverage"

    merged = merge_related_coverage(
        [entry],
        [
            entry,  # duplicate by id
            {**entry, "id": "ft-20261230-1234567890", "url": "https://scmp.test/a"},  # duplicate by url
            {**entry, "id": "ft-20261230-1234567891", "url": "javascript:alert(1)"},  # rejected scheme
            {**entry, "id": "../etc/passwd", "url": "https://ft.test/bad"},  # rejected id
            {**entry, "id": "ft-20261230-1234567892", "agency_group": "FT", "agency_label": "金融时报 FT",
             "url": "https://ft.test/good", "relation": "prior_report"},
        ],
        limit=15,
    )
    assert [row["id"] for row in merged] == [a.id, "ft-20261230-1234567892"]
    assert merged[1]["relation"] == "prior_report"

    with pytest.raises(ValueError, match="story_parent_id"):
        _article("scmp_rss", "Bad parent", "https://scmp.test/bad", story_parent_id="../escape")


def test_candidate_selection_window_and_authority_boundaries():
    settings = _settings()
    deduper = StoryDeduplicator(settings)
    ofac = _article("ofac_recent", "OFAC sanctions", "https://ofac.test/1", published_at=NOW)
    kharon = _article("kharon_rss", "Kharon probe", "https://kharon.test/1", published_at=NOW - timedelta(hours=12))
    bbg_in = _article("bloomberg_rss", "BBG in window", "https://bbg.test/1", published_at=NOW - timedelta(hours=71))
    bbg_out = _article("bloomberg_rss", "BBG expired", "https://bbg.test/2", published_at=NOW - timedelta(hours=73))
    scmp = _article("scmp_rss", "SCMP report", "https://scmp.test/1", published_at=NOW)
    house = _article("house_ccp_rss", "House letter", "https://house.test/1", published_at=NOW)
    pool = [ofac, kharon, bbg_in, bbg_out]

    # T3 media sees T1, T2, and T3 within 72h, excluding >72h.
    mode, cands = deduper.select_candidates(scmp, pool)
    assert mode == "external"
    assert [c["id"] for c in cands] == [ofac.id, kharon.id, bbg_in.id]

    # T2 OSINT sees only T1 and T2 (never T3 media).
    iw = _article("iranwatch_rss", "IranWatch summary", "https://iw.test/1", published_at=NOW)
    mode, cands = deduper.select_candidates(iw, pool)
    assert mode == "external"
    assert [c["id"] for c in cands] == [ofac.id, kharon.id]

    # House CCP investigation letters are never suppressed.
    assert deduper.select_candidates(house, pool) == ("skip", [])

    # T1 China-related official only checks external reports for prior_report linking.
    mode, cands = deduper.select_candidates(ofac, [kharon, bbg_in, bbg_out])
    assert mode == "official_prior"
    assert [c["id"] for c in cands] == [kharon.id, bbg_in.id]

    # T1 non-China official skips completely.
    non_china = _article("ofac_recent", "OFAC global", "https://ofac.test/2", published_at=NOW, china=False)
    assert deduper.select_candidates(non_china, pool) == ("skip", [])

    # Feature toggles suppress respective calls.
    settings.rules["story_dedup"]["dedup_media_sources"] = False
    assert StoryDeduplicator(settings).select_candidates(scmp, pool) == ("skip", [])
    settings.rules["story_dedup"]["dedup_osint_sources"] = False
    assert StoryDeduplicator(settings).select_candidates(iw, pool) == ("skip", [])


def test_story_deduplicator_decisions_and_fail_open_guards():
    settings = _settings()
    ofac = _article("ofac_recent", "OFAC sanctions Shandong refiner", "https://ofac.test/1",
                    ai_title_zh="OFAC制裁山东某炼厂")
    scmp = _article("scmp_rss", "US blacklists Shandong teapot refiner", "https://scmp.test/1",
                    ai_title_zh="美将山东炼厂列入黑名单")
    iw = _article("iranwatch_rss", "Iran Watch summary of OFAC move", "https://iw.test/1")
    bbg = _article("bloomberg_rss", "BBG prior scoop", "https://bbg.test/1", published_at=NOW - timedelta(hours=6))

    # 1) External media pure duplicate -> SAME_EVENT_NO_NEW_INFO
    client = httpx.Client(transport=httpx.MockTransport(lambda req: _llm_response({
        "relation": "SAME_EVENT_NO_NEW_INFO",
        "matched_id": ofac.id,
        "update_note_zh": "",
        "reason_zh": "同为OFAC制裁该山东炼厂，无新增实质信息。",
    })))
    with StoryDeduplicator(settings, client=client) as deduper:
        res = deduper.evaluate(scmp, [ofac])
    assert res["relation"] == "SAME_EVENT_NO_NEW_INFO" and res["matched_id"] == ofac.id

    # 2) Material update -> keeps update_note_zh
    client = httpx.Client(transport=httpx.MockTransport(lambda req: _llm_response({
        "relation": "SAME_EVENT_MATERIAL_UPDATE",
        "matched_id": ofac.id,
        "update_note_zh": "补充披露了2家香港壳公司及涉事油轮IMO编号。",
        "reason_zh": "新增实体穿透证据。",
    })))
    with StoryDeduplicator(settings, client=client) as deduper:
        res = deduper.evaluate(iw, [ofac])
    assert res["relation"] == "SAME_EVENT_MATERIAL_UPDATE"
    assert res["matched_id"] == ofac.id
    assert "香港壳公司" in res["update_note_zh"]

    # 3) Official reverse-links prior external scoop without suppressing official item
    client = httpx.Client(transport=httpx.MockTransport(lambda req: _llm_response({
        "prior_report_ids": [bbg.id, "nonexistent-id"],
        "reason_zh": "彭博此前已预告本次列名行动。",
    })))
    with StoryDeduplicator(settings, client=client) as deduper:
        res = deduper.evaluate(ofac, [bbg])
    assert res["relation"] == "NEW_EVENT" and res["prior_report_ids"] == [bbg.id]

    # 4) Hallucinated matched_id, missing update_note_zh, or HTTP 500 -> Fail-Open NEW_EVENT
    for bad_response in [
        lambda req: _llm_response({"relation": "SAME_EVENT_NO_NEW_INFO", "matched_id": "fake-id",
                                   "update_note_zh": "", "reason_zh": "bad"}),
        lambda req: _llm_response({"relation": "SAME_EVENT_MATERIAL_UPDATE", "matched_id": ofac.id,
                                   "update_note_zh": "", "reason_zh": "missing note"}),
        lambda req: httpx.Response(500, text="server error"),
    ]:
        client = httpx.Client(transport=httpx.MockTransport(bad_response))
        with StoryDeduplicator(settings, client=client, sleep=lambda _: None) as deduper:
            res = deduper.evaluate(scmp, [ofac])
        assert res["relation"] == "NEW_EVENT" and res["matched_id"] == ""


def _mock_reviewer_keep(article: Article, rules):
    article.match_tracks = list(rules.match_tracks)
    article.is_china_related = "CHINA_SANCTIONS" in rules.match_tracks
    if not article.ai_title_zh:
        article.ai_title_zh = "中文：" + article.title[:40]
    if not article.ai_summary_zh:
        article.ai_summary_zh = "中文导读摘要。"
    if article.is_china_related and not article.china_focus_zh:
        article.china_focus_zh = "Shandong Teapot Refinery Co., Ltd.（山东某炼厂）。"
    return {
        "decision": "keep",
        "match_tracks": article.match_tracks,
        "title_zh": article.ai_title_zh,
        "reason_zh": "涉及受制裁中国主体。",
        "summary_zh": article.ai_summary_zh,
        "translation_zh": "中文译文。",
        "is_china_related": article.is_china_related,
        "china_focus_zh": article.china_focus_zh,
    }


def _mock_notifier(channel: str = "dingtalk"):
    bot = MagicMock()
    bot.channel = channel
    bot.enabled = True
    bot.send.side_effect = lambda a: NotificationOutcome(channel, sent=1)
    return bot


def test_pipeline_same_run_race_prefers_official_and_attaches_media(tmp_path, monkeypatch):
    settings = _settings()
    ofac = _article("ofac_recent", "Treasury Sanctions Shandong Teapot Refinery Co. for Iranian Oil",
                    "https://ofac.test/refinery", published_at=NOW, ai_title_zh="OFAC制裁山东某炼厂")
    bbg = _article("bloomberg_rss", "US Sanctions Chinese Teapot Refiner Over Iranian Crude",
                   "https://bbg.test/refinery", published_at=NOW - timedelta(minutes=20),
                   ai_title_zh="彭博：美制裁中国地炼厂")
    scmp = _article("scmp_rss", "Washington blacklists Shandong refiner in Iran sanctions push",
                    "https://scmp.test/refinery", published_at=NOW - timedelta(minutes=10),
                    ai_title_zh="南早：美将山东炼厂列入制裁清单")

    def fake_dedup(self, article, pool):
        by_group = {(c.agency_group if isinstance(c, Article) else c["agency_group"]):
                    (c.id if isinstance(c, Article) else c["id"]) for c in pool}
        if article.agency_group in MEDIA_AGENCIES and "OFAC" in by_group:
            return {"relation": "SAME_EVENT_NO_NEW_INFO", "matched_id": by_group["OFAC"],
                    "update_note_zh": "", "reason_zh": "复述官方制裁公告。", "prior_report_ids": []}
        return {"relation": "NEW_EVENT", "matched_id": "", "update_note_zh": "", "reason_zh": "",
                "prior_report_ids": []}

    # Feed in reverse authority order (media before official) to verify authority sorting.
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [bbg, scmp, ofac])
    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda self, a, r: _mock_reviewer_keep(a, r))
    monkeypatch.setattr(StoryDeduplicator, "evaluate", fake_dedup)
    bot = _mock_notifier("email")
    res = pipeline.run_pipeline(
        settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
        base_web_url=SITE, now=NOW, notifiers=[bot],
    )
    assert [a.id for a in res.hits] == [ofac.id]
    assert res.merged == 2
    assert res.attempted == 1
    bot.send.assert_called_once()

    store = StateStore(tmp_path / "data")
    assert store.seen_ids[bbg.id]["retired"] is True
    assert store.seen_ids[bbg.id]["merged_into"] == ofac.id
    assert store.seen_ids[scmp.id]["merged_into"] == ofac.id
    assert list(store.pending(["email"], now=NOW + timedelta(hours=1))) == []

    # 60-day veto cleanup must NOT evict merged_into records.
    store.save(now=NOW + timedelta(days=90))
    reloaded = StateStore(tmp_path / "data")
    assert bbg.id in reloaded.seen_ids and scmp.id in reloaded.seen_ids

    feed = FeedBuilder(tmp_path / "feed", SITE)
    saved = feed.load_article(ofac.id)
    assert [row["agency_group"] for row in saved.related_coverage] == ["BLOOMBERG", "SCMP"]
    index = feed.read_index()
    assert len(index["items"]) == 1
    assert index["items"][0]["related_coverage_count"] == 2
    assert "related_coverage" not in index["items"][0]

    detail_html = (tmp_path / "feed" / saved.web_archive_path).read_text("utf-8")
    assert "同期与其他信源报道（2）" in detail_html
    assert "彭博 Bloomberg" in detail_html and "南华早报 SCMP" in detail_html
    index_html = (tmp_path / "feed/index.html").read_text("utf-8")
    assert "+2 家同期报道" in index_html


def test_pipeline_cross_run_attach_does_not_renotify_parent_and_skips_repeat_media(tmp_path, monkeypatch):
    settings = _settings()
    ofac = _article("ofac_recent", "Treasury Sanctions Shandong Teapot Refinery Co.",
                    "https://ofac.test/r1", published_at=NOW, ai_title_zh="OFAC制裁山东炼厂")
    ft = _article("ft_rss", "US targets Chinese refiner over Iran crude",
                  "https://ft.test/r1", published_at=NOW + timedelta(hours=5), ai_title_zh="FT：美制裁中国炼厂")
    kharon = _article("kharon_rss", "Kharon Uncovers Hidden Ownership Behind Shandong Teapot Refinery",
                      "https://kharon.test/r1", published_at=NOW + timedelta(hours=6),
                      ai_title_zh="Kharon起底山东炼厂幕后实控网络")
    iw = _article("iranwatch_rss", "Iran Watch Recap of OFAC Action on Shandong Refiner",
                  "https://iw.test/r1", published_at=NOW + timedelta(hours=7),
                  ai_title_zh="IranWatch转载OFAC对山东炼厂制裁")

    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda self, a, r: _mock_reviewer_keep(a, r))
    bot = _mock_notifier("email")

    # Run 1: Official release archived and delivered.
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [ofac])
    monkeypatch.setattr(StoryDeduplicator, "evaluate", lambda self, a, p: {
        "relation": "NEW_EVENT", "matched_id": "", "update_note_zh": "", "reason_zh": "", "prior_report_ids": [],
    })
    r1 = pipeline.run_pipeline(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
                               base_web_url=SITE, now=NOW, notifiers=[bot])
    assert [a.id for a in r1.hits] == [ofac.id] and bot.send.call_count == 1

    # Run 2: FT pure duplicate -> attach to OFAC; IranWatch pure recap -> attach; Kharon new evidence -> material update!
    def run2_dedup(self, article, pool):
        if article.agency_group in {"FT", "IRANWATCH"}:
            return {"relation": "SAME_EVENT_NO_NEW_INFO", "matched_id": ofac.id,
                    "update_note_zh": "", "reason_zh": "纯复述已有官方公告。", "prior_report_ids": []}
        if article.agency_group == "KHARON":
            return {"relation": "SAME_EVENT_MATERIAL_UPDATE", "matched_id": ofac.id,
                    "update_note_zh": "起底新增3家香港壳公司及实控人持股链路。", "reason_zh": "独立穿透证据。",
                    "prior_report_ids": []}
        return {"relation": "NEW_EVENT", "matched_id": "", "update_note_zh": "", "reason_zh": "",
                "prior_report_ids": []}

    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [ft, kharon, iw])
    monkeypatch.setattr(StoryDeduplicator, "evaluate", run2_dedup)
    r2 = pipeline.run_pipeline(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
                               base_web_url=SITE, now=NOW + timedelta(hours=8), notifiers=[bot])
    assert [a.id for a in r2.hits] == [kharon.id]
    assert r2.merged == 2
    # Parent OFAC was NOT re-sent; only Kharon material update was delivered.
    assert bot.send.call_count == 2
    sent_kharon = bot.send.call_args.args[0]
    assert sent_kharon.story_parent_id == ofac.id
    assert "3家香港壳公司" in sent_kharon.story_update_note_zh

    feed = FeedBuilder(tmp_path / "feed", SITE)
    updated_ofac = feed.load_article(ofac.id)
    assert {row["agency_group"] for row in updated_ofac.related_coverage} == {"FT", "IRANWATCH"}

    kharon_html = (tmp_path / "feed" / sent_kharon.web_archive_path).read_text("utf-8")
    assert "进展更新" in kharon_html
    assert f'href="{ofac.id}.html"' in kharon_html

    # Run 3: Re-seeing FT & IranWatch hits StateStore immediately (0 review, 0 dedup).
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [ft, iw])
    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda *a: pytest.fail("should not review merged item"))
    monkeypatch.setattr(StoryDeduplicator, "evaluate", lambda *a: pytest.fail("should not dedup merged item"))
    r3 = pipeline.run_pipeline(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
                               base_web_url=SITE, now=NOW + timedelta(hours=9), notifiers=[bot])
    assert r3.duplicates == 2 and not r3.hits and r3.merged == 0 and bot.send.call_count == 2


def test_official_release_never_suppressed_and_reverse_links_prior_scoop(tmp_path, monkeypatch):
    settings = _settings()
    bbg = _article("bloomberg_rss", "Exclusive: US Set to Blacklist Chinese Tanker Firm",
                   "https://bbg.test/scoop", published_at=NOW, ai_title_zh="彭博独家：美拟制裁中资油轮企业")
    ofac = _article("ofac_recent", "Treasury Designates Chinese Tanker Firm for Sanctions Evasion",
                    "https://ofac.test/official", published_at=NOW + timedelta(hours=18),
                    ai_title_zh="OFAC正式制裁中资油轮企业")

    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda self, a, r: _mock_reviewer_keep(a, r))
    bot = _mock_notifier("email")

    # Run 1: Media scoop published first.
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [bbg])
    monkeypatch.setattr(StoryDeduplicator, "evaluate", lambda self, a, p: {
        "relation": "NEW_EVENT", "matched_id": "", "update_note_zh": "", "reason_zh": "", "prior_report_ids": [],
    })
    pipeline.run_pipeline(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
                          base_web_url=SITE, now=NOW, notifiers=[bot])

    # Run 2: Official release lands; must be delivered AND attach prior Bloomberg scoop.
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [ofac])
    monkeypatch.setattr(StoryDeduplicator, "evaluate", lambda self, a, p: {
        "relation": "NEW_EVENT", "matched_id": "", "update_note_zh": "", "reason_zh": "匹配此前放风",
        "prior_report_ids": [bbg.id],
    })
    r2 = pipeline.run_pipeline(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
                               base_web_url=SITE, now=NOW + timedelta(hours=19), notifiers=[bot])
    assert [a.id for a in r2.hits] == [ofac.id]
    assert bot.send.call_count == 2
    saved_ofac = FeedBuilder(tmp_path / "feed", SITE).load_article(ofac.id)
    assert len(saved_ofac.related_coverage) == 1
    assert saved_ofac.related_coverage[0]["id"] == bbg.id
    assert saved_ofac.related_coverage[0]["relation"] == "prior_report"
    html = (tmp_path / "feed" / saved_ofac.web_archive_path).read_text("utf-8")
    assert "此前报道" in html and "彭博 Bloomberg" in html


def test_dry_run_does_not_mutate_parent_archive_or_state(tmp_path, monkeypatch):
    settings = _settings()
    ofac = _article("ofac_recent", "OFAC sanctions Chinese bank", "https://ofac.test/bank", published_at=NOW)
    scmp = _article("scmp_rss", "US sanctions Chinese bank", "https://scmp.test/bank",
                    published_at=NOW + timedelta(hours=2))
    feed = FeedBuilder(tmp_path / "feed", SITE)
    feed.publish([ofac], now=NOW)
    store = StateStore(tmp_path / "data")
    store.record(ofac, now=NOW)
    store.save(now=NOW)

    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [scmp])
    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda self, a, r: _mock_reviewer_keep(a, r))
    monkeypatch.setattr(StoryDeduplicator, "evaluate", lambda self, a, p: {
        "relation": "SAME_EVENT_NO_NEW_INFO", "matched_id": ofac.id,
        "update_note_zh": "", "reason_zh": "duplicate", "prior_report_ids": [],
    })
    res = pipeline.run_pipeline(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
                                base_web_url=SITE, now=NOW + timedelta(hours=3), dry_run=True)
    assert res.merged == 1 and not res.hits
    assert feed.load_article(ofac.id).related_coverage == []
    assert scmp.id not in StateStore(tmp_path / "data").seen_ids


def test_notifications_render_update_badge_coverage_summary_and_stay_within_budget():
    ofac = _article("ofac_recent", "OFAC Sanctions Refiner", "https://ofac.test/1")
    bbg = _article("bloomberg_rss", "BBG Report", "https://bbg.test/1")
    ft = _article("ft_rss", "FT Report", "https://ft.test/1")
    updated = _article(
        "scmp_rss", "SCMP Follow-up", "https://scmp.test/follow",
        ai_title_zh="南早跟进披露新增受制裁香港实体",
        ai_summary_zh="南华早报披露两家新增关联实体。",
        story_parent_id=ofac.id,
        story_update_note_zh="新增披露两家香港壳公司及涉事港口名称。",
        related_coverage=[
            make_related_coverage_entry(bbg, relation="coverage"),
            make_related_coverage_entry(ft, relation="prior_report"),
        ],
    )
    labels = article_labels(updated)
    assert "【进展更新】" in labels.prefix
    assert story_update_notice(updated) == "新增披露两家香港壳公司及涉事港口名称。"
    summary = related_coverage_summary(updated)
    assert "同期及此前其他信源" in summary and "彭博 Bloomberg" in summary and "金融时报 FT" in summary

    ding_payload = build_article_payload(updated, SITE, card_mode="compact")
    assert _size(ding_payload) <= _LIMIT
    text = ding_payload["actionCard"]["text"]
    assert "【进展更新】" in ding_payload["actionCard"]["title"]
    assert "**进展更新**" in text and "两家香港壳公司" in text
    assert "彭博 Bloomberg" in text

    feishu_card = FeishuNotifier(environ={})._card(updated)
    feishu_text = json.dumps(feishu_card, ensure_ascii=False)
    assert "【进展更新】" in feishu_text and "进展更新" in feishu_text and "彭博 Bloomberg" in feishu_text

    plain, html = email_bodies(updated, updated.content_text, False, SITE)
    assert "【进展更新】" in plain and "进展更新" in plain and "彭博 Bloomberg" in plain
    assert "进展更新" in html and "彭博 Bloomberg" in html


def test_ci_three_way_merge_preserves_related_coverage_and_merged_state(tmp_path):
    ofac = _article("ofac_recent", "OFAC Action", "https://ofac.test/m1", published_at=NOW)
    bbg = _article("bloomberg_rss", "BBG Action", "https://bbg.test/m1", published_at=NOW)
    scmp = _article("scmp_rss", "SCMP Action", "https://scmp.test/m1", published_at=NOW)

    base_feed = FeedBuilder(tmp_path / "base", SITE)
    base_feed.publish([ofac], now=NOW)

    remote_feed = FeedBuilder(tmp_path / "remote", SITE)
    remote_ofac = copy.deepcopy(ofac)
    remote_ofac.related_coverage = [make_related_coverage_entry(bbg)]
    remote_feed.publish([remote_ofac], now=NOW + timedelta(minutes=10))

    local_feed = FeedBuilder(tmp_path / "local", SITE)
    local_ofac = copy.deepcopy(ofac)
    local_ofac.related_coverage = [make_related_coverage_entry(scmp)]
    local_feed.publish([local_ofac], now=NOW + timedelta(minutes=15))

    remote_feed.merge_archives(tmp_path / "base", tmp_path / "local", {ofac.id})
    merged_ofac = remote_feed.load_article(ofac.id)
    assert {row["agency_group"] for row in merged_ofac.related_coverage} == {"BLOOMBERG", "SCMP"}

    # StateStore merge preserves merged_into across concurrent workers.
    s_remote = StateStore(tmp_path / "state_remote")
    s_remote.record(ofac, now=NOW)
    s_remote.record_merged(bbg, ofac.id, now=NOW)
    s_remote.save(now=NOW)

    s_local = StateStore(tmp_path / "state_local")
    s_local.record(ofac, now=NOW)
    s_local.record_merged(scmp, ofac.id, now=NOW)
    s_local.save(now=NOW)

    assert s_remote.merge_from(tmp_path / "state_local") is True
    assert s_remote.seen_ids[bbg.id]["merged_into"] == ofac.id
    assert s_remote.seen_ids[scmp.id]["merged_into"] == ofac.id


def test_legacy_archive_loads_cleanly_without_v27_fields_and_cli_reports_merged(tmp_path, monkeypatch, capsys):
    builder = FeedBuilder(tmp_path / "feed", SITE)
    ofac = _article("ofac_recent", "Legacy Release", "https://ofac.test/legacy")
    builder.publish([ofac], now=NOW)
    raw = json.loads((tmp_path / "feed" / ofac.article_path).read_text("utf-8"))
    for key in ("related_coverage", "story_parent_id", "story_update_note_zh"):
        raw.pop(key, None)
    write_json_atomic(tmp_path / "feed" / ofac.article_path, raw)
    restored = builder.load_article(ofac.id)
    assert restored.related_coverage == []
    assert restored.story_parent_id == "" and restored.story_update_note_zh == ""

    monkeypatch.setattr(cli, "run_pipeline", lambda *a, **kw: pipeline.RunResult(
        collected=5, duplicates=1, merged=2, candidates=4, hits=[ofac]))
    assert cli.main(["--state-dir", str(tmp_path / "data"), "--feed-dir", str(tmp_path / "feed"), "--dry-run"]) == 0
    assert "跨源挂靠 2 条" in capsys.readouterr().out
