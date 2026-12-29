import json
from datetime import datetime, timezone

import httpx
import pytest

from sanctions_watch.collectors.bis_commerce import BISCommerceCollector
from sanctions_watch.config import load_config


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


def _bis_settings():
    cfg = load_config(environ={})
    cfg.rules["sources"]["bis_news"]["enabled"] = True
    return cfg


def next_page(props):
    # Next.js escapes '<' so nested HTML cannot close the enclosing script element.
    data = json.dumps({"props": {"pageProps": props}, "page": "/news-updates"}).replace("<", r"\u003c")
    return f'<html><body><script type="application/json" id="__NEXT_DATA__">{data}</script></body></html>'


def teaser(title, path, html, date="2026-12-26T14:05:00Z"):
    return {
        "publishedOn": {"time": date},
        "path": path,
        "title": title,
        "body": {"processed": html},
        "countryTag": [{"name": "China"}, {"name": "Singapore"}],
        "newsUpdatesTopic": [{"name": "Export Controls"}, "Guidance"],
    }


def test_null_publication_dates_fall_back_in_order_without_refreshing_old_news(caplog):
    dates = {"created": {"time": "2026-12-25"}, "changed": {"time": "2026-12-27"}}
    body = "<p>" + "Full release. " * 40 + "</p>"
    rows = [
        dict(teaser("Published", "/first", body), **dates),
        dict(teaser("Created", "/second", body), publishedOn=None, **dates),
        dict(teaser("Changed", "/third", body, None), created={}, changed=dates["changed"]),
        dict(teaser("Old", "/old", body, "2024-01-01"), **dates),
        {"title": "No date", "path": "/undated", "publishedOn": None, "created": None},
    ]
    items = BISCommerceCollector(
        settings=_bis_settings(), fetch=lambda url: next_page({"pressReleaseTeasers": rows}), now=NOW,
    ).collect()
    assert [(a.title, a.published_at[:10]) for a in items] == [
        ("Published", "2026-12-26"), ("Created", "2026-12-25"), ("Changed", "2026-12-27"),
    ]
    assert not caplog.records


def test_next_data_processed_body_tags_and_embedded_pdfs():
    body = "<p>Entity List update.</p><p>" + "Full release. " * 40 + "</p>"
    body += """<a href="/files/Notice.PDF?v=2">Official notice</a>
        <a href="https://www.bis.gov/help">Help</a><script>tracking()</script>"""
    old = teaser("Old", "/old", "", "2025-09-02T12:00:00Z")
    valid = teaser("New guidance", "/press-release/update", body)
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, text=next_page({"pressReleaseTeasers": [old, {}, valid]}))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        article, = BISCommerceCollector(settings=_bis_settings(), client=client, now=NOW).collect(since_days=3)
    assert calls == ["https://www.bis.gov/news-updates"]
    assert article.source == "bis_news"
    assert article.agency_group == "COMMERCE"
    assert article.title == "New guidance"
    assert article.url == "https://www.bis.gov/press-release/update"
    assert article.published_at == "2026-12-26T14:05:00Z"
    assert "Entity List update." in article.content_text
    assert article.content_text.count("Full release.") == 40
    assert "tracking" not in article.content_text and "<p>" not in article.content_text
    assert [a["url"] for a in article.attachments] == ["https://www.bis.gov/files/Notice.PDF?v=2"]
    assert article.source_metadata["countryTag"] == valid["countryTag"]
    assert article.source_metadata["country_tags"] == ["China", "Singapore"]
    assert article.source_metadata["newsUpdatesTopic"] == valid["newsUpdatesTopic"]
    assert article.raw_category == "Export Controls, Guidance"


@pytest.mark.parametrize("mode", ["html", "hydrated", "failure"])
def test_short_teaser_supplement_and_fallback(mode):
    short = teaser("New order", {"alias": "/release/123"},
                   '<p>See order.</p><a href="/order.pdf">Order</a>',
                   int(datetime(2026, 12, 26, tzinfo=timezone.utc).timestamp()))
    detail = """<p>Full text with export restrictions.</p>
        <a href="/order.pdf">Order</a><a href="/annex.pdf">Annex</a>"""
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/news-updates":
            return httpx.Response(200, text=next_page({"pressReleaseTeasers": [short]}))
        if mode == "failure":
            return httpx.Response(503)
        if mode == "hydrated":
            return httpx.Response(200, text=next_page({"pressRelease": {"body": {"processed": detail}}}))
        return httpx.Response(200, text=f"<header>Menu</header><article>{detail}</article>")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        article, = BISCommerceCollector(settings=_bis_settings(), client=client, now=NOW).collect(since_days=3)
    assert calls == ["/news-updates", "/release/123"]
    assert article.published_at == "2026-12-26T00:00:00Z"
    assert "Menu" not in article.content_text
    expected = ["https://www.bis.gov/order.pdf"]
    if mode == "failure":
        assert "See order." in article.content_text
    else:
        assert "Full text with export restrictions." in article.content_text
        expected.append("https://www.bis.gov/annex.pdf")
    assert [a["url"] for a in article.attachments] == expected
