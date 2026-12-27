from datetime import datetime, timezone
from io import BytesIO

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from sanctions_watch.collectors.fincen import FinCENCollector, URLS


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
SITE = "https://www.fincen.gov"
ADVISORIES = """
<table><tbody>
 <tr><td>12/26/2026</td><td class="views-field-title">
   <a href="/files/alert.pdf">FinCEN Alert on Russian sanctions</a></td></tr>
 <tr><td>12/26/2026</td><td><a href="/files/es.pdf">FinCEN Alert (Spanish)</a></td></tr>
 <tr><td>12/26/2026</td><td><a href="/files/fr.pdf">Advisory - French Translation</a></td></tr>
 <tr><td>12/26/2026</td><td><a href="/files/zh.pdf">Advisory (Simplified Chinese)</a></td></tr>
 <tr><td>12/12/2026</td><td><a href="/files/old.pdf">Older alert</a></td></tr>
 <tr><td>December 25, 2026</td><td class="views-field-title">
    <a href="/resources/advisories/fin-2026">Chinese military companies</a></td>
    <td><a href="/files/evasion.PDF">PDF</a></td></tr>
</tbody></table>
"""
ENFORCEMENT = """
<table><tbody>
 <tr><td><time datetime="2026-12-26">December 26</time></td>
   <td headers="view-title-table-column"><a href="/enforcement/settlement">Civil penalty</a></td>
   <td>$500,000</td></tr>
</tbody></table>
"""
NEWS = """
<div class="fincen-news-article">
  <div class="fincen-news-date">December 25, 2026</div>
  <div class="fincen-news-category">Press Release</div>
  <div class="fincen-news-title"><a href="/news/releases/test">FinCEN issues notice</a></div>
</div>
"""


@pytest.fixture
def pdf_bytes():
    writer = PdfWriter()
    for text in ("First page.", "Second page: Section 311."):
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET".encode("ascii"))
        page.replace_contents(stream)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_advisories_pdf_direct_linked_and_translations(pdf_bytes):
    paths = []

    def handle(request):
        paths.append(request.url.path)
        if str(request.url) == URLS["fincen_advisories"]:
            return httpx.Response(200, text=ADVISORIES)
        if request.url.path == "/resources/advisories/fin-2026":
            return httpx.Response(200, text="""
                <article><div class="field--name-body"><p>Landing text.</p></div>
                  <a href="/files/evasion.PDF">Original PDF</a>
                  <a href="/files/es.pdf">Spanish Version</a>
                </article>""")
        return httpx.Response(200, content=pdf_bytes, headers={"Content-Type": "application/pdf"})

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        articles = FinCENCollector(client=client, now=NOW).collect(
            since_days=3, sources=["fincen_advisories"]
        )
    assert len(articles) == 2
    assert sorted(paths) == sorted([
        "/resources/advisoriesbulletinsfact-sheets", "/files/alert.pdf",
        "/resources/advisories/fin-2026", "/files/evasion.PDF",
    ])
    for item in articles:
        assert item.source == "fincen_advisories" and item.agency_group == "FINCEN"
        assert "First page." in item.content_text
        assert "Second page: Section 311." in item.content_text
        assert len(item.attachments) == 1
        assert item.attachments[0]["label"]
        if item.title == "Chinese military companies":
            assert "Landing text." in item.content_text
            assert item.attachments[0]["url"] == SITE + "/files/evasion.PDF"
        else:
            assert item.attachments[0]["url"] == SITE + "/files/alert.pdf"


