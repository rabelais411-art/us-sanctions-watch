"""Offline contracts for the v2.8 external sources and mandatory review."""

import json
from datetime import datetime, timezone

import httpx
import pytest
from bs4 import BeautifulSoup

from sanctions_watch import pipeline
from sanctions_watch.classifier import LLMReviewer, RulesEngine
from sanctions_watch.classifier.story_dedup import _EXTERNAL_PROMPT
from sanctions_watch.collectors import ICIJCollector, TheInsiderCollector, collect_all
from sanctions_watch.collectors import federal_register as fr
from sanctions_watch.config import load_config
from sanctions_watch.models import (
    AGENCY_LABELS, AGENCY_SHORT_LABELS, EXTERNAL_AGENCIES, FR_AGENCIES, MEDIA_AGENCIES,
    OFFICIAL_AGENCIES, OSINT_AGENCIES, Article, source_authority_tier,
)
from sanctions_watch.notifiers.base import original_label
from sanctions_watch.notifiers.dingtalk_cards import _SOURCE_NAMES, build_article_payload
from sanctions_watch.publisher import FeedBuilder

NOW = datetime(2026, 12, 30, 12, tzinfo=timezone.utc)
SITE = "https://example.test"
EXTERNAL = ("wikiran", "kharon_rss", "iranwatch_rss", "c4ads_rss", "occrp_rss", "icij_rss",
            "theinsider_rss", "trmlabs_rss", "chainalysis_rss", "sayari_rss",
            "ft_rss", "nyt_rss", "nyt_api", "bloomberg_rss", "scmp_rss")


@pytest.fixture
def settings():
    return load_config(environ={})


def test_groups_and_removed_agency(settings):
    assert (len(OFFICIAL_AGENCIES), len(OSINT_AGENCIES), len(MEDIA_AGENCIES)) == (11, 10, 4)
    assert "FCC" not in AGENCY_LABELS and "FCC" not in AGENCY_SHORT_LABELS
    slug = "federal-communications-commission"
    assert slug not in settings.rules["sources"]["federal_register"]["agencies"]
    assert slug not in FR_AGENCIES and fr.primary_agency([slug], [slug]) is None
    assert fr.SECURITY_GROUP == (fr.DOJ, fr.CBP, fr.DHS)
    assert {Article(s, "Title", SITE, NOW).agency_group for s in EXTERNAL} == EXTERNAL_AGENCIES
    assert set(EXTERNAL) <= set(settings.rules["llm_review"]["allow_llm_drop_for_sources"])


def _rss(*paths, body=""):
    rows = "".join(
        f"<item><title>Russian firms face sanctions</title><guid>{i}</guid>"
        f"<link>{SITE}{path}</link><pubDate>2026-12-30</pubDate>"
        f"<description>Short lead</description><content:encoded><![CDATA[{body}]]></content:encoded></item>"
        for i, path in enumerate(paths, 1)
    )
    return f'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>{rows}</channel></rss>'


def test_icij_detail_excludes_promotions_and_their_attachments(settings):
    cfg = settings.rules["sources"]["icij_rss"]
    assert cfg == dict(enabled=True, rss_url="https://www.icij.org/feed/", poll_interval_hours=6,
                       failure_alert_threshold=3, max_items_per_run=15)
    calls = []

    def fetch(url):
        calls.append(url)
        if url == cfg["rss_url"]:
            return _rss("/DoNaTe/", "/inside-ICIJ/about", "/report", body="China " * 70)
        noise = "".join(f'<div class="{name}">China<a href="/ad.pdf">Ad</a></div>' for name in (
            "inline-shortcode-wrap", "newsrelated-widget", "signup-newsletter-widget", "banner-donation-default",
        ))
        return (f'<article>China<div class="post-content"><p>Report</p>{noise}'
                '<aside>China</aside><a href="/real.pdf">Evidence</a></div></article>')

    row, = collect_all(settings, sources=ICIJCollector.sources, now=NOW, fetch=fetch)
    assert calls == [cfg["rss_url"], SITE + "/report"]
    assert row.native_id == "icij:3" and row.content_text == "Report\nEvidence"
    assert row.attachments == [{"url": SITE + "/real.pdf", "label": "Evidence"}]
    assert not RulesEngine(settings).classify(row).matched


