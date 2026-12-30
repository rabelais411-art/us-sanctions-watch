"""Offline coverage of public transports, agency gates and archive maintenance."""

import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from sanctions_watch import pipeline
from sanctions_watch.classifier import RulesEngine
from sanctions_watch.collectors import BISCommerceCollector, StateDepartmentCollector, collect_all
from sanctions_watch.config import load_config, validate_rules
from sanctions_watch.models import AGENCY_LABELS, OFFICIAL_AGENCIES, Article
from sanctions_watch.notifiers import DingTalkNotifier, FeishuNotifier
from sanctions_watch.notifiers.dingtalk_cards import build_article_payload
from sanctions_watch.notifiers.email_smtp import _bodies
from sanctions_watch.publisher import FeedBuilder, StateStore


NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
URL = "https://example.org/release"


@pytest.fixture(scope="module")
def engine():
    return RulesEngine(load_config(environ={}))


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError])
def test_public_fallback_only_for_default_transport(monkeypatch, error):
    failure = error("network")
    fallback = Mock(return_value=httpx.Response(200, content=b"ok", request=httpx.Request("GET", URL + "/final")))
    monkeypatch.setitem(sys.modules, "curl_cffi", SimpleNamespace(requests=SimpleNamespace(get=fallback)))

    def broken(url):
        raise failure

    with httpx.Client(transport=httpx.MockTransport(broken)) as client:
        for collector in (BISCommerceCollector(fetch=broken), BISCommerceCollector(client=client)):
            with pytest.raises(error) as caught:
                collector.get_public(URL)
            assert caught.value is failure
    fallback.assert_not_called()
    collector = BISCommerceCollector()
    first = Mock(side_effect=failure)
    monkeypatch.setattr(collector, "get", first)
    assert collector.get_public(URL) == (URL + "/final", b"ok")
    first.assert_called_once_with(URL, timeout=12.0)
    fallback.assert_called_once_with(URL, impersonate="chrome", allow_redirects=True, timeout=20.0, verify=True)
    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    with pytest.raises(error) as caught:
        collector.get_public(URL)
    assert caught.value is failure


def test_source_order_and_state_validation():
    assert list(AGENCY_LABELS) == ["CONGRESS", "WHITEHOUSE", "OFAC", "FINCEN", "STATE", "DOD",
                                  "COMMERCE", "DOJ", "DHS", "OCC", "FED", "WIKIRAN", "KHARON",
                                  "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER", "TRMLABS", "CHAINALYSIS", "SAYARI", "FT", "NYT", "BLOOMBERG", "SCMP"]
    assert OFFICIAL_AGENCIES == set(list(AGENCY_LABELS)[:11])
    rules = load_config(environ={}).rules
    assert "state_rss" in rules["llm_review"]["allow_llm_drop_for_sources"]
    rules["sources"]["state_rss"]["rss_url"] = "file:///bad"
    with pytest.raises(ValueError):
        validate_rules(rules)


def test_state_rss_full_html_short_detail_and_empty_body():
    calls = []
    xml = f"""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"
                   xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
        <item><title>ITAR</title><link>{URL}/full</link><guid>1234</guid>
        <dc:creator>Press Office</dc:creator><pubDate>Tue, 29 Dec 2026 10:00:00 GMT</pubDate>
        <description>Short</description><content:encoded><![CDATA[<p>{"ITAR action. " * 30}</p>
        <script>noise</script><a href="/rules.pdf">Rules</a>]]></content:encoded></item>
        <item><title>CAATSA</title><link>{URL}/short?utm_source=rss</link>
        <pubDate>2026-12-28</pubDate><description><![CDATA[<p>Brief</p>]]></description></item>
        <item><title>DDTC</title><link>{URL}/empty</link><pubDate>2026-12-29</pubDate></item>
        </channel></rss>"""

    def fetch(url):
        calls.append(url)
        if url == "https://www.state.gov/rss-feed/press-releases/feed/":
            return xml
        if url == URL + "/short?utm_source=rss":
            return '<main>Full CAATSA release <a href="/full.pdf">Order</a></main>'
        pytest.fail("Unexpected fetch")

    full, short, empty = collect_all(sources=["state_rss"], fetch=fetch, now=NOW)
    assert len(calls) == 2 and empty.content_text == ""
    assert full.source_metadata == {"guid": "1234", "creator": "Press Office"}
    assert full.native_id == "state:1234" and full.id.startswith("state-")
    assert full.agency_group == "STATE" and full.content_text.count("ITAR action.") == 30
    assert "noise" not in full.content_text and full.attachments[0]["url"] == "https://example.org/rules.pdf"
    assert short.native_id == short.url == URL + "/short"
    assert "Full CAATSA" in short.content_text and short.attachments[0]["url"].endswith("/full.pdf")
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text="<main>New</main>"))) as client:
        assert pipeline._refetch(load_config(), empty, client) == ("New", [])


