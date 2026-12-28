from datetime import datetime, timezone

import httpx

from sanctions_watch.collectors.federal_register import FederalRegisterCollector, strip_fr_boilerplate


NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
MAPPING = {
    "industry-and-security-bureau": "COMMERCE",
    "commerce-department": "COMMERCE",
    "foreign-assets-control-office": "OFAC",
    "investment-security-office": "OFAC",
    "financial-crimes-enforcement-network": "FINCEN",
    "defense-department": "DOD",
}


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
    assert set(params.get_list("conditions[agencies][]")) == set(MAPPING) - {"commerce-department"}
    assert calls[1].params.get_list("conditions[agencies][]") == ["commerce-department"]
    assert params["conditions[publication_date][gte]"] == "2026-12-24"
    assert params["order"] == "newest" and params["per_page"] == "50"
    assert {str(url) for url in calls[2:]} == {d["body_html_url"] for d in documents[:len(MAPPING)]}
    assert len(calls) == len(MAPPING) + 2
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
        if request.url.path.endswith("ofac.html"):
            return httpx.Response(403)
        return httpx.Response(200, text="<p>Joint notice.</p>")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        articles = FederalRegisterCollector(client=client, now=NOW).collect(since_days=3)
    assert len(calls) == 4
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
        assert params["per_page"] == 50
        if commerce not in agencies:
            return {"results": [core]}
        noise = [document(f"fish-{n}", commerce, noaa) for n in range(47)]
        return {"results": noise + [core, joint, plain]}

    articles = FederalRegisterCollector(fetch=fetch, now=NOW).collect()
    assert pages == [[s for s in MAPPING if s != commerce], [commerce]]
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