@pytest.mark.parametrize("short", [False, True])
def test_insider_inline_and_detail_exclude_false_china_hit(settings, short):
    cfg = settings.rules["sources"]["theinsider_rss"]
    assert cfg == dict(enabled=True, rss_url="https://theins.press/en/feed", max_items_per_run=35)
    calls = []
    noise = ('<aside class="related-posts">China <a href="/ad.pdf">More</a></aside>'
             '<aside>Hong Kong</aside>')
    full = "Investigation into Russian sanctions. " * 10

    def fetch(url):
        calls.append(url)
        if url == cfg["rss_url"]:
            return _rss("/story", body=("<p>Brief</p>" if short else f"<p>{full}</p>") + noise)
        return f"<main>China<article>{full}{noise}</article></main>"

    row, = collect_all(settings, sources=TheInsiderCollector.sources, now=NOW, fetch=fetch)
    assert calls == [cfg["rss_url"]] + ([SITE + "/story"] if short else [])
    assert row.native_id == "theinsider:1" and row.content_text == full.strip()
    assert not row.attachments and not RulesEngine(settings).classify(row).matched


@pytest.mark.parametrize("source", EXTERNAL)
def test_uniform_external_gate_and_fail_closed(settings, source):
    engine = RulesEngine(settings)
    for title in (
        "Beijing comments on Russian, Iranian and North Korean sanctions",
        "China and Russia discuss sanctions on Iran",
        "China and the Entity List", "US chip export controls on Chinese companies",
        "Russian tycoon accused of sanctions evasion in Europe",
        "Iranian corruption investigation touches on China",
    ):
        assert not engine.classify(Article(source, title, SITE, NOW)).matched, title
    for title in (
        "Chinese businessman Li faces secondary sanctions", "OFAC sanctions Hong Kong broker Chan",
        "Macau citizen Wu investigated for sanctions evasion", "Huawei removed from BIS Entity List",
        "DoD names Chinese group Alpha under 1260H", "Shenzhen Delta Holdings added to UFLPA Entity List",
        "Chinese port refuses sanctioned oil tanker", "UnionPay curbs payments to sanctioned parties",
        "Hong Kong insurer ends coverage for sanctioned ships", "Chinese trust finances sanctions evasion",
    ):
        rule = engine.classify(Article(source, title, SITE, NOW))
        assert rule.match_tracks == ["CHINA_SANCTIONS"] and rule.gray_zone and not rule.high_confidence, title

    item = Article(source, "SPDB stops trade finance for sanctioned clients", SITE, NOW)
    with LLMReviewer(settings) as reviewer:
        assert reviewer.review(item)["decision"] == "drop" and reviewer.total_calls == 0
    settings.llm_api_key, settings.llm_api_base, settings.llm_model = "fixture", SITE, "mock"
    settings.rules["llm_review"]["max_retries"] = 0
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        reviewer = LLMReviewer(settings, client=client)
        assert reviewer.review(item)["decision"] == "drop" and reviewer.failed_calls == 1
        assert not reviewer.llm_vetoed_ids and not item.match_tracks


@pytest.mark.parametrize("title,focus", [
    ("Chinese citizen Li accused of evading sanctions", "中国公民李某被指规避制裁"),
    ("Hong Kong firm Delta removed from BIS Entity List", "香港企业 Delta 移出实体清单"),
    ("Chinese insurer covers sanctioned tanker", "中资保险机构为受制裁油轮承保"),
    ("SPDB stops trade finance for sanctioned clients", "浦发银行合规收缩"),
    ("Chinese port rejects sanctioned vessels", "中国港口合规拒接"),
    ("Russian firm investigated for sanctions evasion in Europe, China cited as background", ""),
])
def test_review_applies_keep_or_veto_to_ambiguous_reports(settings, title, focus):
    settings.llm_api_key, settings.llm_api_base, settings.llm_model = "fixture", SITE, "mock"
    item = Article("theinsider_rss", title, SITE, NOW)
    rule = RulesEngine(settings).classify(item)
    assert rule.gray_zone

    def respond(request):
        prompt = json.loads(request.content)["messages"][0]["content"]
        assert all(word in prompt for word in ("信用证", "中资券商", "合规收缩", "合规拒接", "洗钱", "腐败调查"))
        decision = dict(decision="keep" if focus else "drop", match_tracks=["CHINA_SANCTIONS"] if focus else [],
                        title_zh=focus, summary_zh="", translation_zh="", reason_zh=focus or "仅为背景提及",
                        is_china_related=bool(focus), china_focus_zh=focus)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(decision)}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        reviewer = LLMReviewer(settings, client=client)
        result = reviewer.review(item, rule)
        assert reviewer.succeeded_calls == 1
        assert result["decision"] == ("keep" if focus else "drop")
        assert item.china_focus_zh == focus and item.is_china_related == bool(focus)
        assert (item.id in reviewer.llm_vetoed_ids) == (not focus)