@pytest.mark.parametrize("source", ["state_rss", "federal_register"])
@pytest.mark.parametrize("action", [
    "ITAR", "International Traffic in Arms", "Defense Trade Controls", "DDTC", "Arms Export Control Act",
    "AECA", "CAATSA", "Nonproliferation Measures", "Statutory Debarment", "E.O. 14024",
    "Executive Order 14024", "E.O.13846", "Department of State Sanctions Action",
])
def test_state_actions(engine, source, action):
    item = Article(source, action, URL, NOW, "Chinese companies", agency_group="STATE")
    assert engine.classify(item).high_confidence and item.is_china_related
    assert DingTalkNotifier(dingtalk_config={}, environ={}).should_mention(item)


@pytest.mark.parametrize("title", ["Meeting with China's ambassador", "Visa processing hours"])
def test_routine_diplomacy(engine, title):
    assert not engine.classify(Article("state_rss", title, URL, NOW)).matched


@pytest.mark.parametrize("text,china", [
    ("UFLPA", True), ("Uyghur Forced Labor Prevention Act", True), ("Forced Labor Enforcement Task Force", False),
    ("FLETF", False), ("Withhold Release Orders", False), ("Customs Withhold Release", False),
    ("Entity List for forced labor", False), ("Forced labor in Xinjiang", True), ("PRC forced labor", True),
])
def test_dhs_only_forced_labor_actions(engine, text, china):
    item = Article("federal_register", "Guidance", URL, NOW, text, agency_group="DHS")
    result = engine.classify(item)
    assert result.high_confidence and not result.gray_zone and item.is_china_related is china
    assert "GLOBAL_SANCTIONS_GUIDANCE" in result.match_tracks
    assert DingTalkNotifier(dingtalk_config={}, environ={}).should_mention(item) is china


@pytest.mark.parametrize("title", [
    "FEMA emergency assistance", "Coast Guard security zone", "China visa restrictions",
    "Immigration enforcement sanctions", "Forced labor statistics", "PRC export controls",
])
def test_dhs_no_general_route(engine, title):
    assert not engine.classify(Article("federal_register", title, URL, NOW, agency_group="DHS")).matched


def test_ndaa_deep_scan_is_narrow(engine):
    bill = Article("govinfo_bills", "NDAA", URL, NOW, legislative_stage="PASSED_HOUSE")
    prefix = "Contents. " * 5000
    bill.content_text = prefix + "General export controls and sanctions"
    assert not engine.classify(bill).matched
    bill.content_text = prefix + "Section 1260H"
    result = engine.classify(bill)
    assert result.high_confidence and bill.is_china_related
    assert "sanctions:Section 1260H" in result.matched_rules


@pytest.mark.parametrize("name", [
    "ZTE", "SenseTime", "BGI", "Hesai", "Megvii", "Dahua", "Inspur", "Loongson", "Cambricon", "Quectel",
    "WuXi AppTec", "CRRC", "AVIC", "NORINCO", "CSSC", "CETC", "CNOOC", "Sinopec", "CNPC", "Wingtech",
    "BOE", "Gotion", "Autel", "Spacety",
])
def test_named_entities_in_official_notices_and_media(engine, name):
    assert engine.classify(Article("ofac_recent", name, URL, NOW)).match_tracks[0] == "CHINA_SANCTIONS"
    assert engine.classify(Article("ft_rss", name + " faces sanctions", URL, NOW)).gray_zone


