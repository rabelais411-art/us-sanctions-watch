"""Offline v2.3 contract tests for public investigations and media summaries."""

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from bs4 import BeautifulSoup

from sanctions_watch import pipeline
from sanctions_watch.classifier import LLMReviewer, RulesEngine
from sanctions_watch.collectors import MediaCollector, WikIranCollector, collect_all
from sanctions_watch.collectors.media_rss import NYT_SEARCH_URL, rich_rss_items
from sanctions_watch.config import load_config
from sanctions_watch.models import (AGENCY_LABELS, EXTERNAL_AGENCIES, OFFICIAL_AGENCIES, Article,
                                    canonical_url, deduplicate)
from sanctions_watch.notifiers import DingTalkNotifier
from sanctions_watch.notifiers.dingtalk_cards import build_weekly_digest_payload
from sanctions_watch.publisher import FeedBuilder, SourceHealthStore, StateStore

NOW = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)
BASE = "https://pages.test/watch/"
WIKI = "https://wikiran.org"
NYT = "https://www.nytimes.com/2026/12/28/world/asia/story.html"
EXTERNAL = ("wikiran", "ft_rss", "nyt_rss", "nyt_api")
CHINA = "CHINA_SANCTIONS"


@pytest.fixture
def settings():
    return load_config(environ={})


def story(source, title="Chinese firm under sanctions", **metadata):
    return Article(source, title, f"https://example.test/{source}", NOW, "Public lead.",
                   source_metadata=metadata, fetched_at=NOW)


def wiki_fixture(url):
    if url == WIKI + "/search?tabType=articles":
        return """
        <article><a href="/document/articles/abc/?utm_source=feed">WikIran - Card title</a>
        <p>Card summary</p><span>Dec 2026</span></article>
        <article><a href="/document/articles/old">Older report</a>Nov 2026</article>
        <article><a href="/document/articles/future">Future report</a>Jan 2027</article>
        <a href="https://elsewhere.test/leak/other">Other site Dec 2026</a>"""
    if url == WIKI + "/leaks":
        return """
        <a href="/leak/oil"><h3>Oil network</h3><p>Oil summary</p>
        <time datetime="2026-12-01T00:00:00.000Z"></time></a>
        <a href="/document/articles/abc">Duplicate Dec 2026</a>"""
    if url == WIKI + "/document/articles/abc":
        return """
        <title>WikIran - Front companies</title>
        <meta name="description" content="Hong Kong intermediaries.">
        <main>LeaksArchivesArticlesSearch<p>Chinese teapot refineries evade sanctions.</p>
        <a href="/files/report.pdf">Report</a><footer>Noise</footer></main>"""
    if url == WIKI + "/leak/oil":
        return "<article><h1>WikIran - Oil network</h1><p>Russian and Iranian shadow fleet.</p></article>"
    pytest.fail(f"Unexpected detail request {url}")


def test_wikiran_month_end_details_rule_gate_and_stable_url(settings, tmp_path):
    calls = []
    def fetch(url):
        calls.append(url)
        return wiki_fixture(url)

    rows = collect_all(settings, fetch=fetch, sources=["wikiran"], now=NOW, since_days=3)
    assert len(rows) == 2 and len(calls) == 4
    first, leak = rows
    for row in rows:
        assert row.agency_group == "WIKIRAN" and row.id.startswith("wikiran-")
        assert row.published_at == "2026-12-28T00:00:00Z"
        assert row.source_metadata["published_month"] == "2026-12"
    assert first.url == WIKI + "/document/articles/abc"
    assert first.native_id == "wikiran:/document/articles/abc"
    assert first.title == "Front companies" and leak.title == "Oil network"
    assert first.source_metadata["description"] == "Card summary"
    assert first.content_text.startswith("Hong Kong intermediaries.\n\nChinese teapot refineries")
    assert "LeaksArchives" not in first.content_text and "Noise" not in first.content_text
    assert first.attachments == [{"label": "Report", "url": WIKI + "/files/report.pdf"}]
    engine = RulesEngine(settings)
    assert engine.classify(first).match_tracks == [CHINA]
    assert not engine.classify(leak).matched
    store = StateStore(tmp_path)
    store.mark_pushed(store.record(first, now=NOW), "dingtalk")
    store.save(now=NOW)
    tomorrow = NOW + timedelta(days=1)
    repeated = WikIranCollector(settings, now=tomorrow, fetch=fetch).collect(3)[0]
    assert repeated.id != first.id and repeated.native_id == first.native_id
    assert StateStore(tmp_path).find_id(repeated) == first.id
    assert not list(StateStore(tmp_path).pending(["dingtalk"], now=tomorrow))


