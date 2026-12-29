"""Network-free v2.5 collector fixtures. Test the public entry points and repair routing."""

from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from sanctions_watch import pipeline
from sanctions_watch.collectors import (
    BISCommerceCollector, DOJCollector, DoDCollector, FederalRegisterCollector, FinCENCollector, collect_all,
)
from sanctions_watch.collectors.base import extract_pdf_text, rss_items
from sanctions_watch.collectors.federal_register import API_URL, primary_agency
from sanctions_watch.config import load_config
from sanctions_watch.models import Article


NOW = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
DOJ = "https://www.justice.gov"
NSD_URL = DOJ + "/nsd/nsd-news"
RSS_URL = DOJ + "/news/rss?type[0]=press_release&m=1"


def _rss(*items):
    return ("""<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"
        xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>""" + "".join(items) + "</channel></rss>")


def _item(title, link, description="", extra="", date="2026-12-29"):
    return (f"<item><title>{title}</title><link>{link}</link><pubDate>{date}</pubDate>"
            f"<description><![CDATA[{description}]]></description>{extra}</item>")


@pytest.mark.parametrize("source,prefix", [("whitehouse_rss", "whitehouse"), ("state_rss", "state")])
def test_embedded_content_categories_and_detail_boundaries(source, prefix):
    full = _item("Order", "/full", "Short", f"""
        <dc:creator>Press Office</dc:creator><guid>001</guid>
        <category>Actions</category><category>Executive Orders</category>
        <content:encoded><![CDATA[<p>{"IEEPA " * 50}</p><a href="/annex.pdf">Annex</a>]]></content:encoded>""")
    xml = _rss(full, _item("Short", "/short/?utm_source=rss", "a" * 239),
               _item("Long", "/long", "b" * 240), _item("Empty", "/empty"),
               _item("Old", "/old", "summary", date="2026-12-20"))
    first = next(rss_items(xml.encode()))
    assert first["category"] == "Executive Orders" and first["categories"] == ["Actions", "Executive Orders"]
    calls = []

    def fetch(url):
        calls.append(url)
        if len(calls) == 1:
            return xml
        return f"""<main>Noise<article><div class="wp-block-post-content">
                 <p>{"Longer order. " * 25}</p><a href="/order.pdf">Order</a></div></article></main>"""

    order, short, long, empty = collect_all(sources=[source], now=NOW, fetch=fetch)
    assert len(calls) == 2 and calls[1].endswith("/short/?utm_source=rss")
    if source == "whitehouse_rss":
        assert calls[0] == "https://www.whitehouse.gov/presidential-actions/feed/"
    assert order.native_id == f"{prefix}:001"
    assert order.source_metadata == {"guid": "001", "creator": "Press Office", "categories": first["categories"]}
    assert order.content_text.count("IEEPA") == 50 and order.attachments[0]["url"].endswith("/annex.pdf")
    assert short.content_text.startswith("Longer order") and short.attachments[0]["url"].endswith("/order.pdf")
    assert short.native_id == short.url and short.url.endswith("/short")
    assert short.source_metadata == {"guid": "", "creator": ""}
    assert long.content_text == "b" * 240 and not empty.content_text


def test_kharon_calls_only_current_details_and_keeps_lead_on_error(caplog):
    xml = _rss(_item("Old", "/old", "Old lead", date="2026-12-01"),
               _item("Report", "/brief/1", "Lead " * 100,
                     "<category>China</category><category>Sanctions</category><guid>K1</guid>"),
               _item("Unavailable", "/brief/2/?utm_medium=rss", "Lead only"),
               _item("No lead", "/brief/3"))
    calls = []

    def fetch(url):
        calls.append(url)
        if url == "https://www.kharon.com/brief/rss.xml":
            return xml
        if url.endswith("/1"):
            return '<main>Noise<article>Investigation <a href="/map.pdf">Map</a></article></main>'
        if "/2/" in url:
            raise httpx.ReadTimeout("test")
        if url.endswith("/3"):
            return "<main>From main</main>"
        pytest.fail("Unexpected link")

    first, second, third = collect_all(sources=["kharon_rss"], now=NOW, fetch=fetch)
    assert len(calls) == 4 and first.native_id == "kharon:K1"
    assert first.source_metadata == {"guid": "K1", "categories": ["China", "Sanctions"]}
    assert first.content_text == "Investigation Map"
    assert first.attachments == [{"url": "https://www.kharon.com/map.pdf", "label": "Map"}]
    assert second.native_id == second.url == "https://www.kharon.com/brief/2"
    assert second.content_text == "Lead only" and "ReadTimeout" in caplog.text
    assert third.content_text == "From main"


