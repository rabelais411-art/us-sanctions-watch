from datetime import datetime, timezone

import httpx
import pytest

from sanctions_watch.collectors.ofac import INDEX_URL, PRESS_URL, OFACCollector


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
ACTION = {
    "category": "regulations-and-guidance",
    "category_label": "Regulations and Guidance",
    "date": "2026-12-26",
    "id": 1234,
    "title": "OFAC issues FAQs &amp; guidance",
    "url": "/recent-actions/20261226",
}
PRESS = """
<div class="featured-stories">
  <article><h3 class="featured-stories__headline"><a href="/missing">No date</a></h3></article>
  <article>
    <div><time class="datetime" datetime="2026-12-25T10:00:00Z">December 25, 2026</time></div>
    <h3 class="featured-stories__headline"><a href="/news/press-releases/xy25">Treasury sanctions</a></h3>
  </article>
  <article>
    <time class="datetime">December 10, 2026</time>
    <h3 class="featured-stories__headline"><a href="/old">Old</a></h3>
  </article>
</div>
"""


def test_ofac_and_treasury_clean_details_and_filter_before_fetch():
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if str(request.url) == INDEX_URL:
            return httpx.Response(200, json=[
                None, {"date": "unknown"}, dict(ACTION, date="20261101", url="/old"), ACTION,
            ])
        if str(request.url) == PRESS_URL:
            return httpx.Response(200, text=PRESS)
        if request.url.host == "ofac.treasury.gov":
            return httpx.Response(200, text="""
                <div>outside</div><div class="region-content"><p>Part one.</p>
                <script>noise</script><p>Part two.</p></div>""")
        return httpx.Response(200, text="""
            <div class="region-content">other headlines
              <div class="field--name-body"><p>Treasury text.</p></div></div>""")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        articles = OFACCollector(client=client, now=NOW).collect(since_days=3)
    assert len(articles) == 2
    recent, press = sorted(articles, key=lambda a: a.source)
    assert recent.source == "ofac_recent"
    assert recent.agency_group == press.agency_group == "OFAC"
    assert recent.title == "OFAC issues FAQs & guidance"
    assert recent.source_metadata["category"] == "regulations-and-guidance"
    assert recent.source_metadata["id"] == 1234
    assert recent.raw_category == "Regulations and Guidance"
    assert recent.content_text.split() == ["Part", "one.", "Part", "two."]
    assert "\n" in recent.content_text
    assert press.source == "treasury_press"
    assert press.title == "Treasury sanctions"
    assert press.published_at == "2026-12-25T10:00:00Z"
    assert press.content_text == "Treasury text."
    assert set(requests) == {
        INDEX_URL, PRESS_URL, "https://ofac.treasury.gov/recent-actions/20261226",
        "https://home.treasury.gov/news/press-releases/xy25",
    }


@pytest.mark.parametrize("failed", [INDEX_URL, PRESS_URL])
def test_isolate_bad_feed_and_keep_detail_fallback(failed):
    def handle(request):
        if str(request.url) == failed:
            raise httpx.ReadTimeout("offline")
        if str(request.url) == INDEX_URL:
            return httpx.Response(200, json={"data": [ACTION]})
        if str(request.url) == PRESS_URL:
            return httpx.Response(200, text=PRESS)
        return httpx.Response(503)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        articles = OFACCollector(client=client, now=NOW).collect(since_days=3)
    assert len(articles) == 1
    assert articles[0].source == ("treasury_press" if failed == INDEX_URL else "ofac_recent")
    assert articles[0].content_text == ""


@pytest.mark.parametrize("field", [True, False])
def test_treasury_share_blocks_longest_and_article_fallback(field):
    real = '<p>Actual release.</p><a href="/a.pdf">List</a>'
    if field:
        real = ('<div class="field--name-body">Short</div>'
                f'<div class="field--name-body">{real}</div>')
    html = ('<main><div class="field--name-body">Share Twitter Facebook LinkedIn</div>'
            f'<article>{real}</article></main>')
    text, files = OFACCollector(fetch=lambda _: html)._detail("treasury_press", PRESS_URL)
    assert text == "Actual release.\nList"
    assert files == [{"label": "List", "url": "https://home.treasury.gov/a.pdf"}]
