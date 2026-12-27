"""离线契约用例，使用项目发布的 YAML 词表。"""

import pytest

from sanctions_watch.classifier.rules_engine import RulesEngine
from sanctions_watch.config import load_config
from sanctions_watch.models import Article


A = "CHINA_SANCTIONS"
B = "GLOBAL_SANCTIONS_GUIDANCE"


@pytest.fixture(scope="module")
def engine():
    return RulesEngine()


def article(source, title, body="", **fields):
    return Article(
        source=source,
        title=title,
        url="https://example.gov/release",
        published_at="2026-12-23",
        content_text=body,
        **fields,
    )


def test_dual_track_evidence_and_reclassification(engine):
    entry = article("treasury_press", "PRC Sanctions Alert", "PRC names appear on the SDN List.")
    result = engine.classify(entry)
    assert result.matched and result.high_confidence and not result.gray_zone
    assert result.match_tracks == entry.match_tracks == [A, B]
    assert result.matched_rules == entry.matched_rules == [
        "china:PRC", "sanctions:Sanctions", "sanctions:SDN List",
        "guidance:Alert", "context:Sanctions",
    ]
    entry.title = "Remarks on the budget"
    entry.content_text = ""
    assert not engine.classify(entry).matched
    assert entry.match_tracks == entry.matched_rules == []
    assert result.match_tracks == [A, B]


@pytest.mark.parametrize("title", [
    "Sanctions on Indochina and Cochinchina",
    "Fine China, BONE CHINA, and china clay under export controls",
    "Sanctions affecting fine   china",
    "Sanctions in Chinatown",
    "Restrictions on microchips in Europe",
    "Travel to Beijing",
    "General financial guidance",
])
def test_negative_examples(engine, title):
    result = engine.classify(article("treasury_press", title))
    assert not result.matched and not result.gray_zone and not result.high_confidence
    assert result.matched_rules == []


def test_negative_masks_only_that_occurrence(engine):
    result = engine.classify(article(
        "bis_news", "Export Controls on fine china", "Supplied by a firm in China and SMIC."
    ))
    assert result.match_tracks == [A]
    assert "china:China" in result.matched_rules
    assert "china:SMIC" in result.matched_rules
    assert "china:china" not in result.matched_rules
    assert engine.classify(article("treasury_press", "Sanctions fine", "China office")).matched


@pytest.mark.parametrize("source,title,body,tracks", [
    ("ofac_recent", "List changes", "Two firms from Macao", [A]),
    ("ofac_recent", "Notice", "Changes to sanctions", []),
    ("ofac_recent", "General License 31A", "Venezuela", [B]),
    ("treasury_press", "Bilateral meetings with China", "Financial cooperation", []),
    ("treasury_press", "Debt ceiling", "FAQ on sanctions", []),
    ("treasury_press", "Analysis", "Measures under the Bank Secrecy Act", [B]),
    ("dod_rss", "Report under Section 1260H", "", [A]),
    ("dod_rss", "Chinese Military Companies", "", [A]),
    ("dod_rss", "Procurement best practices", "", [B]),
    ("dod_rss", "Safety alert", "Personnel in China", []),
    ("fincen_advisories", "Report on patterns", "AML risks for banks", [B]),
    ("fincen_advisories", "Report on patterns", "Unrelated statistics", []),
    ("fincen_press", "FinCEN issues advisory", "Fraud", [B]),
    ("fincen_enforcement", "Settlement with a bank in Macau", "Section 311", [A]),
    ("bis_news", "Export Controls FAQ", "Huawei and other entities", [A, B]),
    ("bis_news", "Company joins Entity List", "Firm is based in the UK", []),
    ("govinfo_bills", "An Act concerning UFLPA", "", [A]),
    ("congress_api", "Trade Bill", "Provisions concerning NS-CMIC", [A]),
])
def test_source_and_context_thresholds(engine, source, title, body, tracks):
    result = engine.classify(article(source, title, body))
    assert result.match_tracks == tracks
    assert result.high_confidence == bool(tracks)
    assert not result.gray_zone


@pytest.mark.parametrize("category_field", ["raw_category", "source_metadata"])
def test_auto_guidance_category(engine, category_field):
    category = "regulations-and-guidance"
    fields = {category_field: category if category_field == "raw_category" else {"category": category}}
    result = engine.classify(article("ofac_recent", "New rule", **fields))
    assert result.match_tracks == [B]
    assert f"category:{category}" in result.matched_rules


def test_general_license_switch_preserves_independent_markers_and_china():
    settings = load_config()
    settings.rules["general"]["include_non_china_general_license"] = False
    engine = RulesEngine(settings)
    assert not engine.classify(article("ofac_recent", "General Licenses 1 and 2")).matched
    result = engine.classify(article("ofac_recent", "General License 2 FAQ"))
    assert result.match_tracks == [B]
    assert "guidance:FAQ" in result.matched_rules
    assert "guidance:General License" not in result.matched_rules
    assert engine.classify(article("ofac_recent", "General License for China")).match_tracks == [A, B]