def test_wikiran_new_year_and_failed_detail_fallback(settings, tmp_path):
    def fetch(url):
        if url.endswith("/leaks"):
            return """<a href="/leak/previous"><h2>WikIran - Previous</h2>
            <p>China front companies</p>Dec 2026</a>
            <a href="/leak/current" data-date="2027-01-01T00:00:00.000Z">Current</a>"""
        if "/search?" in url:
            return "<main></main>"
        raise httpx.ReadTimeout("offline")

    collector = WikIranCollector(settings, now=NOW, fetch=fetch)
    previous, = collector.collect(3)
    store = StateStore(tmp_path)
    store.record(previous, now=NOW)
    store.save(now=NOW)
    rows = WikIranCollector(settings, now=datetime(2027, 1, 2, tzinfo=timezone.utc), fetch=fetch).collect(3)
    current, old = rows
    assert current.published_at[:10] == "2027-01-02" and old.published_at[:10] == "2026-12-31"
    assert old.title == "Previous" and old.content_text == "China front companies"
    assert StateStore(tmp_path).find_id(old) == previous.id


def test_wikiran_detail_cap(settings):
    settings.rules["sources"]["wikiran"]["max_items_per_run"] = 2
    details = []
    def fetch(url):
        if "/leak/" in url:
            details.append(url)
            return "<article><h1>Same title</h1></article>"
        return "".join(f'<a href="/leak/{i}">Title {i} Dec 2026</a>' for i in range(20))
    assert len(WikIranCollector(settings, now=NOW, fetch=fetch).collect()) == 1
    assert len(details) == 4


def rss(*items):
    return ("""<rss xmlns:atom="http://www.w3.org/2005/Atom"
        xmlns:media="http://search.yahoo.com/mrss/" xmlns:dc="http://purl.org/dc/elements/1.1/">
        <channel>""" + "".join(items) + "</channel></rss>").encode()


def rss_item(url, title="China chip curbs", guid="", extra="", lead="Summary"):
    return f"""<item><title>{title}</title><link>{url}</link><guid>{guid}</guid>
        <description><![CDATA[<p>{lead}</p>]]></description>
        <pubDate>Mon, 28 Dec 2026 01:00:00 GMT</pubDate>{extra}</item>"""


def test_ft_guid_canonicalization_and_partial_channel_failure(settings):
    urls = settings.rules["sources"]["ft_rss"]["feed_urls"]
    assert len(urls) == 6
    calls = []
    def fetch(url):
        calls.append(url)
        i = urls.index(url)
        if not i:
            raise httpx.ConnectError("one channel failed")
        return rss(
            rss_item(f"https://www.ft.com/content/{i}?syn-id={i}", f"China controls {i}", "stable"),
            rss_item(f"https://ft.com/other?Syn-token={i}", "China sanctions"),
        )
    errors = {}
    first, second = MediaCollector(settings, fetch=fetch, now=NOW).collect(sources=["ft_rss"], errors_out=errors)
    assert calls == urls and not errors
    assert first.native_id == "ft:stable" and first.url == "https://www.ft.com/content/1"
    assert first.source_metadata == {"paywalled": True, "content_scope": "rss_summary", "guid": "stable"}
    assert second.url == "https://ft.com/other" and second.native_id == second.url
    other_day = Article("ft_rss", "Retitled", "https://www.ft.com/another", NOW - timedelta(days=1),
                        native_id="ft:stable", source_metadata={"guid": "stable"})
    assert deduplicate([first, other_day]) == [first]
    assert canonical_url("https://a.ft.com/x?SYN-id=1&id=2") == "https://a.ft.com/x?id=2"
    assert canonical_url("https://notft.com/x?syn-id=1").endswith("?syn-id=1")


@pytest.mark.parametrize("source", ["ft_rss", "nyt_rss"])
def test_all_rss_channels_fail(settings, source, caplog):
    errors = {}
    def fetch(url):
        raise httpx.ReadTimeout("private details")
    assert not collect_all(settings, fetch=fetch, now=NOW, sources=[source], errors_out=errors)
    assert errors == {source: "ReadTimeout"} and "private details" not in caplog.text


