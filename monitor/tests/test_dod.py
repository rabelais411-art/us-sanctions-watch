import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest

from sanctions_watch.collectors.dod import DoDCollector


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
RSS = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>DoD Releases</title>
  <item>
    <title>Expired</title><pubDate>Tue, 15 Dec 2026 00:00:00 GMT</pubDate>
    <link>https://www.war.gov/old</link>
  </item>
  <item>
    <title>1260H &amp; procurement</title>
    <pubDate>Sat, 26 Dec 2026 17:30:00 -0500</pubDate>
    <link>https://www.war.gov/News/Releases/Article/123/</link>
    <description><![CDATA[<p>Chinese military companies</p><p>Final sentence.</p>]]></description>
  </item>
  <item>
    <title>Next release</title>
    <pubDate>Sat, 26 Dec 2026 23:00:00 GMT</pubDate>
    <link>https://www.war.gov/News/Releases/Article/456/</link>
    <description>Short summary.</description>
  </item>
</channel></rss>"""


@pytest.mark.parametrize("failure", ["forbidden", "timeout"])
def test_redirect_and_detail_failure_preserve_complete_description(failure):
    calls = []

    def handler(request):
        calls.append((request.url.host, request.url.path.rstrip("/")))
        if request.url.host == "www.defense.gov":
            return httpx.Response(302, headers={"Location": "https://www.war.gov/feed"})
        if request.url.path == "/feed":
            return httpx.Response(200, text=RSS)
        if request.url.path.rstrip("/").endswith("/123"):
            if failure == "timeout":
                raise httpx.ReadTimeout("blocked", request=request)
            return httpx.Response(403, text="Access denied")
        return httpx.Response(200, text="""
            <main><nav>menu</nav><div class="article-body">
            <p>Full text of the second release.</p><p>End of release.</p></div></main>""")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        articles = DoDCollector(client=client, now=NOW).collect(since_days=3)
    assert calls == [
        ("www.defense.gov", "/DesktopModules/ArticleCS/RSS.ashx"),
        ("www.war.gov", "/feed"),
        ("www.war.gov", "/News/Releases/Article/123"),
        ("www.war.gov", "/News/Releases/Article/456"),
    ]
    first, second = sorted(articles, key=lambda a: a.published_at)
    assert (first.source, first.agency_group) == ("dod_rss", "DOD")
    assert first.title == "1260H & procurement"
    assert first.published_at == "2026-12-26T22:30:00Z"
    assert first.url.rstrip("/") == "https://www.war.gov/News/Releases/Article/123"
    assert first.source_metadata["link"] == "https://www.war.gov/News/Releases/Article/123/"
    assert first.content_text.split() == "Chinese military companies Final sentence.".split()
    assert second.content_text.split() == "Full text of the second release. End of release.".split()


def test_rss_only_no_detail_http():
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, text=RSS)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        articles = DoDCollector(client=client, now=NOW, fetch_details=False).collect(since_days=3)
    assert len(calls) == 1
    assert len(articles) == 2
    assert {a.title: a.content_text for a in articles}["Next release"] == "Short summary."


@pytest.mark.parametrize("statuses", [[403, 403], [403, 200, 403, 403], [403, 503, 403, 403]])
def test_only_consecutive_403s_stop_detail_requests_and_reset_next_run(statuses, caplog):
    rss = "<rss><channel>" + "".join(f"""
        <item><title>Release&amp;nbsp;  {i}</title><pubDate>2026-12-26</pubDate>
        <link>https://www.war.gov/news/{i}/</link>
        <description><![CDATA[<p>Start.</p><p>End {i}.</p>]]></description></item>
        """ for i in range(25)) + "</channel></rss>"
    calls = []

    def fetch(url):
        if "defense.gov" in url:
            return rss
        calls.append(url)
        return httpx.Response(statuses[len(calls) - 1], text="<main>Detail</main>")

    collector = DoDCollector(fetch=fetch, now=NOW)
    for _ in range(2):
        calls.clear()
        caplog.clear()
        items = collector.collect()
        assert len(items) == 25
        assert calls == [f"https://www.war.gov/news/{i}/" for i in range(len(statuses))]
        assert len(caplog.records) == len(statuses) - statuses.count(200)
        assert items[-1].title == "Release 24"
        assert items[-1].content_text == "Start.\nEnd 24."
        assert items[-1].source_metadata == {
            "description": "Start.\nEnd 24.", "link": "https://www.war.gov/news/24/",
        }


def test_optional_rss_tls_fallback_only_on_default_transport(monkeypatch):
    calls = []

    def broken(*args, **kwargs):
        raise httpx.ConnectError("TLS handshake")

    def fetch(url, **options):
        calls.append((url, options))
        return httpx.Response(200, text=RSS, request=httpx.Request("GET", "https://www.war.gov/feed"))

    monkeypatch.setitem(sys.modules, "curl_cffi", SimpleNamespace(requests=SimpleNamespace(get=fetch)))
    monkeypatch.setattr(httpx.Client, "get", broken)
    assert DoDCollector(now=NOW, fetch=broken).collect() == []
    assert calls == []
    assert len(DoDCollector(now=NOW, fetch_details=False).collect()) == 2
    assert len(calls) == 1 and calls[0][1]["verify"] is True
    monkeypatch.setitem(sys.modules, "curl_cffi", None)
    assert DoDCollector(now=NOW, fetch_details=False).collect() == []


@pytest.mark.parametrize("details", [True, False])
def test_dod_enclosure_description_and_detail_pdfs(monkeypatch, details, caplog):
    calls = []
    rss = """<rss><channel><item><title>List update</title>
    <pubDate>2026-12-26</pubDate><link>https://example.gov/release/</link>
    <description><![CDATA[<p>Notice.</p><a href="/a.pdf">Attachment</a>]]></description>
    <enclosure type="application/pdf" url="/1260H"/></item></channel></rss>"""

    def fetch(url):
        calls.append(url)
        if "RSS.ashx" in url:
            return rss
        if url.endswith("release/"):
            return ('<article>Official long release text.<a href="/a.pdf">Same PDF</a>'
                    '<a href="/b.PDF?param=1">Another PDF</a></article>')
        if url.endswith("/a.pdf"):
            raise httpx.ConnectError("sensitive")
        return b"test fixture"

    def reader(stream):
        assert stream.read() == b"test fixture"
        return SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: "Shanghai Sample Co.")])

    monkeypatch.setattr("sanctions_watch.collectors.base.PdfReader", reader)
    item, = DoDCollector(now=NOW, fetch=fetch, fetch_details=details).collect()
    assert len(item.attachments) == (3 if details else 2)
    if details:
        assert len(calls) == 5 and item.content_text.count("Shanghai Sample Co.") == 2
        assert "Official long release" in item.content_text and "ConnectError" in caplog.text
    else:
        assert len(calls) == 1 and "Notice." in item.content_text
