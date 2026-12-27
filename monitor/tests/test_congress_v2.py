from datetime import datetime, timezone

import pytest

from sanctions_watch.collectors.congress import CongressCollector
from sanctions_watch.config import load_config

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
BILLS = "https://www.govinfo.gov/rss/bills.xml"
PLAW = "https://www.govinfo.gov/rss/plaw.xml"
API = "https://api.congress.gov/v3/bill"


def rss(*packages):
    items = "".join(
        f"<item><title>Export controls {i}</title><pubDate>2026-12-26</pubDate>"
        f"<link>https://www.govinfo.gov/app/details/{pkg}</link></item>"
        for i, pkg in enumerate(packages)
    )
    return f"<rss><channel>{items}</channel></rss>"


def api_row(action, congress=119):
    return {
        "congress": congress, "type": "S.", "number": 6088, "title": "Sanctions Act",
        "latestAction": {"text": action, "actionDate": "2026-12-27"},
        "summaries": [{"text": "Export controls."}],
    }


@pytest.mark.parametrize(("versions", "stage"), [
    ("rh rs rch rcs rcp", "COMMITTEE_REPORTED"),
    ("eh cph eah rfs ath", "PASSED_HOUSE"),
    ("es cps eas rfh ats", "PASSED_SENATE"),
    ("enr", "ENROLLED"),
])
def test_all_gpo_versions(versions, stage):
    codes = versions.split()
    feed = rss(*(f"BILLS-119s{i}{code}" for i, code in enumerate(codes, 1)))
    collector = CongressCollector(now=NOW, fetch=lambda url: feed if url == BILLS else "<pre>Bill</pre>")
    items = collector.collect(sources=["govinfo_bills"])
    assert [item.source_metadata["version"] for item in items] == codes
    for i, item in enumerate(items, 1):
        assert item.native_id == f"119-s-{i}:{stage}"
        assert item.legislative_stage == stage
        assert item.legislative_stage_label


def test_reject_drafts_historical_and_unknown_stages_before_detail_requests():
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        if url == BILLS:
            return rss("BILLS-119hr1ih", "BILLS-119s2is", "BILLS-119hr3hih", "BILLS-119s4pcs",
                       "BILLS-119hr5pap", "BILLS-119s6unknown", "BILLS-118s7enr")
        if url == API:
            rows = [api_row("Introduced in House."), api_row("Referred to the Committee on Finance."),
                    api_row("Motion not agreed to in Senate."), api_row("Motion to reconsider."),
                    api_row("Passed Senate", congress=118)]
            for row in rows:
                row.pop("summaries")
            return {"bills": rows}

    settings = load_config(environ={"CONGRESS_API_KEY": "stub-congress"})
    collector = CongressCollector(settings, now=NOW, fetch=fetch)
    assert collector.collect(sources=["govinfo_bills", "congress_api"]) == []
    assert calls == [BILLS, API]


def test_plaw_only_current_public_law_fetches_text_and_identifies_origin():
    calls = []
    html = "https://www.govinfo.gov/content/pkg/PLAW-119publ46/html/PLAW-119publ46.htm"

    def fetch(url):
        calls.append(url)
        if url == PLAW:
            return rss("PLAW-80publ10", "PLAW-118publ11", "PLAW-119priv5", "PLAW-119publ46")
        return "<pre>Public Law 119-46\n[H.R. 605]\nBe it enacted\nExport controls.</pre>"

    item, = CongressCollector(now=NOW, fetch=fetch).collect(sources=["govinfo_plaw"])
    assert calls == [PLAW, html]
    assert item.source == "govinfo_plaw" and item.id.startswith("govinfo-plaw-20261226-")
    assert item.url == html and item.content_text.endswith("Export controls.")
    assert item.legislative_stage_label == "总统签署生效"
    assert item.source_metadata["bill_id"] == "119-plaw-46"
    assert item.source_metadata["origin_bill_id"] == "119-hr-605"
    assert item.native_id == "119-plaw-46:SIGNED_INTO_LAW"


def test_min_congress_config_applies_to_all_three_sources():
    settings = load_config(environ={"CONGRESS_API_KEY": "stub-congress"})
    settings.rules["sources"]["congress"]["min_congress"] = 120
    payloads = {
        BILLS: rss("BILLS-119s7enr"), PLAW: rss("PLAW-119publ10"),
        API: {"bills": [api_row("Passed Senate"), api_row("Passed Senate", congress=120)]},
    }
    collector = CongressCollector(settings, now=NOW, fetch=lambda url, **kwargs: payloads[url])
    item, = collector.collect()
    assert item.native_id == "120-s-6088:PASSED_SENATE"


@pytest.mark.parametrize(("action", "stage"), [
    ("Reported by the Committee on Finance.", "COMMITTEE_REPORTED"),
    ("Ordered to be Reported by Voice Vote.", "COMMITTEE_REPORTED"),
    ("Passed House without amendment.", "PASSED_HOUSE"),
    ("Agreed to in House by voice vote.", "PASSED_HOUSE"),
    ("Passed Senate.", "PASSED_SENATE"),
    ("Agreed to in Senate.", "PASSED_SENATE"),
    ("Presented to President.", "ENROLLED"),
    ("Cleared for White House.", "ENROLLED"),
    ("Became Public Law No: 119-46.", "SIGNED_INTO_LAW"),
    ("Signed by President.", "SIGNED_INTO_LAW"),
])
def test_api_decodes_latest_action(action, stage):
    settings = load_config(environ={"CONGRESS_API_KEY": "stub-congress"})
    collector = CongressCollector(settings, now=NOW, fetch=lambda url: {"bills": [api_row(action)]})
    item, = collector.collect(sources=["congress_api"])
    assert item.legislative_stage == stage
    assert item.native_id == f"119-s-6088:{stage}"
    if action.startswith("Became"):
        assert item.source_metadata["public_law_id"] == "119-plaw-46"


def test_same_stage_once_across_versions_and_api_but_later_stages_survive():
    def fetch(url, **kwargs):
        if url == BILLS:
            return rss("BILLS-119s6088es", "BILLS-119s6088ats", "BILLS-119s6088enr")
        if url == PLAW:
            return rss("PLAW-119publ46")
        if url == API:
            return {"bills": [api_row("Passed Senate."), api_row("Became Public Law No: 119-46.")]}
        return "<pre>Export controls.</pre>"

    settings = load_config(environ={"CONGRESS_API_KEY": "stub-congress"})
    items = CongressCollector(settings, now=NOW, fetch=fetch).collect()
    assert [item.native_id for item in items] == [
        "119-s-6088:PASSED_SENATE", "119-s-6088:ENROLLED", "119-plaw-46:SIGNED_INTO_LAW",
    ]
