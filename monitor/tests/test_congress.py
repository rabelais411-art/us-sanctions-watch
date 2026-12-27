import json
from datetime import datetime, timezone

import httpx
import pytest

from sanctions_watch.classifier import RulesEngine
from sanctions_watch.collectors.congress import CongressCollector
from sanctions_watch.config import load_config

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
RSS = "https://www.govinfo.gov/rss/bills.xml"
PKG = "BILLS-119hr1024rh"
ROOT = f"https://www.govinfo.gov/content/pkg/{PKG}"
HTML = f"{ROOT}/html/{PKG}.htm"
FEED = f"""<?xml version="1.0"?>
<rss version="2.0" xmlns:gov="urn:govinfo"><channel>
  <item><title>Old</title><link>https://www.govinfo.gov/app/details/BILLS-119s11is</link>
    <pubDate>Tue, 01 Dec 2026 10:30:00 GMT</pubDate></item>
  <item><title>Malformed</title><guid>no-package</guid>
    <pubDate>Sun, 27 Dec 2026 01:00:00 GMT</pubDate></item>
  <item><title>H.R. 1024 - Sanctions &amp; investments</title>
    <link>https://www.govinfo.gov/app/details/{PKG}</link>
    <guid isPermaLink="false">{PKG}</guid>
    <pubDate>Sat, 26 Dec 2026 11:30:00 -0500</pubDate>
    <description><![CDATA[<p>RSS fallback</p>]]></description>
  </item>
  <item><title>Joint resolution</title><gov:packageId>BILLS-119sjres17es</gov:packageId>
    <pubDate>Sat, 26 Dec 2026 11:30:00 GMT</pubDate>
    <description>Short abstract.</description></item>
</channel></rss>"""
BILL = {
    "congress": 119, "type": "H.R.", "number": "1024", "title": "Investment restrictions",
    "updateDate": "2026-12-27", "url": "https://api.congress.gov/v3/bill/119/hr/1024?format=json",
    "latestAction": {"actionDate": "2026-12-26", "text": "Passed House."},
}


@pytest.mark.parametrize("title", [
    "H.R.&nbsp;11406&nbsp;(RH)",
    "H.R.&amp;nbsp;11406&amp;nbsp;  (RH)",
    "<![CDATA[H.R.&nbsp;11406&nbsp;\n(RH)]]>",
    "H.R.&#160;11406&#160;(RH)",
])
def test_rss_title_decodes_html_entities_and_collapses_spaces(title):
    feed = FEED.replace("H.R. 1024 - Sanctions &amp; investments", title)
    items = CongressCollector(fetch=lambda url: feed if url == RSS else "Body", now=NOW).collect(
        sources=["govinfo_bills"],
    )
    assert items[0].title == "H.R. 11406 (RH)"


def test_anonymous_rss_html_text_window_and_attachments():
    calls = []

    def fetch(url):
        calls.append(url)
        if url == RSS:
            return FEED.encode()
        if url == HTML:
            return ("<html><body>not the bill<pre>119th CONGRESS\nSec. 1. PRC.</pre>"
                    "<pre>Sec. 2. End.</pre></body></html>")
        return httpx.Response(404)

    full, fallback = CongressCollector(fetch=fetch, now=NOW).collect(sources=["govinfo_bills"])
    assert calls == [RSS, HTML, "https://www.govinfo.gov/content/pkg/BILLS-119sjres17es/html/BILLS-119sjres17es.htm"]
    assert full.url == HTML and full.title == "H.R. 1024 - Sanctions & investments"
    assert full.source == "govinfo_bills" and full.agency_group == "CONGRESS"
    assert full.source_metadata["packageId"] == PKG
    assert full.source_metadata["bill_id"] == "119-hr-1024"
    assert full.native_id == "119-hr-1024:COMMITTEE_REPORTED"
    assert full.published_at == "2026-12-26T16:30:00Z"
    assert full.content_text == "119th CONGRESS\nSec. 1. PRC.\n\nSec. 2. End."
    assert not full.content_truncated
    assert [item["url"] for item in full.attachments] == [
        f"{ROOT}/pdf/{PKG}.pdf", f"{ROOT}/xml/{PKG}.xml",
    ]
    assert fallback.source_metadata["bill_id"] == "119-sjres-17"
    assert fallback.content_text == "Short abstract."


