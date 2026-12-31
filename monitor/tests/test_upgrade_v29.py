"""Offline fixtures for v2.9 bank enforcement, USCC and investigation sources."""

import json
from datetime import datetime, timezone

import httpx
import pytest

from sanctions_watch.classifier import LLMReviewer, RulesEngine, StoryDeduplicator
from sanctions_watch.classifier.llm_reviewer import _PROMPT
from sanctions_watch.classifier.rules_engine import extract_china_excerpts
from sanctions_watch.classifier.story_dedup import _EXTERNAL_PROMPT
from sanctions_watch.collectors import BISCommerceCollector, collect_all
from sanctions_watch.config import load_config, validate_rules
from sanctions_watch.models import (AGENCY_LABELS, AGENCY_SHORT_LABELS, MEDIA_AGENCIES, OFFICIAL_AGENCIES,
                                    OSINT_AGENCIES, Article, source_authority_tier)
from sanctions_watch.notifiers import DingTalkNotifier
from sanctions_watch.notifiers.base import article_labels, is_congress_investigation, original_label
from sanctions_watch.notifiers.dingtalk_cards import _SOURCE_NAMES
from sanctions_watch.publisher import FeedBuilder


NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
SITE = "https://example.test"
BANKS = ("occ_rss", "fed_enforcement_rss")
SOURCES = {
    "occ_rss": ("OCC", "occ", 15, "https://www.occ.gov/rss/occ_news.xml"),
    "fed_enforcement_rss": ("FED", "fed", 20, "https://www.federalreserve.gov/feeds/press_enforcement.xml"),
    "uscc_research": ("CONGRESS", "uscc", 10, "https://www.uscc.gov/research"),
    "trmlabs_rss": ("TRMLABS", "trmlabs", 20, "https://www.trmlabs.com/resources/blog/rss.xml"),
    "chainalysis_rss": ("CHAINALYSIS", "chainalysis", 15, "https://www.chainalysis.com/blog/feed/"),
    "sayari_rss": ("SAYARI", "sayari", 15, "https://sayari.com/feed/"),
}


@pytest.fixture
def settings():
    return load_config(environ={})


@pytest.mark.parametrize("source", SOURCES)
def test_registry_and_config(settings, source):
    assert list(AGENCY_LABELS) == list(AGENCY_SHORT_LABELS)
    assert len(AGENCY_LABELS) == 25
    assert (len(OFFICIAL_AGENCIES), len(OSINT_AGENCIES), len(MEDIA_AGENCIES)) == (11, 10, 4)
    group, prefix, limit, url = SOURCES[source]
    row = Article(source, "Title", SITE, NOW)
    assert row.agency_group == group and row.id.startswith(prefix + "-")
    assert source_authority_tier(row) == (1 if source in BANKS else 2)
    assert group in (OSINT_AGENCIES if source.endswith("_rss") and source not in BANKS else OFFICIAL_AGENCIES)
    assert source in _SOURCE_NAMES and source in _PROMPT
    assert set(SOURCES) | {"bis_news"} <= set(settings.rules["llm_review"]["allow_llm_drop_for_sources"])
    config = settings.rules["sources"][source]
    key = "listing_url" if source == "uscc_research" else "rss_url"
    assert config[key] == url and config["enabled"] and config["max_items_per_run"] == limit
    assert config["poll_interval_hours"] == 6 and config["failure_alert_threshold"] == 3
    config[key] = "file:///bad"
    with pytest.raises(ValueError, match=source):
        validate_rules(settings.rules)