def test_nyt_namespaces_and_all_categories(settings):
    extra = """<atom:link rel="standout" href="https://wrong.test/"/>
        <media:description>Photo caption</media:description><media:title>Image</media:title>
        <dc:creator>Author Name</dc:creator><category>Business</category>
        <category>Economy</category><category>Technology</category><category>Asia</category>
        <category>Politics</category><category>China</category><category>Embargoes and Sanctions</category>"""
    xml = rss(rss_item(NYT, "Policy&nbsp;news", extra=extra, lead="Public <b>lead</b> on Iranian banks."),
              "<media:item><title>Ignore this</title></media:item>")
    fields, = rich_rss_items(xml)
    assert fields["title"] == "Policy news" and fields["link"] == NYT
    assert fields["creator"] == "Author Name" and fields["description"] == "Public lead on Iranian banks."
    assert len(fields["categories"]) == 7
    calls = []
    def fetch(url):
        calls.append(url)
        return xml
    row, = MediaCollector(settings, fetch=fetch, now=NOW).collect(sources=["nyt_rss", "nyt_api"])
    assert calls == settings.rules["sources"]["nyt_rss"]["feed_urls"] and len(calls) == 5
    assert row.source == "nyt_rss" and row.url == NYT and row.content_text == fields["description"]
    assert row.source_metadata["categories"] == fields["categories"] and "Business" in row.raw_category
    result = RulesEngine(settings).classify(row)
    assert result.match_tracks == [CHINA] and result.gray_zone and not result.high_confidence


def test_nyt_api_query_and_longer_copy_with_merged_categories(settings):
    settings.nyt_api_key = "fixture"
    calls = []
    lead = "Long API lead. " * 20
    def fetch(url):
        if url.startswith(NYT_SEARCH_URL):
            calls.append(parse_qs(urlsplit(url).query))
            return {"response": {"docs": [{
                "web_url": NYT + "?utm_source=api", "pub_date": "2026-12-28T04:12:00Z",
                "headline": {"main": "Export policy"}, "abstract": "Public abstract",
                "snippet": "Public abstract", "lead_paragraph": lead,
                "keywords": [{"value": "Export Controls"}, {"value": "Asia"}],
            }]}}
        return rss(rss_item(NYT, "Business", lead="Public RSS lead. " * 8,
                            extra="<category>China</category><category>Asia</category>"))
    merged, = collect_all(settings, fetch=fetch, now=NOW, since_days=3, sources=["nyt_rss", "nyt_api"])
    params, = calls
    assert params["api-key"] == ["fixture"] and params["begin_date"] == ["20261225"]
    assert params["sort"] == ["newest"] and all(s in params["fq"][0] for s in ("China", "sanctions", "AND"))
    query = params["fq"][0]
    assert "export controls" not in query.lower() and "chip ban" not in query.lower()
    assert query.count(" AND ") == 2
    assert all(word in query for word in ("Iran", "banks", "company", "OFAC", "SDN", "1260H", "UFLPA"))
    assert merged.source == "nyt_api" and merged.id.startswith("nyt-api-")
    assert merged.content_text == "Public abstract\n\n" + lead.strip()
    assert merged.source_metadata == {"paywalled": True, "content_scope": "api_summary",
                                      "categories": ["China", "Asia", "Export Controls"]}
    assert not RulesEngine(settings).classify(merged).matched
    longer = Article("nyt_rss", "Other title", NYT, NOW, "X" * 500,
                     source_metadata={"categories": ["Business"]})
    copy, = deduplicate([merged, longer])
    assert copy is longer and "Export Controls" in copy.source_metadata["categories"]


def test_nyt_rss_surviving_channels_merge_before_cap(settings):
    config = settings.rules["sources"]["nyt_rss"]
    config["max_items_per_run"] = 1
    def fetch(url):
        channel = config["feed_urls"].index(url)
        if channel > 1:
            raise httpx.ReadTimeout("offline")
        tag = ["China", "Export Controls"][channel]
        return rss(rss_item(NYT + f"?utm_source={channel}", "Policy", extra=f"<category>{tag}</category>"))
    errors = {}
    row, = collect_all(settings, fetch=fetch, now=NOW, sources=["nyt_rss"], errors_out=errors)
    assert not errors and row.url == NYT and row.source_metadata["categories"] == ["China", "Export Controls"]
    assert not RulesEngine(settings).classify(row).matched


