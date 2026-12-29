from datetime import datetime, timezone
from io import BytesIO

import httpx
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from sanctions_watch import pipeline
from sanctions_watch.classifier import RulesEngine
from sanctions_watch.collectors.federal_register import (
    API_URL, PI_API_URL, FederalRegisterCollector, strip_fr_boilerplate,
)
from sanctions_watch.models import deduplicate
from sanctions_watch.notifiers.dingtalk_cards import build_article_payload
from sanctions_watch.publisher import FeedBuilder


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
MAPPING = {
    "executive-office-of-the-president": "WHITEHOUSE",
    "foreign-assets-control-office": "OFAC",
    "investment-security-office": "OFAC",
    "financial-crimes-enforcement-network": "FINCEN",
    "state-department": "STATE",
    "defense-department": "DOD",
    "industry-and-security-bureau": "COMMERCE",
    "justice-department": "DOJ",
    "u-s-customs-and-border-protection": "DHS",
    "homeland-security-department": "DHS",
    "federal-communications-commission": "FCC",
    "commerce-department": "COMMERCE",
}
CORE_SLUGS = list(MAPPING)[:7]
SECURITY_SLUGS = list(MAPPING)[7:11]


def document(number, *slugs, date="2026-12-26"):
    return {
        "document_number": number,
        "title": f"Notice {number}",
        "publication_date": date,
        "type": "Notice",
        "abstract": f"Abstract {number}",
        "html_url": f"https://www.federalregister.gov/documents/{number}",
        "body_html_url": f"https://www.federalregister.gov/documents/full_text/html/{number}.html",
        "agencies": [{"slug": slug, "name": slug.replace("-", " ").title()} for slug in slugs],
        "pdf_url": f"https://www.govinfo.gov/content/pkg/FR-2026-12-26/pdf/{number}.pdf",
    }


def test_fields_agencies_cutoff_and_full_text():
    documents = [document(f"2026-1234{i}", slug) for i, slug in enumerate(MAPPING)]
    documents += [
        document("old", "commerce-department", date="2023-05-05"),
        document("wrong-slug", "other-defense-department"),
    ]
    calls = []

    def handler(request):
        calls.append(request.url)
        if request.url.path == "/api/v1/documents.json":
            return httpx.Response(200, json={"count": len(documents), "results": documents})
        if request.url.path == "/api/v1/public-inspection-documents.json":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(200, text="""
            <div><p>Full body of notice.</p><p>Final <strong>rule</strong>.</p>
            <script>discard()</script></div>""")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        articles = FederalRegisterCollector(client=client, now=NOW).collect(since_days=3)
    assert calls[0].host == "www.federalregister.gov"
    params = calls[0].params
    assert set(params.get_list("fields[]")) == {
        "document_number", "title", "publication_date", "type", "abstract",
        "html_url", "body_html_url", "agencies", "pdf_url",
    }
    assert params.get_list("conditions[agencies][]") == CORE_SLUGS
    assert calls[2].params.get_list("conditions[agencies][]") == SECURITY_SLUGS
    assert calls[4].params.get_list("conditions[agencies][]") == ["commerce-department"]
    assert params["conditions[publication_date][gte]"] == "2026-12-24"
    assert params["order"] == "newest" and params["per_page"] == "80"
    for published, pi in zip(calls[:6:2], calls[1:6:2]):
        assert str(published).split("?")[0] == API_URL
        assert published.params["per_page"] == "80"
        assert str(pi).split("?")[0] == PI_API_URL
        assert set(pi.params) == {"per_page", "conditions[agencies][]"}
        assert pi.params["per_page"] == "80"
        assert pi.params.get_list("conditions[agencies][]") == published.params.get_list("conditions[agencies][]")
    assert {str(url) for url in calls[6:]} == {d["body_html_url"] for d in documents[:len(MAPPING)]}
    assert len(calls) == len(MAPPING) + 6
    assert len(articles) == len(MAPPING)
    for article in articles:
        meta = article.source_metadata
        assert article.source == "federal_register"
        assert article.agency_group == MAPPING[meta["agencies"][0]["slug"]]
        assert meta["fr_type"] == article.raw_category == "Notice"
        assert meta["document_number"] in article.url
        assert article.published_at == "2026-12-26T00:00:00Z"
        assert article.content_text.startswith("Full body of notice.")
        assert "\n" in article.content_text and "Final" in article.content_text
        assert "discard" not in article.content_text and "Abstract" not in article.content_text
        assert article.attachments[0]["url"].endswith(meta["document_number"] + ".pdf")