def test_invalid_pdf_keeps_link_and_other_sources():
    def handle(request):
        if str(request.url) == URLS["fincen_advisories"]:
            return httpx.Response(200, text=(
                '<table><tbody><tr><td>12/26/2026</td><td>'
                '<a href="/broken.pdf">Alert</a></td></tr></tbody></table>'
            ))
        if request.url.path == "/broken.pdf":
            return httpx.Response(200, content=b"not pdf")
        if str(request.url) == URLS["fincen_press"]:
            return httpx.Response(500)
        if str(request.url) == URLS["fincen_enforcement"]:
            return httpx.Response(200, text=ENFORCEMENT)
        return httpx.Response(200, text="<main><p>Consent Order</p></main>")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = FinCENCollector(client=client, now=NOW).collect(since_days=3)
    assert len(result) == 2
    by_source = {item.source: item for item in result}
    assert by_source["fincen_advisories"].attachments[0]["url"] == SITE + "/broken.pdf"
    assert by_source["fincen_enforcement"].title == "Civil penalty"
    assert by_source["fincen_enforcement"].content_text == "Consent Order"


def test_news_ignores_content_after_300_kib_from_first_article():
    paths = []

    def handle(request):
        paths.append(request.url.path)
        if str(request.url) == URLS["fincen_press"]:
            late = NEWS.replace("test", "tail").replace("issues notice", "issues another notice")
            return httpx.Response(200, text=NEWS + " " * (300 * 1024) + late)
        return httpx.Response(200, text="<div class='field--name-body'>Statement</div>")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = FinCENCollector(client=client, now=NOW).collect(
            since_days=3, sources=["fincen_press"]
        )
    assert paths == ["/news", "/news/releases/test"]
    assert len(result) == 1
    assert result[0].title == "FinCEN issues notice"
    assert result[0].raw_category == "Press Release"
    assert result[0].content_text == "Statement"


def test_news_handles_large_preamble_double_underscore_and_item_cap():
    news = NEWS.replace("fincen-news-title", "fincen-news-article__title")
    news = news.replace("Press Release", '<h3><a href="/category">Press Release</a></h3>')
    second = news.replace("test", "second").replace("issues notice", "issues second notice")
    third = news.replace("test", "third").replace("issues notice", "issues third notice")
    html = " " * 1_470_000 + news + " " * (260 * 1024) + second + third
    calls = []

    def fetch(url):
        calls.append(url)
        return html if url == URLS["fincen_press"] else "<article>Official text</article>"

    collector = FinCENCollector(fetch=fetch, now=NOW)
    collector.settings.rules["sources"]["fincen"]["max_items_per_run"] = 2
    items = collector.collect(sources=["fincen_press"])
    assert [a.title for a in items] == ["FinCEN issues notice", "FinCEN issues second notice"]
    assert calls == [SITE + "/news", SITE + "/news/releases/test", SITE + "/news/releases/second"]


@pytest.mark.parametrize("label", ["FIN-2026-NTC3", "FIN-2026-NTC3-supplement-three", "Notice 3"])
def test_advisory_number_and_descriptive_cell_are_both_retained(label):
    html = f"""<table><tbody><tr>
        <td class="views-field-title"><a href="/notice">{label}</a></td>
        <td>FinCEN Advisory on Sanctions Evasion</td>
        <td>12/26/2026</td><td><a href="/es.pdf">Spanish Version</a></td>
        </tr></tbody></table>"""
    item, = FinCENCollector(now=NOW, fetch=lambda url: (
        html if url == URLS["fincen_advisories"] else "<main>Original</main>"
    )).collect(sources=["fincen_advisories"])
    assert item.title == f"{label} — FinCEN Advisory on Sanctions Evasion"
    assert item.url == SITE + "/notice" and item.content_text == "Original"


def test_mixed_translation_links_and_pdf_without_filename(pdf_bytes):
    html = """<table><tbody><tr><td>12/26/2026</td><td class="views-field-title">
       <a href="/es.pdf">Spanish Version</a>
       <a href="/documents/123">FinCEN Alert on evasion</a></td></tr></tbody></table>"""
    paths = []

    def fetch(url):
        paths.append(url)
        return html if url == URLS["fincen_advisories"] else pdf_bytes

    item, = FinCENCollector(fetch=fetch, now=NOW).collect(sources=["fincen_advisories"])
    assert paths == [URLS["fincen_advisories"], SITE + "/documents/123"]
    assert item.title == "FinCEN Alert on evasion" and "First page." in item.content_text
    assert item.attachments == [{"label": item.title, "url": item.url}]