@pytest.mark.parametrize("source,headline,high", [
    ("dod_rss", "China and the NDAA", False),
    ("govinfo_bills", "PRC procurement prohibition", False),
    ("bis_news", "China semiconductor market", False),
    ("bis_news", "PRC semiconductor restrictions", True),
    ("fincen_enforcement", "PRC civil penalty", True),
    ("treasury_press", "PRC visa restrictions", False),
])
def test_supporting_signals(engine, source, headline, high):
    result = engine.classify(article(source, headline))
    assert result.match_tracks == [A]
    assert any(term.startswith("supporting:") for term in result.matched_rules)
    assert result.high_confidence is high
    assert result.gray_zone is (not high)


def test_strong_second_track_protects_ambiguous_first_track(engine):
    result = engine.classify(article("dod_rss", "Procurement guidance", "NDAA and China"))
    assert result.match_tracks == [A, B]
    assert result.high_confidence and not result.gray_zone


def test_country_tags_and_guidance_category(engine):
    result = engine.classify(article(
        "bis_news", "Changes to export controls", raw_category="Compliance Note",
        source_metadata={"country_tags": ["China", "India"]},
    ))
    assert result.match_tracks == [A, B]
    assert {"china:China", "guidance:Compliance Note"} <= set(result.matched_rules)


@pytest.mark.parametrize("source", ["govinfo_bills", "congress_api"])
def test_congress_scan_counts_body_only_and_excludes_metadata(source):
    settings = load_config()
    settings.rules["sources"]["congress"]["bill_scan_chars"] = 10
    engine = RulesEngine(settings)
    entry = article(
        source, "An Act to expand sanctions", " " * 10 + "China",
        raw_category="China alert", source_metadata={"abstract": "Sanctions against China"},
    )
    assert not engine.classify(entry).matched
    entry.content_text = " " * 5 + "China"
    assert engine.classify(entry).match_tracks == [A]
    assert len(entry.content_text) == 10


def commerce(title, body="", slug="international-trade-administration"):
    return article(
        "federal_register", title, body, agency_group="COMMERCE",
        source_metadata={"agencies": [{"slug": "commerce-department"}, {"slug": slug}]},
    )


@pytest.mark.parametrize("measure", [
    "Antidumping", "Countervailing Duty", "Sunset Review", "Administrative Review",
    "Scope Ruling", "Less-Than-Fair-Value", "Circumvention Inquiry", "Duty Order",
])
def test_ita_switch(engine, measure):
    entry = commerce(f"{measure} concerning imports from China")
    assert not engine.classify(entry).matched
    settings = load_config()
    settings.rules["general"]["include_trade_remedies"] = True
    result = RulesEngine(settings).classify(entry)
    assert result.match_tracks == [A]
    assert f"trade_remedy:{measure}" in result.matched_rules
    assert not RulesEngine(settings).classify(commerce(f"{measure} concerning imports from Italy")).matched


@pytest.mark.parametrize("exception", [
    "Export Controls", "Export Administration Regulations", "Entity List", "ICTS", "National Security",
])
def test_ita_security_exception(engine, exception):
    result = engine.classify(commerce("PRC Antidumping Review", f"Additional {exception} measures"))
    assert result.match_tracks == [A] and result.high_confidence
    assert f"trade_exception:{exception}" in result.matched_rules


def test_trade_filter_scope_and_fr_context(engine):
    assert not engine.classify(commerce("China Antidumping Duty Order", "Sanctions")).matched
    assert engine.classify(commerce(
        "Administrative Review of Sanctions", "China", slug="industry-and-security-bureau"
    )).match_tracks == [A]
    result = engine.classify(article(
        "federal_register", "Administrative Review", agency_group="OFAC",
        source_metadata={"abstract": "Firms in Hong Kong"},
    ))
    assert result.match_tracks == [A]
    assert "agency:OFAC" in result.matched_rules


def test_config_can_change_terms_and_disable_sources():
    settings = load_config()
    settings.rules["china_signals"]["standard"] = [r"\bExample Corp\b"]
    settings.rules["sources"]["fincen"]["enabled"] = False
    engine = RulesEngine(settings)
    assert not engine.classify(article("bis_news", "China sanctions")).matched
    assert engine.classify(article("bis_news", "EXAMPLE Corp sanctions")).match_tracks == [A]
    assert not engine.classify(article("fincen_press", "FinCEN Alert on sanctions")).matched


def test_hard_wraps_in_bill_and_pdf_do_not_split_terms_or_change_original(engine):
    bill = article("govinfo_bills", "PRC measures", "New Export\n   Controls.")
    assert "sanctions:Export Controls" in engine.classify(bill).matched_rules
    assert bill.content_text == "New Export\n   Controls."
    entry = article("fincen_advisories", "Report", "New Bank Secrecy\nAct guidance.")
    assert engine.classify(entry).match_tracks == [B]