@pytest.mark.parametrize("source", BANKS)
def test_bank_filter(settings, source):
    engine = RulesEngine(settings)
    for title in (
        "Consent order against Bank of Communications New York Branch",
        "Termination of written agreement with ICBC (Asia)",
        "Zhejiang Chouzhou Commercial Bank BSA/AML compliance",
        "Chinese bank faces civil money penalty", "PRC branch reports suspicious activity",
        "Bank Secrecy Act: BoComm Leasing", "BOCHK dollar clearing",
        "CCB (Asia) cease-and-desist order", "Bank of Dandong OFAC sanctions",
    ):
        rule = engine.classify(Article(source, title, SITE, NOW))
        assert rule.match_tracks == ["CHINA_SANCTIONS"] and rule.gray_zone and not rule.high_confidence, title
    for title in (
        "HSBC enforcement action", "TD Bank BSA/AML compliance", "Wells Fargo pays civil money penalty",
        "Bank of America consent order", "Deutsche Bank written agreement", "Mizuho Bank OFAC sanctions",
        "HSBC Hong Kong Branch enforcement action", "TD Bank AML compliance in China",
        "US mortgage statistics", "Mortgage compliance statistics for Chinese banks",
        "Proposed rule for Chinese bank compliance", "Bank of Communications opens new branch",
        "China sanctions update", "ABC BOC CMB CGB Industrial Bank consent order",
        "USDT exchange compliance", "Huione underground banking sanctions",
    ):
        assert not engine.classify(Article(source, title, SITE, NOW)).matched, title


@pytest.mark.parametrize("source", SOURCES)
def test_fail_closed_without_caching_errors(settings, source):
    row = Article(source, "BoComm Leasing OFAC sanctions", SITE, NOW)
    with LLMReviewer(settings) as reviewer:
        assert reviewer.review(row)["decision"] == "drop" and not reviewer.llm_vetoed_ids
    settings.llm_api_key, settings.llm_api_base, settings.llm_model = "fixture", SITE, "mock"
    settings.rules["llm_review"]["max_retries"] = 0
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        reviewer = LLMReviewer(settings, client=client)
        assert reviewer.review(row)["decision"] == "drop" and reviewer.failed_calls == 1
        assert not reviewer.llm_vetoed_ids


def _item(path, title="Investigation", lead="Lead", body="", date="2026-12-21"):
    return (f"<item><title>{title}</title><guid>{path}</guid><link>{SITE}/{path}</link>"
            f"<pubDate>{date}</pubDate><description>{lead}</description>"
            f"<content:encoded><![CDATA[{body}]]></content:encoded></item>")


def _collect(settings, source, xml, pages):
    calls = []
    feed = SOURCES[source][-1]

    def fetch(url):
        calls.append(url)
        if url == feed:
            return f'<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>{xml}</channel></rss>'
        return pages[url]

    errors = {}
    rows = collect_all(settings, sources=[source], fetch=fetch, now=NOW, errors_out=errors)
    assert calls == [feed, *pages] and not errors
    return rows


def test_occ_monthly_list_and_summary_filter(settings):
    xml = (_item("mortgage", "Mortgage update", "Regular bulletin")
           + _item("monthly", "OCC Announces Enforcement Actions for December 2026")
           + _item("branch", "Notice", "ICBC") + _item("past", "Consent order", date="2024-01-01"))
    bulletin, monthly, branch = _collect(settings, "occ_rss", xml, {
        SITE + "/monthly": "<main>Bank of Communications New York Branch</main>",
        SITE + "/branch": '<div class="usa-layout-docs__main">Formal agreement with ICBC</div>',
    })
    assert bulletin.content_text == "Regular bulletin"
    assert "New York Branch" in monthly.content_text
    assert all(RulesEngine(settings).classify(row).gray_zone for row in (monthly, branch))


def test_fed_detail_and_order_attachment(settings):
    row, = _collect(settings, "fed_enforcement_rss", _item("order"), {
        SITE + "/order": '<main>Other<div id="article">ICBC consent order<a href="/order.pdf">PDF</a></div></main>',
    })
    assert "Other" not in row.content_text and RulesEngine(settings).classify(row).gray_zone
    assert row.attachments == [{"url": SITE + "/order.pdf", "label": "PDF"}]