def test_finance_and_individual_signals(settings):
    engine = RulesEngine(settings)
    for term in ("Bank of China", "Agricultural Bank of China", "Postal Savings Bank", "CITIC Bank",
                 "Ping An Bank", "SPDB", "China Minsheng Bank", "China Everbright Bank", "Industrial Bank Co.",
                 "UnionPay", "PSBC", "ICBC", "BoCom", "CIPS"):
        assert engine.classify(Article("icij_rss", f"{term} faces sanctions", SITE, NOW)).gray_zone, term
    for non_china in (
        "ABC News reports BoC discusses Russian sanctions",
        "Industrial Bank of Korea reviews sanctions compliance",
        "CMB Logistics faces European sanctions",
    ):
        assert not engine.classify(Article("theinsider_rss", non_china, SITE, NOW)).matched, non_china
    for term in ("financial services", "trade finance", "letter of credit", "cross-border payment",
                 "remittance", "brokerage", "insurer", "insurance", "trust", "leasing", "payment processor",
                 "financial intermediary", "correspondent account", "businesswoman", "businesspeople",
                 "tycoon", "billionaire", "founder", "chairman", "director", "owner", "shareholder",
                 "national", "citizen", "official", "broker", "agent", "holdings", "group"):
        title = f"Chinese {term} linked to sanctions evasion"
        assert engine.classify(Article("theinsider_rss", title, SITE, NOW)).gray_zone, term


@pytest.mark.parametrize("source,name", [("icij_rss", "ICIJ"), ("theinsider_rss", "The Insider")])
def test_tier_labels_filters_and_repair(settings, tmp_path, monkeypatch, source, name):
    item = Article(source, "Chinese port rejects sanctioned vessels", SITE + "/report", NOW,
                   content_text="Chinese port ends cooperation.", ai_translation_zh="已有译文",
                   ai_reason_zh="已有研判", china_focus_zh="合规拒接")
    RulesEngine(settings).classify(item)
    assert source_authority_tier(item) == 2 and name in _EXTERNAL_PROMPT
    assert item.agency_group in OSINT_AGENCIES and item.id.startswith(source.removesuffix("_rss") + "-")
    assert _SOURCE_NAMES[source] == item.agency_label == ("ICIJ 跨国调查" if name == "ICIJ" else "The Insider 调查")
    card = build_article_payload(item)["actionCard"]
    assert card["title"].startswith("🕵️【开源调查·涉华】") and name in card["title"]
    assert original_label(item) == f"打开 {name} 调查原文（example.test）"
    assert card["btns"][0]["title"].endswith(original_label(item))
    feed = FeedBuilder(tmp_path / "feed", SITE)
    feed.publish([item], now=NOW)
    home = BeautifulSoup((tmp_path / "feed/index.html").read_text("utf-8"), "html.parser")
    assert [el["id"] for el in home.select('input[name="agency"]')] == [
        "agency-all", *(f"agency-{group}" for group in AGENCY_LABELS),
    ]
    assert len(AGENCY_LABELS) == 25 and feed.read_index()["schema_version"] == 1
    detail = (tmp_path / "feed" / item.web_archive_path).read_text("utf-8")
    assert f"{name} 调查原文" in detail

    # Fully translated OSINT entries still need a fresh review during repair.
    settings.llm_api_key, settings.llm_api_base, settings.llm_model = "fixture", SITE, "mock"
    settings.rules["llm_review"]["max_retries"] = 0
    settings.rules["llm_review"]["allow_llm_drop_for_sources"].remove(source)
    calls = []

    def post(self, url, **kwargs):
        prompt, material = kwargs["json"]["messages"]
        assert all(s in prompt["content"] for s in (*EXTERNAL, "合规拒接", "合规收缩", "不得误写为参与规避制裁"))
        calls.append(json.loads(material["content"])["source"])
        if len(calls) == 1:
            raise httpx.ReadTimeout("offline")
        decision = dict(decision="drop", match_tracks=[], reason_zh="仅为背景提及")
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": {"content": json.dumps(decision)}}]})

    monkeypatch.setattr(httpx.Client, "post", post)
    opts = dict(state_dir=tmp_path / "state", feed_dir=tmp_path / "feed", now=NOW)
    assert pipeline.repair_feed(settings, **opts).removed == 0
    assert feed.load_article(item.id).ai_translation_zh == "已有译文"
    assert pipeline.repair_feed(settings, **opts).removed == 1
    assert calls == [source, source] and not feed.read_index()["items"]