@pytest.mark.parametrize("headline", [
    "Hong Kong firm ships banned chips to Russian military contractors",
    "ZTE supplied Iranian buyers with restricted electronics",
    "Chinese suppliers smuggling controlled components into North Korea",
    "Hesai accused of breach of US export curbs", "Chinese firms evading export bans",
    "Chinese traders circumventing US export restrictions",
])
def test_media_control_evasion_needs_review(engine, headline):
    result = engine.classify(Article("nyt_rss", headline, URL, NOW))
    assert result.matched and result.gray_zone
    assert not engine.classify(Article("ft_rss", "US and China debate chip export controls on ZTE", URL, NOW)).matched


def test_repair_distinguishes_valid_veto_from_failed_review_in_same_batch(tmp_path, monkeypatch):
    settings = load_config(environ={"LLM_API_KEY": "fixture", "LLM_API_BASE": URL, "LLM_MODEL": "fixture"})
    settings.rules["llm_review"]["max_retries"] = 0
    feed, store = FeedBuilder(tmp_path / "feed"), StateStore(tmp_path / "data")
    entries = [Article(source, f"ZTE faces sanctions {i}", URL + str(i), NOW, "Public lead",
                       ai_translation_zh="已有译文", ai_reason_zh="原研判", china_focus_zh="中兴通讯",
                       is_china_related=True, match_tracks=["CHINA_SANCTIONS"])
               for i, source in enumerate(("ft_rss", "nyt_rss"))]
    for item in entries:
        store.mark_pushed(store.record(item, now=NOW), "dingtalk")
    store.save(now=NOW)
    feed.publish(entries, now=NOW)
    calls = []

    def post(self, url, **kwargs):
        prompt = json.dumps(kwargs["json"])
        calls.append(prompt)
        if "nyt_rss" in kwargs["json"]["messages"][-1]["content"]:
            raise httpx.ReadTimeout("offline")
        decision = dict(decision="drop", match_tracks=[], reason_zh="仅顺带提及")
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": {"content": json.dumps(decision)}}]})

    monkeypatch.setattr(httpx.Client, "post", post)
    result = pipeline.repair_feed(settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed", now=NOW)
    dropped, kept = entries
    assert len(calls) == 2 and result.removed == 1
    assert [row["id"] for row in feed.read_index()["items"]] == [kept.id]
    assert feed.load_article(dropped.id).ai_translation_zh == "已有译文"
    assert feed.load_article(kept.id).ai_reason_zh == "原研判"
    records = StateStore(tmp_path / "data").seen_ids
    assert records[dropped.id]["retired"] and not records[kept.id].get("retired")


def test_dingtalk_fallback_shows_china_evidence():
    item = Article("ofac_recent", "List", URL, NOW, "Other countries. " * 400 + "\n\nChina\nShenzhen Example Ltd.",
                   is_china_related=True, match_tracks=["CHINA_SANCTIONS"])
    card = build_article_payload(item)["actionCard"]["text"]
    assert "英文原文摘录" in card and "Shenzhen Example Ltd." in card
    item.ai_summary_zh = "已有导读"
    assert "英文原文摘录" not in build_article_payload(item)["actionCard"]["text"]


@pytest.mark.parametrize("source,label", [
    ("wikiran", "打开 WikIran 调查原文"), ("ft_rss", "打开外媒原文"), ("nyt_rss", "打开外媒原文"),
    ("state_rss", "打开官方原文"), ("federal_register", "打开官方原文"),
])
def test_feishu_and_both_email_formats(source, label):
    item = Article(source, "Notice", URL, NOW, agency_group="DHS" if source == "federal_register" else None)
    if source == "federal_register":
        item.source_metadata.update(public_inspection=True, scheduled_publication_date="2026-12-30")
    card = json.dumps(FeishuNotifier(environ={})._card(item), ensure_ascii=False)
    for body in (card, *_bodies(item, "", False)):
        assert label in body
        assert ("联邦公报提前公示，预计正式刊登日期 2026-12-30" in body) == (source == "federal_register")