def test_bis_republication_does_not_refresh_settlement(settings):
    cfg = settings.rules["sources"]["bis_news"]
    assert cfg == dict(enabled=True, first_timeout_seconds=8.0, fallback_timeout_seconds=10.0,
                       max_items_per_run=15, poll_interval_hours=6, failure_alert_threshold=3)
    old = dict(title="Settlement", path="/release", changed={"time": "2026-12-21"})
    rows = [old, dict(old, created={"time": "2020-04-01"}), dict(old, created={"time": "2026-12-20"})]
    payload = json.dumps({"props": {"pageProps": {"pressReleaseTeasers": rows}}})
    html = f'<script id="__NEXT_DATA__">{payload}</script>'
    row, = BISCommerceCollector(settings, fetch=lambda _: html, now=NOW).collect(since_days=3)
    assert row.published_at.startswith("2026-12-20")


@pytest.mark.parametrize("tag,stamp,path", [
    ('div class="views-row"', '<span class="field-date">Published 12/21/2026</span>', "research"),
    ("article", '<time datetime="2026-12-21"></time>', "trade-bulletins"),
    ("article", "<time>12/21/2026</time>", "annual-report"),
])
def test_uscc_card_report_and_silent_delivery(settings, tag, stamp, path):
    url = f"https://www.uscc.gov/{path}/timeline"
    card = (f'<{tag}>{stamp}<a href="/about">About</a><a href="https://other.test/research/x">External</a>'
            f'<h3><a href="/{path}/timeline?utm_source=home">Timeline</a></h3>'
            f'<p>Card abstract</p></{tag.split()[0]}>')
    pages = {
        SOURCES["uscc_research"][-1]: card + card.replace("2026", "2020").replace("timeline", "old"),
        url + "?utm_source=home": '<div class="field--name-body">Header</div><main>Navigation'
                                    '<article>Hong Kong firm Delta evaded sanctions.'
                                    '<a href="/file.pdf">Report</a></article></main>',
    }
    calls = []
    row, = collect_all(settings, sources=["uscc_research"], now=NOW,
                       fetch=lambda link: calls.append(link) or pages[link])
    assert calls == list(pages) and row.native_id == "uscc:" + url
    assert row.source_metadata["summary"] == "Card abstract" and row.title == "Timeline"
    assert row.source_metadata["congress_investigation"] and row.source_metadata["congress_report"]
    assert row.content_text == "Hong Kong firm Delta evaded sanctions. Report"
    assert row.attachments[0]["url"] == "https://www.uscc.gov/file.pdf"
    assert not row.is_congress_bill and is_congress_investigation(row)
    engine = RulesEngine(settings)
    assert engine.classify(row).gray_zone
    for title in ("Chinese companies and AI", "China sanctions timeline", "Sanctioned Russian firms"):
        assert not engine.classify(Article(row.source, title, SITE, NOW)).matched
    assert "【USCC研究报告】" in article_labels(row).prefix and "国会调查函" not in article_labels(row).prefix
    bot = DingTalkNotifier(environ={"DINGTALK_WEBHOOK_URL": SITE + "/hook"},
                           dingtalk_config=dict(settings.rules["dingtalk"], mention_policy="all",
                                                 quiet_hours_bj="", at_all_on_mention=True, min_interval_seconds=0))
    payloads = []
    bot._post_payload = lambda payload, **kw: payloads.append(payload)
    assert not bot.should_mention(row)
    bot.send_batch([row] + [Article("ofac_recent", f"Sanctions {i}", f"{SITE}/{i}", NOW,
                                    match_tracks=["GLOBAL_SANCTIONS_CONTROL"]) for i in range(4)])
    assert len(payloads) == 2 and "at" not in payloads[0]
    assert "【USCC研究报告】" in payloads[0]["actionCard"]["title"]