def test_parent_and_subagency_mapping_bad_record_and_abstract_fallback():
    ofac = document("ofac", "treasury-department", "foreign-assets-control-office")
    ita = document("ita", "commerce-department", "international-trade-administration")
    ita["pdf_url"] = None
    ita["body_html_url"] = None
    joint = document("joint", "defense-department", "industry-and-security-bureau")
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/api/v1/documents.json":
            return httpx.Response(200, json={"results": [ofac, {}, ita, joint]})
        if request.url.path.endswith("public-inspection-documents.json"):
            return httpx.Response(200, json={"results": []})
        if request.url.path.endswith("ofac.html"):
            return httpx.Response(403)
        return httpx.Response(200, text="<p>Joint notice.</p>")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        articles = FederalRegisterCollector(client=client, now=NOW).collect(since_days=3)
    assert len(calls) == 8
    items = {a.source_metadata["document_number"]: a for a in articles}
    assert items["ofac"].agency_group == "OFAC"
    assert items["ofac"].content_text == "Abstract ofac"
    assert items["ita"].agency_group == "COMMERCE"
    assert items["ita"].source_metadata["agencies"] == ita["agencies"]
    assert items["ita"].attachments == []
    assert items["ita"].content_text == "Abstract ita"
    assert items["joint"].agency_group == "DOD"
    assert items["joint"].content_text == "Joint notice."


def test_reserved_core_page_noaa_screen_and_cross_query_overlap():
    noaa = "national-oceanic-and-atmospheric-administration"
    commerce = "commerce-department"
    bis = "industry-and-security-bureau"
    core = document("bis", commerce, bis)
    joint = document("joint", commerce, noaa, bis)
    plain = document("plain", commerce)
    pages = []
    details = []

    def fetch(url, params=None):
        if params is None:
            details.append(url)
            return "Full body"
        agencies = params["conditions[agencies][]"]
        pages.append(agencies)
        assert params["per_page"] == 80
        if commerce not in agencies:
            return {"results": [core]}
        noise = [document(f"fish-{n}", commerce, noaa) for n in range(47)]
        return {"results": noise + [core, joint, plain]}

    articles = FederalRegisterCollector(fetch=fetch, now=NOW).collect()
    assert pages == [CORE_SLUGS, CORE_SLUGS, SECURITY_SLUGS, SECURITY_SLUGS, [commerce], [commerce]]
    assert [a.source_metadata["document_number"] for a in articles] == ["bis", "joint", "plain"]
    assert [a.source_metadata["primary_slug"] for a in articles] == [bis, bis, commerce]
    assert details == [doc["body_html_url"] for doc in [core, joint, plain]]


def test_failed_core_query_still_collects_commerce_and_respects_disabled_agencies():
    pages = []

    def fetch(url, params=None):
        if params is None:
            return "Full body"
        agencies = params["conditions[agencies][]"]
        pages.append(agencies)
        if "commerce-department" not in agencies:
            return httpx.Response(503)
        return {"results": [document("commerce", "commerce-department")]}

    collector = FederalRegisterCollector(fetch=fetch, now=NOW)
    collector.settings.rules["sources"]["federal_register"]["include_public_inspection"] = False
    collector.settings.rules["sources"]["federal_register"]["agencies"] = [
        "commerce-department", "defense-department",
    ]
    item, = collector.collect()
    assert pages == [["defense-department"], ["commerce-department"]]
    assert item.title == "Notice commerce"


def test_headings_tooltip_only_at_start_and_abstract_fallback():
    noise = "DOCUMENT HEADINGS\nHelp.\nSee the Document Drafting\nHandbook for more details."
    assert strip_fr_boilerplate("Official " + noise) == "Official " + noise
    assert strip_fr_boilerplate("Document Headings\nOfficial") == "Document Headings\nOfficial"
    doc = document("invest", "commerce-department", "investment-security-office")
    doc["abstract"] = noise + "\nAbstract."
    for body, expected in [(noise + "\nOfficial.", "Official."), (noise, "Abstract.")]:
        def fetch(url, params=None):
            return {"results": [doc]} if params else body

        item, = FederalRegisterCollector(fetch=fetch, now=NOW).collect()
        assert item.content_text == expected
        assert item.source_metadata["abstract"] == "Abstract."
        assert item.source_metadata["primary_slug"] == "investment-security-office"


PI_NOW = datetime(2026, 12, 28, 14, tzinfo=timezone.utc)
RAW = "https://public-inspection.federalregister.gov/2026-26493.txt"
PI_BODY = "Removal of ChangXin Memory Technologies from the Section 1260H Chinese military companies list."