@pytest.mark.parametrize("limit", [25, 200000])
def test_bill_cap_and_late_china_signal(limit):
    settings = load_config()
    settings.rules["general"]["max_content_chars"] = limit
    settings.rules["sources"]["congress"]["max_items_per_run"] = 1
    text = "A " * 100000 + "China sanctions"
    feed = FEED.replace("Sanctions &amp; investments", "Investments")
    item, = CongressCollector(
        settings, fetch=lambda url: feed if url == RSS else f"<pre>{text}</pre>", now=NOW,
    ).collect(sources=["govinfo_bills"])
    assert item.content_truncated and item.content_length <= limit
    assert item.url == HTML and item.content_text.startswith("A A A")
    if limit == 200000:
        assert item.content_text.endswith(HTML)
    assert not RulesEngine(settings).classify(item).matched


def test_api_overlays_rss_fetches_latest_summary_and_keeps_key_private(monkeypatch):
    monkeypatch.setenv("CONGRESS_API_KEY", "stub-congress")
    calls = []

    def handle(request):
        calls.append(request)
        if request.url.host == "www.govinfo.gov":
            if request.url.path == "/rss/plaw.xml":
                return httpx.Response(200, text="<rss><channel/></rss>")
            return httpx.Response(200, text=FEED if str(request.url) == RSS else "<pre>Bill.</pre>")
        if request.url.path == "/v3/bill":
            return httpx.Response(200, json={"bills": [
                dict(BILL, updateDate="2026-12-12"), {}, BILL,
                dict(BILL, type="S", number=42, title="Senate update",
                     summaries=[{"text": "<b>Inline.</b>"}]),
            ]})
        return httpx.Response(200, json={"summaries": [
            {"updateDate": "2026-12-26", "text": "<p>New sanctions against China.</p>"},
            {"updateDate": "2026-12-20", "text": "Old summary"},
        ]})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        items = CongressCollector(client=client, now=NOW).collect(since_days=3)
    assert [a.source for a in items] == ["govinfo_bills"] * 2 + ["congress_api"] * 2
    api_calls = [r for r in calls if r.url.host == "api.congress.gov"]
    assert [r.url.path for r in api_calls] == ["/v3/bill", "/v3/bill/119/hr/1024/summaries"]
    assert api_calls[0].url.params["fromDateTime"] == "2026-12-24T00:00:00Z"
    assert api_calls[0].url.params["sort"] == "updateDate desc"
    assert all(r.headers.get("X-API-Key") == "stub-congress" for r in api_calls)
    assert all("X-API-Key" not in r.headers for r in calls if r not in api_calls)
    assert all("stub-congress" not in str(r.url) for r in calls)
    bill, senate = items[-2:]
    assert bill.url == "https://www.congress.gov/bill/119th-congress/house-bill/1024"
    assert bill.content_text == "New sanctions against China.\n\nPassed House."
    assert bill.native_id == "119-hr-1024:PASSED_HOUSE"
    assert bill.source_metadata["latest_action"] == BILL["latestAction"]
    assert "stub-congress" not in json.dumps(bill.to_dict())
    assert senate.content_text.startswith("Inline.")
    assert RulesEngine().classify(bill).match_tracks == ["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"]


@pytest.mark.parametrize("failed", ["rss", "api", "summary"])
def test_congress_sources_and_summary_isolated(failed):
    def handle(request):
        if request.url.host == "www.govinfo.gov":
            stage = "rss"
            data = httpx.Response(200, text=FEED if str(request.url) == RSS else "Full text")
        elif request.url.path == "/v3/bill":
            stage = "api"
            data = httpx.Response(200, json={"bills": [BILL]})
        else:
            stage = "summary"
            data = httpx.Response(200, json={"summaries": [{"text": "China."}]})
        return httpx.Response(503) if failed == stage else data

    config = load_config(environ={"CONGRESS_API_KEY": "stub"})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        items = CongressCollector(config, client=client, now=NOW).collect(sources=["govinfo_bills", "congress_api"])
    assert len(items) == {"rss": 1, "api": 2, "summary": 3}[failed]
    if failed != "api":
        assert items[-1].source == "congress_api"
        assert "Passed House." in items[-1].content_text
    if failed == "summary":
        assert items[-1].content_text == "Passed House."


def test_custom_fetch_with_params_and_headers():
    calls = []

    def fetch(url, params, headers):
        calls.append((url, params, headers))
        return {"bills": [dict(BILL, congress=121, summaries=[{"text": "Legislation."}])]}

    settings = load_config(environ={"CONGRESS_API_KEY": "stub"})
    item, = CongressCollector(settings, now=NOW, fetch=fetch).collect(sources=["congress_api"])
    assert calls[0][0] == "https://api.congress.gov/v3/bill"
    assert calls[0][1]["format"] == "json" and calls[0][2]["X-API-Key"] == "stub"
    assert "/121st-congress/house-bill/1024" in item.url
