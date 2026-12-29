from datetime import datetime, timezone
from threading import Barrier, get_ident
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from sanctions_watch.collectors import FinCENCollector, OFACCollector, collect_all
from sanctions_watch.collectors.base import clean_text, soup
from sanctions_watch.collectors.ofac import INDEX_URL
from sanctions_watch.config import load_config
from sanctions_watch.models import Article

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


def action(day, name):
    return {"date": day, "title": name, "url": f"/actions/{name}"}


def test_disabled_limit_default_window_and_reuse():
    settings = load_config()
    settings.rules["sources"]["treasury_press"]["enabled"] = False
    settings.rules["sources"]["ofac_recent"]["max_items_per_run"] = 2
    calls = []

    def fetch(url):
        calls.append(url)
        if url == INDEX_URL:
            return [
                action("2026-12-28", "Future"), action("bad", "Unknown"),
                action("2026-12-23", "Old"), action("2026-12-24", "Boundary"),
                action("2026-12-27", "Today"), action("2026-12-26", "Yesterday"),
            ]
        return "<main>Text</main>"

    collector = OFACCollector(settings, now=NOW, fetch=fetch)
    assert [a.title for a in collector.collect()] == ["Boundary", "Today"]
    assert calls == [INDEX_URL, "https://ofac.treasury.gov/actions/Boundary",
                     "https://ofac.treasury.gov/actions/Today"]
    assert [a.title for a in collector.collect(0)] == ["Today"]
    assert collector.collect(sources=[]) == []
    with pytest.raises(ValueError, match="since_days"):
        collector.collect(-1)


def test_collect_all_isolates_failed_feed_and_deduplicates_sources(caplog):
    served = []

    def fetch(url):
        served.append(url)
        if url == INDEX_URL:
            return [action("2026-12-26", "OFAC")]
        if url.endswith("/actions/OFAC"):
            return "<div class='region-content'>First.</div>"
        if url.endswith("/press-releases"):
            raise httpx.ConnectError("private detail")
        if "/api/v1/public-inspection-documents.json?" in url:
            return {"results": []}
        if "/api/v1/documents.json?" in url:
            return {"results": [{
                "title": "FR title", "document_number": "2026-1", "publication_date": "2026-12-26",
                "html_url": "https://ofac.treasury.gov/actions/OFAC/?utm_content=email",
                "agencies": [{"slug": "foreign-assets-control-office"}],
            }]}
        pytest.fail(f"Unexpected request {url}")

    items = collect_all(fetch=fetch, now=NOW, sources=["treasury_press", "ofac_recent", "federal_register"])
    assert len(items) == 1 and items[0].content_text == "First."
    assert len(served) == 7 and "treasury_press" in caplog.text and "private detail" not in caplog.text
    published_urls = [url for url in served if "/api/v1/documents.json?" in url]
    pi_urls = [url for url in served if "/api/v1/public-inspection-documents.json?" in url]
    assert len(published_urls) == 2 and len(pi_urls) == 2
    assert all("document_number" in parse_qs(urlsplit(url).query)["fields[]"] for url in published_urls)


def test_client_not_closed_and_fetch_mutually_exclusive():
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[]))) as client:
        with pytest.raises(ValueError):
            OFACCollector(fetch=lambda url: "", client=client)
        assert OFACCollector(client=client).collect(sources=["ofac_recent"]) == []
        assert not client.is_closed


def test_fincen_seeks_split_marker_then_stops_reading_and_closes_stream():
    class LargePage(httpx.SyncByteStream):
        closed = False

        def __iter__(self):
            yield b" " * 1_470_000 + b'<div class="fincen-news-art'
            yield b'icle"><time datetime="2026-12-26"></time>'
            yield b'<a class="fincen-news-article__title" href="/press">Release title</a></div>'
            for _ in range(30):
                yield b" " * 10240
            pytest.fail("Requested the rest of the 4.7 MB page")

        def close(self):
            self.closed = True

    page = LargePage()

    def handle(request):
        if request.url.path == "/news":
            return httpx.Response(200, stream=page)
        return httpx.Response(200, text="<main>Full statement</main>")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        item, = FinCENCollector(client=client, now=NOW).collect(sources=["fincen_press"])
    assert item.title == "Release title" and item.content_text == "Full statement"
    assert page.closed


def test_html_parser_and_paragraphs():
    page = soup("""<html><nav>Links</nav><article><h2>Title</h2><p>First <b>order</b>.</p>
        <script>invisible</script><p>Second<br>line.</p><footer>Other</footer></article></html>""")
    assert page.builder.NAME == "html.parser"
    assert clean_text(page) == "Title\nFirst order.\nSecond\nline."


def test_duplicate_does_not_consume_an_item_slot():
    settings = load_config()
    settings.rules["sources"]["ofac_recent"]["max_items_per_run"] = 2
    rows = [action("2026-12-26", name) for name in ("First", "First", "Second", "Third")]
    items = OFACCollector(
        settings, now=NOW, fetch=lambda url: rows if url == INDEX_URL else "Detail",
    ).collect(sources=["ofac_recent"])
    assert [item.title for item in items] == ["First", "Second"]


def test_default_parallel_order_headers_and_serial_injection(monkeypatch):
    barrier = Barrier(2, timeout=5)
    threads = []

    def collect(self, source):
        threads.append(get_ident())
        if not self.custom_transport:
            assert "Mozilla" in self.client.headers["User-Agent"]
            assert "application/json" in self.client.headers["Accept"]
            barrier.wait()
        yield Article(source, source, "https://example.gov/" + source, NOW)

    for cls in (OFACCollector, FinCENCollector):
        monkeypatch.setattr(cls, "collect_source", collect)
    sources = ["ofac_recent", "fincen_press"]
    assert [i.source for i in collect_all(now=NOW, sources=sources)] == sources
    assert len(set(threads)) == 2
    threads.clear()
    with httpx.Client() as client:
        for kwargs in ({"fetch": lambda url: ""}, {"client": client}):
            assert [i.source for i in collect_all(now=NOW, sources=sources, **kwargs)] == sources
        assert not client.is_closed
    assert threads == [get_ident()] * 4


def test_source_errors_no_private_details_or_overwriting_success():
    def fail(url):
        raise httpx.ReadTimeout("secret details")

    errors = {}
    assert not collect_all(now=NOW, fetch=fail, sources=["federal_register", "treasury_press"], errors_out=errors)
    assert errors == {"federal_register": "ReadTimeout", "treasury_press": "ReadTimeout"}
    errors.clear()
    assert not OFACCollector(fetch=fail).collect(sources=["ofac_recent"], errors_out=errors)
    assert errors == {"ofac_recent": "ReadTimeout"}


def test_clean_hidden_page_controls():
    attrs = ["role=tooltip", "id=document-headings-tooltip"] + [
        f"class={c}" for c in ("dropdown-menu", "tooltip", "fr-tooltip", "printed-page-details",
                              "unprinted-element-details", "social-share", "addtoany_share_save_container")]
    assert clean_text("Official" + "".join(f"<div {a}>Noise</div>" for a in attrs)) == "Official"