def inspection(**changes):
    return {
        **document("2026-26493", "defense-department", date="2026-12-29"),
        "title": "Removal of a Chinese Military Company", "filing_type": "regular",
        "filed_at": "2026-12-28T08:45:00-05:00", "raw_text_url": RAW,
        "html_url": "https://www.federalregister.gov/public-inspection/2026-26493",
        "toc_subject": "Defense", "toc_doc": "List changes", "subject_1": "1260H",
        "subject_2": "Removal", "subject_3": "CXMT", "excerpts": "Notice.", **changes,
    }


def test_pi_cxmt_when_only_one_index_succeeds(tmp_path, caplog):
    calls = []
    def handler(request):
        calls.append(request.url)
        if str(request.url) == RAW:
            return httpx.Response(200, text="Document Headings\nSee the Document Drafting Handbook "
                                            "for more details.\n  " + PI_BODY)
        if (str(request.url).startswith(PI_API_URL)
                and "defense-department" in request.url.params.get_list("conditions[agencies][]")):
            return httpx.Response(200, json={"results": [inspection()]})
        return httpx.Response(503)

    errors = {}
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        collector = FederalRegisterCollector(client=client, now=PI_NOW)
        article, = collector.collect(0, errors_out=errors)
        assert not errors and caplog.text.count("HTTPStatusError") == 5
        assert [str(u).split("?")[0] for u in calls] == [API_URL, PI_API_URL] * 3 + [RAW]
        assert pipeline._refetch(collector.settings, article, client) == (PI_BODY, article.attachments)
    assert article.native_id == "2026-26493" and article.agency_group == "DOD"
    assert article.content_text == PI_BODY and article.published_at == "2026-12-28T13:45:00Z"
    assert article.raw_category == "Notice · 提前公示"
    assert article.attachments == [{"label": "提前公示 PDF", "url": inspection()["pdf_url"]}]
    meta = article.source_metadata
    assert meta["public_inspection"] is True and meta["scheduled_publication_date"] == "2026-12-29"
    assert meta["document_number"] == article.native_id and meta["primary_slug"] == "defense-department"
    assert meta["abstract"] == "Defense\nList changes\n1260H\nRemoval\nCXMT\nNotice."
    assert all(meta[k] == inspection()[k] for k in ("raw_text_url", "filed_at", "filing_type", "agencies"))
    assert "CHINA_SANCTIONS" in RulesEngine(collector.settings).classify(article).match_tracks
    FeedBuilder(tmp_path).publish([article], now=PI_NOW)
    for output in (build_article_payload(article)["actionCard"]["text"],
                   (tmp_path / article.web_archive_path).read_text("utf-8")):
        assert "联邦公报提前公示" in output and "预计正式刊登日期 2026-12-29" in output