def test_doj_deduplicates_before_detail_selection():
    html = """<div class="views-row"><time datetime="2026-12-29"></time>
              <h3><a href="/opa/pr/joint/">Joint announcement</a></h3></div>
              <article><a href="/opa/pr/second">Export action</a><div>December 28, 2026</div></article>
              <li><a href="/other">IEEPA</a>December 28, 2026</li>
              <div><a href="/opa/pr/undated">China</a></div>
              <div><a href="/opa/pr/old">Iran</a>December 20, 2026</div>"""
    xml = _rss(_item("Joint announcement", DOJ + "/opa/pr/joint?utm_source=rss", "IEEPA charges"),
               _item("Domestic", "/opa/pr/domestic", "Local prosecution"),
               _item("FARA", "/opa/pr/failed", "Release lead"))
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        if url == NSD_URL:
            return html
        if url == RSS_URL:
            return xml
        if url.endswith("/joint"):
            return '<main>Noise<div property="content:encoded">Joint <a href="/case.pdf">case</a></div></main>'
        if url.endswith("/second"):
            return '<article>Noise<div class="field--name-field-body">Full text</div></article>'
        if url.endswith("/failed"):
            return httpx.Response(403)
        pytest.fail("Unrelated detail requested")

    joint, second, routine, unavailable = collect_all(now=NOW, sources=["doj_news"], fetch=fetch)
    assert calls == [NSD_URL, RSS_URL, joint.url, second.url, unavailable.url]
    assert joint.agency_group == "DOJ" and joint.content_text == "Joint case"
    assert joint.attachments == [{"url": DOJ + "/case.pdf", "label": "case"}]
    assert second.content_text == "Full text" and second.published_at.startswith("2026-12-28")
    assert routine.content_text == "Local prosecution" and unavailable.content_text == "Release lead"


@pytest.mark.parametrize("failed", [{NSD_URL}, {RSS_URL}, {NSD_URL, RSS_URL}])
def test_doj_independent_index_failures(failed, caplog):
    def fetch(url, **kwargs):
        if url in failed:
            raise httpx.ReadTimeout("private")
        if url == NSD_URL:
            return '<li>12/29/2026 <a href="/opa/pr/one">NSD case</a></li>'
        return _rss(_item("RSS case", "/opa/pr/two", "Lead"))

    errors = {}
    items = DOJCollector(fetch=fetch, now=NOW).collect(errors_out=errors)
    assert "ReadTimeout" in caplog.text and "private" not in caplog.text
    if len(failed) == 2:
        assert not items and errors == {"doj_news": "ReadTimeout"}
    else:
        assert not errors and len(items) == 1
        assert items[0].title == ("RSS case" if NSD_URL in failed else "NSD case")


@pytest.mark.parametrize("signal", [
    "sanctions", "IEEPA", "ECRA", "AECA", "ITAR", "smuggling", "evasion", "evading", "forfeiture", "seized",
    "exports", "chips", "microchips", "semiconductors", "drones", "Iran", "Russia", "North Korea", "DPRK", "China",
    "Chinese", "PRC", "Hong Kong", "FARA", "14117", "sensitive personal data", "Strike Force",
])
def test_doj_preselection_on_title_or_summary(signal):
    assert DOJCollector.needs_detail(signal, "") and DOJCollector.needs_detail("Case", signal)


@pytest.mark.parametrize("source", ["whitehouse_rss", "kharon_rss", "doj_news"])
def test_refetch_dispatch(source):
    article = Article(source, "IEEPA announcement", "https://example.org/test", NOW)
    settings = load_config(environ={})
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
            200, text='<article>Updated <a href="/file.pdf">report</a></article>'))) as client:
        content, files = pipeline._refetch(settings, article, client)
    assert content == "Updated report" and files[0]["url"].endswith("/file.pdf")