@pytest.mark.parametrize("source", EXTERNAL)
@pytest.mark.parametrize("title", [
    "Tariffs on Chinese goods rise in trade war", "China trade deficit grows",
    "China restricts competition in semiconductors", "Russia faces secondary sanctions",
    "Cuba sanctions extended", "Sanctions on imports of fine china",
    "China chip ban", "Beijing and the EAR", "Macao export restrictions",
    "Chinese firms face export controls", "Chip curbs hit Huawei",
])
def test_intersection_rejects_one_sided_reports_before_llm(settings, source, title):
    item = story(source, title)
    settings.llm_api_base, settings.llm_api_key, settings.llm_model = "https://review.test", "fixture", "mock"
    rule = RulesEngine(settings).classify(item)
    assert not rule.matched and not item.is_china_related
    with LLMReviewer(settings) as reviewer:
        assert reviewer.review(item, rule)["decision"] == "drop"
        assert reviewer.total_calls == 0


@pytest.mark.parametrize("title", [
    "Chinese teapot refineries", "Hong Kong front company", "Macau shadow fleet vessels",
    "China shell companies", "Shenzhen firm on entity list", "Macao broker sanctions evasion",
])
def test_strong_intersection_only_uses_china_track(settings, title):
    item = story("wikiran", title)
    rule = RulesEngine(settings).classify(item)
    assert not rule.high_confidence and rule.gray_zone and rule.match_tracks == [CHINA]
    assert item.is_china_related and any(tag.startswith("sanctions:") for tag in item.matched_rules)


@pytest.mark.parametrize("source", EXTERNAL)
@pytest.mark.parametrize("title", ["Chinese tariffs on sanctioned Iranian firms", "Sanctions on Cuban and Russian firms"])
def test_llm_can_veto_incidental_mentions_even_on_strong_matches(settings, source, title):
    settings.llm_api_base, settings.llm_api_key, settings.llm_model = "https://review.test", "fixture", "mock"
    metadata = {"categories": ["China", "Embargoes and Sanctions"]}
    if source != "wikiran":
        metadata.update(paywalled=True, content_scope="api_summary" if source == "nyt_api" else "rss_summary")
    item = story(source, title, **metadata)
    rule = RulesEngine(settings).classify(item)
    assert rule.match_tracks == [CHINA]
    assert not rule.high_confidence and rule.gray_zone
    observed = []
    def respond(request):
        observed.extend(json.loads(request.content)["messages"])
        decision = {"decision": "drop", "match_tracks": [], "reason_zh": "仅为背景提及。"}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(decision)}}]})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        reviewer = LLMReviewer(settings, client=client)
        assert reviewer.review(item, rule)["decision"] == "drop"
        assert reviewer.succeeded_calls == 1 and not item.is_china_related
    prompt, material = observed
    assert all(word in prompt["content"] for word in (
        *EXTERNAL, "CHINA_SANCTIONS", "两类情形之一", "具体中国主体", "中国大陆", "香港", "澳门",
        "具名企业", "炼厂", "港口", "航运实体", "船舶", "贸易商", "个人", "次级制裁", "制裁规避",
        "受制裁清单", "具名中资银行", "国有银行", "商业银行", "中小银行", "香港中资银行", "涉制裁交易对手",
        "资金结算", "清算", "融资", "账户往来", "贸易便利", "制裁风险", "审查", "警告", "业务收缩",
        "出口管制政策", "芯片禁令", "立法报道", "外交表态", "供应链警告", "电子市场", "地区商业特写",
        "俄伊石油", "中俄贸易增长", "Tariffs", "一般商业竞争", "不得编造付费墙", "顺带提及中国",
    ))
    data = json.loads(material["content"])
    assert data["match_tracks"] == [CHINA] and data["source"] == source
    assert all(data[key] == value for key, value in metadata.items())