@pytest.mark.parametrize("source,html", [
    ("trmlabs_rss", '<main><article><p>{body}</p><aside>Ad</aside><div class="related">Other</div>'
                    '</article>Recommendation</main>'),
    ("chainalysis_rss", '<article class="related-posts__card">Recommendation</article>'
                        '<div class="single-post__content"><p>{body}</p><div class="cta">Ad</div></div>'),
    ("sayari_rss", ""),
])
def test_investigation_full_text_and_original(settings, tmp_path, source, html):
    body = "BoComm Leasing and a Hong Kong firm linked to sanctions evasion. " * 6
    inline = "No information " * 30 if html else body + "<p>The post Study\nappeared first on Sayari .</p>"
    pages = {SITE + "/story": html.format(body=body)} if html else {}
    row, = _collect(settings, source, _item("story", body=inline), pages)
    assert row.content_text == body.strip() and RulesEngine(settings).classify(row).gray_zone
    name = AGENCY_SHORT_LABELS[row.agency_group]
    assert name in _EXTERNAL_PROMPT and original_label(row) == f"打开 {name} 调查原文（example.test）"
    feed = FeedBuilder(tmp_path, SITE)
    feed.publish([row], now=NOW)
    assert feed.read_index()["schema_version"] == 1
    assert f"{name} 调查原文" in (tmp_path / row.web_archive_path).read_text("utf8")


def test_financial_signals_and_long_body_evidence(settings):
    engine = RulesEngine(settings)
    for name in ("BoComm", "BoCom Leasing", "Bank of Communications Financial Leasing", "BOCHK",
                 "Bank of China (Hong Kong)", "Chouzhou Commercial Bank", "Zheshang Bank", "Guangfa Bank",
                 "Huaxia Bank", "Bank of Ningbo", "Harbin Bank", "Agricultural Development Bank of China",
                 "Huione Guarantee", "Xinbi", "CMLN", "Chinese money laundering networks"):
        assert engine.classify(Article("trmlabs_rss", name + " faces sanctions", SITE, NOW)).gray_zone, name
    for term in ("underground banking", "money laundering network", "crypto exchange", "OTC brokers",
                 "stablecoins", "USDT", "shadow banking", "financial leasing", "ship leasing", "aircraft leasing"):
        assert engine.classify(Article("chainalysis_rss", "Chinese sanctions " + term, SITE, NOW)).gray_zone
        assert not engine.classify(Article("chainalysis_rss", "Sanctions " + term, SITE, NOW)).matched
    row = Article("occ_rss", "Enforcement actions", SITE, NOW, content_text="Other. " * 900 + "BoComm Leasing")
    assert "BoComm Leasing" in extract_china_excerpts(row, settings)


def test_review_evidence_boundaries():
    for phrase in ("occ_rss", "fed_enforcement_rss", "中资银行", "非中资外资银行", "整改协议", "终止令",
                   "uscc_research", "宏观政策趋势", "实际制裁生效日", "官方制裁或监管执法", "监管调查或点名风险",
                   "仅见于泄露单据或付款指示", "银行知情、实际到账、违规或遭美方调查", "主动合规拒接或业务收缩",
                   "关联方", "子公司已被正式列入 SDN 或实体清单"):
        assert phrase in _PROMPT


def test_bank_order_is_primary_and_uscc_report_is_independent(settings):
    deduper = StoryDeduplicator(settings)
    bank = Article("fed_enforcement_rss", "ICBC consent order", SITE + "/order", NOW)
    report = Article("uscc_research", "ICBC sanctions timeline", SITE + "/report", NOW)
    investigation = Article("sayari_rss", "ICBC sanctions risk", SITE + "/risk", NOW)
    RulesEngine(settings).classify(bank)
    mode, earlier = deduper.select_candidates(bank, [investigation, report])
    assert mode == "official_prior" and [row["id"] for row in earlier] == [investigation.id]
    assert deduper.select_candidates(report, [bank]) == ("skip", [])
    mode, candidates = deduper.select_candidates(investigation, [report, bank])
    assert mode == "external" and [row["authority_tier"] for row in candidates] == [1, 2]