def test_prefix_marker_absent_does_not_read_entire_stream():
    class LargePage(httpx.SyncByteStream):
        def __iter__(self):
            yield b"x" * (1024 * 1024 - 10)
            yield b"x" * 20 + b"marker"
            pytest.fail("Requested data beyond the scan budget")

    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=LargePage()))) as client:
        assert not FinCENCollector(client=client).get_prefix("https://example.org", 100, marker=b"marker")


def test_pdf_rejects_before_parsing_and_bounds_iteration(monkeypatch):
    pages = []

    def page_text():
        pages.append(1)
        return "ABCDE"

    def reader(stream):
        assert stream.read() == b"pdf"
        return SimpleNamespace(pages=[SimpleNamespace(extract_text=page_text)] * 130)

    monkeypatch.setattr("sanctions_watch.collectors.base.PdfReader", reader)
    with pytest.raises(ValueError):
        extract_pdf_text(b"too big", max_bytes=3)
    assert extract_pdf_text(b"pdf", max_chars=3) == "ABC" and len(pages) == 1
    assert extract_pdf_text(b"pdf", max_pages=2).split() == ["ABCDE", "ABCDE"]
    assert len(extract_pdf_text(b"pdf").split()) == 120 and len(pages) == 123


def test_dod_public_transport_all_the_way_to_oversize_pdf(monkeypatch, caplog):
    collector = DoDCollector(now=NOW, fetch=lambda _: pytest.fail("Skipped get_public"))
    calls = []

    def public(url):
        calls.append(url)
        if "RSS.ashx" in url:
            return url, _rss(_item("1260H", "/order", "Lead")).encode()
        if url.endswith("/order"):
            return url, b'<article>Official notice <a href="/annex.pdf">Annex</a></article>'
        return url, b"x" * 25_000_001

    monkeypatch.setattr(collector, "get_public", public)
    item, = collector.collect()
    assert len(calls) == 3 and calls[-1] == item.attachments[0]["url"]
    assert "Official notice" in item.content_text and "ValueError" in caplog.text


def test_bis_uses_configured_timeouts_for_list_and_details(monkeypatch):
    calls = []

    def public(url, **options):
        calls.append(options)
        if url.endswith("/news-updates"):
            return url, b"""<script id="__NEXT_DATA__">{"props":{"pageProps":{"pressReleaseTeasers":[
                {"publishedOn":{"time":"2026-12-29"}, "title":"Rule", "path":"/rule"}]}}}</script>"""
        return url, b"<main>Full content</main>"

    collector = BISCommerceCollector(now=NOW, fetch=lambda _: pytest.fail("Skipped get_public"))
    collector.settings.rules["sources"]["bis_news"]["enabled"] = True
    monkeypatch.setattr(collector, "get_public", public)
    item, = collector.collect()
    assert item.content_text == "Full content"
    assert calls == [{"first_timeout": 8.0, "fallback_timeout": 10.0}] * 2


def test_register_security_priority_and_skip_routine_bureaus_before_fetch():
    priority = [
        "executive-office-of-the-president", "u-s-customs-and-border-protection", "justice-department",
        "homeland-security-department", "federal-communications-commission", "commerce-department",
    ]
    core, doj = priority[0], priority[2]
    for i, slug in enumerate(priority):
        assert primary_agency(list(reversed(priority[i:])), priority) == slug
    noise = ["drug-enforcement-administration", "alcohol-tobacco-firearms-and-explosives-bureau",
             "prisons-bureau", "justice-programs-office", "juvenile-justice-and-delinquency-prevention-office",
             "parole-commission", "violence-against-women-office"]
    rows = [{"document_number": str(i), "title": f"Notice {i}", "agencies": [doj, slug],
             "publication_date": "2026-12-29", "html_url": f"/{i}", "body_html_url": f"/body/{i}"}
            for i, slug in enumerate(noise)]
    rows.append({**rows[0], "document_number": "joint", "agencies": [doj, noise[0], core]})
    bodies = []

    def fetch(url, params=None):
        if params is not None:
            return {"results": rows if url == API_URL else []}
        bodies.append(url)
        return "Executive order."

    item, = FederalRegisterCollector(now=NOW, fetch=fetch).collect()
    assert len(bodies) == 1 and item.agency_group == "WHITEHOUSE"