def test_media_false_positives_require_entity_for_review(settings):
    settings.llm_api_base, settings.llm_api_key, settings.llm_model = "https://review.test", "fixture", "mock"
    engine = RulesEngine(settings)
    def respond(request):
        decision = {"decision": "drop", "match_tracks": [], "reason_zh": "电子市场特写，未指明涉制裁主体。"}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(decision)}}]})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        reviewer = LLMReviewer(settings, client=client)
        for title in ("Trump will not sign China export controls bill",
                      "US chip controls would cause massive shocks warns China"):
            item = story("ft_rss", title)
            result = engine.classify(item)
            assert not result.matched and reviewer.review(item, result)["decision"] == "drop"
        assert reviewer.total_calls == 0
        item = story("nyt_rss", "In Shenzhen Electronics Bazaar, Parts for Russia’s War Machine",
                     categories=["Embargoes and Sanctions", "Export Controls"])
        result = engine.classify(item)
        assert not result.matched
        assert reviewer.review(item, result)["decision"] == "drop" and reviewer.total_calls == 0
        item = story("nyt_rss", "Shenzhen Electronics Bazaar suppliers for Russia",
                     categories=["Embargoes and Sanctions"])
        result = engine.classify(item)
        assert result.gray_zone and not result.high_confidence
        assert reviewer.review(item, result)["decision"] == "drop" and reviewer.succeeded_calls == 1


@pytest.mark.parametrize("source", ["ft_rss", "nyt_rss", "nyt_api"])
@pytest.mark.parametrize("title", [
    "US sanctions Shenzhen Alpha Ltd for supplying Russia",
    "Hong Kong firm Delta Shipping blacklisted over Iranian oil",
    "Macau company Gamma faces sanctions for helping North Korea",
    "Small Chinese banks stop clearing payments for sanctioned Russian entities",
    "Bank of China reviews financing for sanctioned Iranian counterparties",
    "ICBC limits accounts of sanctioned Russian banks",
    "Chinese lenders face secondary sanctions over Iran",
    "Huawei added to the Entity List",
])
def test_specific_media_hits_require_review(settings, source, title):
    item = story(source, title)
    engine = RulesEngine(settings)
    rule = engine.classify(item)
    assert rule.match_tracks == [CHINA] and not rule.high_confidence and rule.gray_zone
    with LLMReviewer(settings) as reviewer:
        assert reviewer.review(item, rule)["decision"] == "drop" and reviewer.total_calls == 0
    settings.llm_api_base, settings.llm_api_key, settings.llm_model = "https://review.test", "fixture", "mock"
    settings.rules["llm_review"]["max_retries"] = 0
    def respond(request):
        decision = {"decision": "keep", "match_tracks": [CHINA], "reason_zh": "主体与制裁行动明确。"}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(decision)}}]})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        reviewer = LLMReviewer(settings, client=client)
        assert reviewer.review(item, rule)["decision"] == "keep" and reviewer.succeeded_calls == 1
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503))) as client:
        reviewer = LLMReviewer(settings, client=client)
        assert reviewer.review(item, rule)["decision"] == "drop" and reviewer.failed_calls == 1
        assert not item.match_tracks and not item.is_china_related


def test_external_sources_require_subject_and_strict_signal(settings):
    engine = RulesEngine(settings)
    for source in EXTERNAL:
        assert not engine.classify(story(source, "Beijing comments on sanctions")).matched
        assert not engine.classify(story(source, "China and the Entity List")).matched
        assert not engine.classify(story(source, "Chinese banks in Russia", categories=["Export Controls"])).matched


