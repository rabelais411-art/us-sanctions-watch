"""离线契约用例，使用项目发布的 YAML 词表。"""

import pytest

from sanctions_watch.classifier.rules_engine import RulesEngine
from sanctions_watch.config import load_config
from sanctions_watch.models import Article


A = "CHINA_SANCTIONS"
C = "GLOBAL_SANCTIONS_CONTROL"
B = "GLOBAL_SANCTIONS_GUIDANCE"


@pytest.fixture(scope="module")
def engine():
    cfg = load_config(environ={})
    cfg.rules["sources"]["bis_news"]["enabled"] = True
    return RulesEngine(cfg)


def article(source, title, body="", **fields):
    return Article(
        source=source,
        title=title,
        url="https://example.gov/release",
        published_at="2026-12-23",
        content_text=body,
        **fields,
    )


def test_three_track_evidence_and_reclassification(engine):
    entry = article("treasury_press", "PRC Sanctions Alert", "PRC names appear on the SDN List.")
    result = engine.classify(entry)
    assert result.matched and result.high_confidence and not result.gray_zone
    assert result.match_tracks == entry.match_tracks == [A, C, B]
    assert entry.is_china_related
    assert result.matched_rules == entry.matched_rules == [
        "china:PRC", "sanctions:Sanctions", "sanctions:SDN List",
        "guidance:Alert", "context:Sanctions",
    ]
    entry.title = "Remarks on the budget"
    entry.content_text = ""
    entry.china_focus_zh = "待清空"
    assert not engine.classify(entry).matched
    assert entry.match_tracks == entry.matched_rules == []
    assert not entry.is_china_related and entry.china_focus_zh == ""
    assert result.match_tracks == [A, C, B]


@pytest.mark.parametrize("title", [
    "Sanctions on Indochina and Cochinchina",
    "Fine China, BONE CHINA, and china clay under export controls",
    "Sanctions affecting fine   china",
    "Sanctions in Chinatown",
])
def test_negative_china_examples_still_match_global_controls(engine, title):
    entry = article("treasury_press", title)
    result = engine.classify(entry)
    assert result.match_tracks == [C] and result.high_confidence
    assert not entry.is_china_related
    assert not any(term.startswith("china:") for term in result.matched_rules)