def pdf_bytes():
    stream = BytesIO()
    writer = PdfWriter()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    for line in ("ChangXin Memory", "Section 1260H"):
        page = writer.add_blank_page(width=300, height=300)
        page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 12 Tf 20 100 Td ({line}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(stream)
    return stream.getvalue()


@pytest.mark.parametrize("blocked", [" <!DOCTYPE html>Denied", "<HTML>Captcha", "redirect"])
def test_pi_blocked_text_falls_back_to_pdf_on_collect_and_refetch(blocked):
    pdf = pdf_bytes()
    def handler(request):
        if str(request.url).startswith(API_URL):
            return httpx.Response(200, json={"results": []})
        if str(request.url).startswith(PI_API_URL):
            return httpx.Response(200, json={"results": [inspection()]})
        if str(request.url) == RAW and blocked == "redirect":
            return httpx.Response(302, headers={"Location": "https://unblock.federalregister.gov/"})
        if request.url.path.endswith(".pdf"):
            return httpx.Response(200, content=pdf)
        return httpx.Response(200, text=blocked)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        collector = FederalRegisterCollector(client=client, now=PI_NOW)
        article, = collector.collect()
        assert article.content_text == "ChangXin Memory\nSection 1260H"
        assert pipeline._refetch(collector.settings, article, client) == (article.content_text, article.attachments)
        collector.settings.rules["general"]["max_content_chars"] = 10
        assert collector.pi_text("", inspection()["pdf_url"]) == "ChangXin M"


@pytest.mark.parametrize("filed,scheduled,accepted", [
    ("2026-12-22", "2026-12-29", True),
    ("2026-12-11", "2026-12-25", True),
    ("2026-12-10", "2026-12-29", False),
    ("2026-12-22", "2026-12-24", False),
    ("2026-12-22", "invalid", False),
    ("2026-12-28T23:59:00Z", None, True),
])
def test_pi_holiday_window_survives_final_filter(filed, scheduled, accepted):
    row = inspection(filed_at=filed, publication_date=scheduled)

    def fetch(url, params=None):
        if params is None:
            assert accepted and url == RAW
            return PI_BODY
        return {"results": [row] if url == PI_API_URL else []}

    articles = FederalRegisterCollector(now=PI_NOW, fetch=fetch).collect(3)
    assert bool(articles) == accepted
    if accepted:
        assert articles[0].published_at == (filed + "T00:00:00Z" if len(filed) == 10 else "2026-12-28T14:00:00Z")


def test_dhs_bureaus_screened_before_body_fetch_and_core_takes_priority():
    cbp, dhs = SECURITY_SLUGS[1:3]
    noise = ["federal-emergency-management-agency", "coast-guard", "transportation-security-administration",
             "u-s-citizenship-and-immigration-services", "secret-service"]
    docs = [document(slug, dhs, slug) for slug in noise]
    docs += [document("cbp", dhs, "coast-guard", cbp), document("state", dhs, cbp, "state-department"),
             document("parent", "commerce-department", dhs)]
    bodies = []

    def fetch(url, params=None):
        if params is None:
            bodies.append(url)
            return "UFLPA"
        return {"results": docs if url == API_URL else []}

    items = FederalRegisterCollector(now=NOW, fetch=fetch).collect()
    assert [a.source_metadata["primary_slug"] for a in items] == [cbp, "state-department", dhs]
    assert bodies == [d["body_html_url"] for d in docs[-3:]]


def test_pi_future_fallback_noaa_window_and_failed_requests():
    rows = [inspection(filed_at="2026-11-01"), inspection(agencies=["commerce-department",
            "national-oceanic-and-atmospheric-administration"]),
            inspection(filed_at=None, type=None, raw_text_url=None, pdf_url=None)]
    def fetch(url, params):
        return {"results": rows if url == PI_API_URL else []}
    article, = FederalRegisterCollector(now=PI_NOW, fetch=fetch).collect(0)
    assert article.published_at == "2026-12-28T14:00:00Z"
    assert article.content_text == article.source_metadata["abstract"]
    assert article.raw_category == "提前公示" and not article.attachments
    errors = {}
    failed = FederalRegisterCollector(now=PI_NOW, fetch=lambda url: httpx.Response(503))
    assert not failed.collect(errors_out=errors) and errors == {"federal_register": "HTTPStatusError"}


def test_published_wins_in_both_batch_orders_and_skips_pi_detail():
    official = document("2026-26493", "defense-department", date="2026-12-29")
    def fetch(url, params=None):
        if url == API_URL:
            return {"results": [official]}
        if url == PI_API_URL:
            return {"results": [inspection()]}
        if url != official["body_html_url"]:
            pytest.fail("Should not request PI details")
        return "Short."
    collector = FederalRegisterCollector(now=PI_NOW.replace(day=29), fetch=fetch)
    published, = collector.collect()
    assert published.title == official["title"]
    pi, = FederalRegisterCollector(
        now=PI_NOW, fetch=lambda url: {"results": [inspection()]} if "json" in url else PI_BODY).collect()
    assert deduplicate([pi, published]) == deduplicate([published, pi]) == [published]


def test_pi_zero_count_without_results_key_and_core_pi_not_starved_by_commerce(caplog):
    def fetch(url, params=None):
        if params is None:
            return PI_BODY if url == RAW else "Routine commerce notice."
        agencies = params["conditions[agencies][]"]
        if url == API_URL and agencies == ["commerce-department"]:
            return {"results": [document(f"ita-{i}", "commerce-department", date="2026-12-28") for i in range(80)]}
        if url == PI_API_URL and agencies == ["commerce-department"]:
            return {"count": 0, "description": "No public inspection documents"}
        if url == PI_API_URL:
            return {"results": [inspection()]}
        return {"count": 0}

    errors = {}
    articles = FederalRegisterCollector(now=PI_NOW, fetch=fetch).collect(0, errors_out=errors)
    assert not errors and "KeyError" not in caplog.text and "ValueError" not in caplog.text
    assert len(articles) == 80
    assert articles[0].source_metadata["document_number"] == "2026-26493"
    assert articles[0].source_metadata["public_inspection"] is True