def test_default_silent_cards_and_explicit_opt_in(settings):
    requests = []
    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"errcode": 0})
    hook = "https://robot.test/send"
    env = {"DINGTALK" + "_WEBHOOK_URL": hook}
    config = dict(settings.rules["dingtalk"], min_interval_seconds=0, quiet_hours_bj="")
    engine = RulesEngine(settings)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        channel = DingTalkNotifier(environ=env, dingtalk_config=config, client=client, base_web_url=BASE)
        for source in EXTERNAL:
            item = story(source, paywalled=source != "wikiran")
            engine.classify(item)
            assert not channel.should_mention(item) and channel.send(item).sent
            card = requests[-1]
            assert card["msgtype"] == "actionCard" and "at" not in card
            content = card["actionCard"]
            assert content["btns"][1]["actionURL"] == item.url
            if source == "wikiran":
                assert content["title"].startswith("🕵️【开源调查·涉华】")
                assert content["btns"][1]["title"] == "🕵️ 打开 WikIran 调查原文（example.test）"
                assert "官方RSS" not in content["text"]
            else:
                assert content["title"].startswith("📰【外媒·涉华】")
                assert content["btns"][1]["title"] == "📰 打开外媒原文（example.test）"
                assert "> 注：外媒报道仅收录官方RSS公开导语，完整正文请打开原文链接。" in content["text"]
        official = story("ofac_recent")
        engine.classify(official)
        assert channel.send(official).sent and "at" not in requests[-1]
        assert requests[-1]["actionCard"]["title"].startswith("🔴【涉华】")
        assert requests[-1]["actionCard"]["btns"][1]["title"] == "🏛️ 打开官方原文（example.test）"
        override = DingTalkNotifier(environ=env, client=client,
                                    dingtalk_config=dict(config, mention_external_sources=True,
                                                         mention_policy="all", at_all_on_mention=True))
        assert override.send(item).sent and requests[-1]["at"]["isAtAll"]


def test_weekly_sections_and_agency_web_filters(settings, tmp_path):
    assert OFFICIAL_AGENCIES.isdisjoint(EXTERNAL_AGENCIES)
    assert set(AGENCY_LABELS) == OFFICIAL_AGENCIES | EXTERNAL_AGENCIES
    items = [story("ofac_recent", "China sanctions bulletin"), story("wikiran", "China shadow fleet vessels"),
             story("ft_rss", "China sanctions Iranian firms", paywalled=True),
             story("nyt_rss", "Chinese banks face secondary sanctions", paywalled=True)]
    engine = RulesEngine(settings)
    for item in items:
        assert engine.classify(item).matched
    weekly = build_weekly_digest_payload(items, start_dt=NOW - timedelta(days=7), end_dt=NOW,
                                         base_web_url=BASE, health_failures={}, heartbeat_when_empty=True)
    text = weekly["actionCard"]["text"]
    official, reports = text.split("🕵️/📰开源调查与外媒涉华报道")
    assert "🔴本周官方涉华重点动态" in official and items[0].title in official
    assert items[0].title not in reports
    assert all(item.title in reports and item.title not in official for item in items[1:])
    FeedBuilder(tmp_path, BASE).publish(items, now=NOW)
    page = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    assert len(page.select('input[type=radio][name=agency]')) == len(AGENCY_LABELS) + 1
    for item in items:
        page = BeautifulSoup((tmp_path / item.web_archive_path).read_text("utf-8"), "html.parser")
        link = page.select_one("a.button")
        assert link["href"] == item.url
        if item.source_metadata.get("paywalled"):
            assert "打开外媒原文" in link.text
            assert "此处收录外媒官方RSS公开导语摘要，完整报道请打开原文链接。" in page.select_one(".english").text
        elif item.source == "wikiran":
            assert "打开WikIran 调查原文" in link.text
        else:
            assert "打开官方原文" in link.text


def test_health_skips_disabled_api_and_repair_preserves_summaries(settings, tmp_path, monkeypatch):
    store = SourceHealthStore(tmp_path)
    store.update(["nyt_api"], {"nyt_api": "ReadTimeout"})
    observed = []
    def collect(*args, sources, **kwargs):
        observed.append(sources)
        return []
    monkeypatch.setattr(pipeline, "collect_all", collect)
    opts = dict(state_dir=tmp_path, feed_dir=tmp_path / "feed", now=NOW, no_notify=True, notifiers=[])
    pipeline.run_pipeline(settings, **opts)
    assert set(EXTERNAL) <= observed[0] and "nyt_api" in SourceHealthStore(tmp_path).failures
    settings.nyt_api_key = "fixture"
    pipeline.run_pipeline(settings, **opts)
    assert "nyt_api" not in SourceHealthStore(tmp_path).failures
    for source in MediaCollector.sources:
        item = story(source)
        assert pipeline._refetch(settings, item, None) == (item.content_text, item.attachments)
    def handle(request):
        return httpx.Response(200, text=wiki_fixture(str(request.url)))
    article = Article("wikiran", "Investigation", WIKI + "/document/articles/abc", NOW)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        text, links = pipeline._refetch(settings, article, client)
    assert "Hong Kong" in text and links[0]["url"].endswith("/report.pdf")