def test_repair_feed_retires_removed_fcc_archive_gracefully(settings, tmp_path):
    feed = FeedBuilder(tmp_path / "feed", SITE)
    kept_item = Article("ofac_recent", "OFAC sanctions shipping firm", SITE + "/ofac-1", NOW,
                        content_text="OFAC designated a vessel operator.")
    RulesEngine(settings).classify(kept_item)
    feed.publish([kept_item], now=NOW)
    fcc_id = "fr-20261229-f9cb5f54e1"
    fcc_row = {
        "id": fcc_id, "source": "federal_register", "agency_group": "FCC",
        "agency_label": "联邦通信委员会", "title": "FCC Covered List Rule",
        "url": SITE + "/fcc-1", "published_at": "2026-12-29T00:00:00Z",
        "fetched_at": "2026-12-29T12:00:00Z", "raw_category": "Rule",
        "content_truncated": False, "match_tracks": ["GLOBAL_SANCTIONS_CONTROL"],
        "matched_rules": ["sanctions:covered list"], "ai_summary_zh": "", "ai_reason_zh": "",
        "ai_title_zh": "", "is_china_related": False, "china_focus_zh": "",
        "legislative_stage": "", "legislative_stage_label": "", "is_stage_update": False,
        "story_parent_id": "", "story_update_note_zh": "", "related_coverage_count": 0,
        "article_path": f"articles/{fcc_id}.json", "web_archive_path": f"web/{fcc_id}.html",
        "content_excerpt": "", "content_length": 0,
    }
    index_path = tmp_path / "feed/index.json"
    index_data = json.loads(index_path.read_text("utf-8"))
    index_data["items"].insert(0, fcc_row)
    index_data["total_count"] = len(index_data["items"])
    index_path.write_text(json.dumps(index_data, ensure_ascii=False, indent=2), encoding="utf-8")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "state.json").write_text(json.dumps({
        "schema_version": 1, "updated_at": "2026-12-29T12:00:00Z",
        "seen_ids": {
            fcc_id: {
                "url": SITE + "/fcc-1", "first_seen_at": "2026-12-29T12:00:00Z",
                "notified": True, "pushed_channels": ["dingtalk"], "title_hash": "abc",
            },
        },
        "seen_urls": {SITE + "/fcc-1": fcc_id}, "bill_stages": {},
    }), encoding="utf-8")

    rep = pipeline.repair_feed(settings, state_dir=state_dir, feed_dir=tmp_path / "feed", now=NOW)
    assert rep.removed == 1
    assert [row["id"] for row in feed.read_index()["items"]] == [kept_item.id]
    saved_state = json.loads((state_dir / "state.json").read_text("utf-8"))
    assert saved_state["seen_ids"][fcc_id]["retired"] is True


def test_distinct_fr_document_numbers_with_same_title_are_not_merged():
    from sanctions_watch.models import deduplicate
    first = Article("federal_register", "Notice of OFAC Sanctions Actions",
                    SITE + "/2026-26457", "2026-12-28T00:00:00Z", agency_group="OFAC",
                    native_id="2026-26457", source_metadata={"document_number": "2026-26457"})
    second = Article("federal_register", "Notice of OFAC Sanctions Actions",
                     SITE + "/2026-26296", "2026-12-28T00:00:00Z", agency_group="OFAC",
                     native_id="2026-26296", source_metadata={"document_number": "2026-26296"})
    assert [a.fr_document_number for a in deduplicate([first, second])] == ["2026-26457", "2026-26296"]