@pytest.mark.parametrize("title", [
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
    assert result.match_tracks == [A, C]
    assert "china:China" in result.matched_rules
    assert "china:SMIC" in result.matched_rules
    assert "china:china" not in result.matched_rules
    assert engine.classify(article("treasury_press", "Sanctions fine", "China office")).match_tracks == [A, C]


@pytest.mark.parametrize("source,title,body,tracks", [
    ("ofac_recent", "List changes", "Two firms from Macao", [A, C]),
    ("ofac_recent", "Notice", "Changes to sanctions", [C]),
    ("ofac_recent", "General License 31A", "Venezuela", [C, B]),
    ("treasury_press", "Bilateral meetings with China", "Financial cooperation", []),
    ("treasury_press", "Debt ceiling", "FAQ on sanctions", [C]),
    ("treasury_press", "Analysis", "Measures under the Bank Secrecy Act", []),
    ("dod_rss", "Report under Section 1260H", "", [A, C]),
    ("dod_rss", "Chinese Military Companies", "", [A, C]),
    ("dod_rss", "Procurement best practices", "", [B]),
    ("dod_rss", "Safety alert", "Personnel in China", []),
    ("fincen_advisories", "Report on patterns", "AML risks for banks", []),
    ("fincen_advisories", "Report on patterns", "Unrelated statistics", []),
    ("fincen_press", "FinCEN issues advisory", "Fraud", []),
    ("fincen_enforcement", "Settlement with a bank in Macau", "Section 311", [A, C]),
    ("bis_news", "Export Controls FAQ", "Huawei and other entities", [A, C, B]),
    ("bis_news", "Company joins Entity List", "Firm is based in the UK", [C]),
    ("govinfo_bills", "An Act concerning UFLPA", "", [A, C]),
    ("congress_api", "Trade Bill", "Provisions concerning NS-CMIC", [A, C]),
])
def test_source_and_context_thresholds(engine, source, title, body, tracks):
    stage = "PASSED_SENATE" if source in ("govinfo_bills", "congress_api") else ""
    entry = article(source, title, body, legislative_stage=stage)
    result = engine.classify(entry)
    assert result.match_tracks == tracks
    assert entry.is_china_related == (A in tracks)
    assert result.high_confidence == bool(tracks)
    assert not result.gray_zone


@pytest.mark.parametrize("category_field", ["raw_category", "source_metadata"])
def test_auto_guidance_category(engine, category_field):
    category = "regulations-and-guidance"
    fields = {category_field: category if category_field == "raw_category" else {"category": category}}
    result = engine.classify(article("ofac_recent", "New rule", **fields))
    assert result.match_tracks == [C, B]
    assert f"category:{category}" in result.matched_rules


def test_general_license_switch_preserves_independent_markers_and_china():
    settings = load_config()
    settings.rules["general"]["include_non_china_general_license"] = False
    engine = RulesEngine(settings)
    assert engine.classify(article("ofac_recent", "General Licenses 1 and 2")).match_tracks == [C]
    result = engine.classify(article("ofac_recent", "General License 2 FAQ"))
    assert result.match_tracks == [C, B]
    assert "guidance:FAQ" in result.matched_rules
    assert "guidance:General License" not in result.matched_rules
    assert engine.classify(article("ofac_recent", "General License for China")).match_tracks == [A, C, B]


@pytest.mark.parametrize("source,headline,high", [
    ("dod_rss", "China and the NDAA", False),
    ("bis_news", "China semiconductor market", True),
    ("bis_news", "PRC semiconductor restrictions", True),
    ("fincen_enforcement", "PRC civil penalty", True),
    ("treasury_press", "PRC visa restrictions", False),
])
def test_supporting_signals(engine, source, headline, high):
    result = engine.classify(article(source, headline))
    assert result.match_tracks == ([A, C] if source == "bis_news" else [A])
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
    assert result.match_tracks == [A, C, B]
    assert {"china:China", "guidance:Compliance Note"} <= set(result.matched_rules)


@pytest.mark.parametrize("source", ["govinfo_bills", "congress_api", "govinfo_plaw"])
def test_congress_scan_counts_body_only_and_excludes_metadata(source):
    settings = load_config()
    settings.rules["sources"]["congress"]["bill_scan_chars"] = 10
    engine = RulesEngine(settings)
    entry = article(
        source, "An Act to expand sanctions", " " * 10 + "China", legislative_stage="SIGNED_INTO_LAW",
        raw_category="China alert", source_metadata={"abstract": "Sanctions against China"},
    )
    assert engine.classify(entry).match_tracks == [A, C]
    entry.content_text = " " * 5 + "Italy"
    assert engine.classify(entry).match_tracks == [C]
    assert len(entry.content_text) == 10
    entry.title = "Budget bill"
    entry.content_text = " " * 10 + "Sanctions on China"
    assert not engine.classify(entry).matched
    entry.content_text = " Sanctions on China"
    assert engine.classify(entry).match_tracks == [A, C]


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
    assert result.match_tracks == ([A] if exception == "National Security" else [A, C])
    assert result.high_confidence
    assert f"trade_exception:{exception}" in result.matched_rules


def test_trade_filter_scope_and_fr_context(engine):
    assert engine.classify(commerce("China Antidumping Duty Order", "Sanctions")).match_tracks == [A, C]
    assert engine.classify(commerce(
        "Administrative Review of Sanctions", "China", slug="industry-and-security-bureau"
    )).match_tracks == [A, C]
    result = engine.classify(article(
        "federal_register", "Administrative Review", agency_group="OFAC",
        source_metadata={"abstract": "Firms in Hong Kong"},
    ))
    assert result.match_tracks == [A, C]
    assert "agency:OFAC" in result.matched_rules


def test_config_can_change_terms_and_disable_sources():
    settings = load_config()
    assert settings.rules["sources"]["bis_news"]["enabled"] is False
    settings.rules["sources"]["bis_news"]["enabled"] = True
    settings.rules["china_signals"]["standard"] = [r"\bExample Corp\b"]
    settings.rules["sources"]["fincen"]["enabled"] = False
    engine = RulesEngine(settings)
    assert engine.classify(article("bis_news", "China sanctions")).match_tracks == [C]
    assert engine.classify(article("bis_news", "EXAMPLE Corp sanctions")).match_tracks == [A, C]
    assert not engine.classify(article("fincen_press", "FinCEN Alert on sanctions")).matched


def test_hard_wraps_in_bill_and_pdf_do_not_split_terms_or_change_original(engine):
    bill = article("govinfo_bills", "PRC measures", "New Export\n   Controls.",
                   legislative_stage="COMMITTEE_REPORTED")
    assert "sanctions:Export Controls" in engine.classify(bill).matched_rules
    assert bill.content_text == "New Export\n   Controls."
    entry = article("fincen_advisories", "Report", "New Trading with the Enemy\nAct guidance.")
    assert engine.classify(entry).match_tracks == [B]
