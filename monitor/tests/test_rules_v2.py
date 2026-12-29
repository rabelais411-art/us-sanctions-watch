"""分源覆盖、例行通告排除和长文涉华取证。"""

import pytest

from sanctions_watch.classifier.rules_engine import RulesEngine, extract_china_excerpts
from sanctions_watch.config import load_config
from sanctions_watch.models import LEGISLATIVE_STAGES, Article


CHINA = "CHINA_SANCTIONS"
CONTROL = "GLOBAL_SANCTIONS_CONTROL"
GUIDANCE = "GLOBAL_SANCTIONS_GUIDANCE"


@pytest.fixture(scope="module")
def engine():
    cfg = load_config(environ={})
    cfg.rules["sources"]["bis_news"]["enabled"] = True
    return RulesEngine(cfg)


def entry(source, title, text="", **kwargs):
    return Article(source, title, "https://example.gov/item", "2026-12-27", text, **kwargs)


@pytest.mark.parametrize("source,agency,title,tracks", [
    ("ofac_recent", None, "List removals", [CONTROL]),
    ("ofac_recent", None, "Venezuela GL 41", [CONTROL, GUIDANCE]),
    ("federal_register", "OFAC", "Notice of updates", [CONTROL]),
    ("federal_register", "OFAC", "FAQ concerning Hong Kong", [CHINA, CONTROL, GUIDANCE]),
    ("treasury_press", None, "Sanctions against a Russian bank", [CONTROL]),
    ("treasury_press", None, "Export control measures on Iran", [CONTROL]),
    ("bis_news", None, "Bureau announces compliance conference", [CONTROL]),
    ("bis_news", None, "Civil penalty for EAR violations in Europe", [CONTROL]),
    ("federal_register", "COMMERCE", "Administrative review affecting ICTS", [CONTROL]),
    ("federal_register", "COMMERCE", "Outbound investment restrictions", [CONTROL]),
    ("federal_register", "COMMERCE", "EAR technical amendments", [CONTROL]),
    ("dod_rss", None, "Procurement prohibition for overseas suppliers", [CONTROL]),
    ("federal_register", "DOD", "Ban on defense procurement", [CONTROL]),
    ("federal_register", "DOD", "Section 1260H list", [CHINA, CONTROL]),
    ("dod_rss", None, "New sanctions on military companies in Russia", [CONTROL]),
])
def test_agency_controls(engine, source, agency, title, tracks):
    item = entry(source, title, agency_group=agency)
    result = engine.classify(item)
    assert result.match_tracks == item.match_tracks == tracks
    assert result.high_confidence and not result.gray_zone
    assert item.is_china_related == (CHINA in tracks)


@pytest.mark.parametrize("metadata", [
    {"primary_slug": "industry-and-security-bureau"},
    {"agencies": ["commerce-department", {"slug": "industry-and-security-bureau"}]},
])
def test_bis_and_ita_are_distinct_within_commerce(engine, metadata):
    item = entry("federal_register", "Administrative Review", agency_group="COMMERCE",
                 source_metadata=metadata)
    assert engine.classify(item).match_tracks == [CONTROL]
    item.source_metadata = {"agencies": ["commerce-department", "international-trade-administration"]}
    assert not engine.classify(item).matched


@pytest.mark.parametrize("kind,notice", [
    ("fincen_advisories", "FBAR extended filing date"),
    ("fincen_advisories", "BOI"),
    ("fincen_advisories", "FBAR annual filing deadline extension"),
    ("fincen_press", "Beneficial ownership information reporting and FinCEN IDs"),
    ("fincen_press", "BSA expectations regarding marijuana-related businesses"),
    ("fincen_press", "Real Estate Geographic Targeting Orders"),
    ("fincen_enforcement", "Whistleblower awards"),
    ("federal_register", "Hemp-related business accounts"),
    ("federal_register", "Geographic Targeting Orders\nfor residential real estate"),
])
def test_fincen_domestic_notice_beats_guidance_label(engine, kind, notice):
    item = entry(kind, "FinCEN Guidance", notice + " in the fine china market", agency_group="FINCEN")
    assert not engine.classify(item).matched
    assert not item.is_china_related and not item.matched_rules


@pytest.mark.parametrize("signal,tracks", [
    ("Section 311", [CONTROL, GUIDANCE]),
    ("Sanctions", [CONTROL, GUIDANCE]),
    ("Export controls", [CONTROL, GUIDANCE]),
    ("Sanctions evasion networks", [CONTROL, GUIDANCE]),
    ("SHENZHEN TRADING LTD.", [CHINA, GUIDANCE]),
    ("PRC bank evading sanctions", [CHINA, CONTROL, GUIDANCE]),
])
def test_fincen_routine_exceptions_and_guidance_only(engine, signal, tracks):
    item = entry("fincen_press", "Alert about BOI Reporting", signal)
    result = engine.classify(item)
    assert result.match_tracks == tracks and result.high_confidence
    assert item.is_china_related == (CHINA in tracks)


@pytest.mark.parametrize("title", ["Alert", "Advisory", "Guidance", "Financial Trend Analysis"])
def test_fincen_guidance_categories_without_explicit_sanctions_context(engine, title):
    item = entry("federal_register", title, "Fraud against retirees", agency_group="FINCEN")
    assert not engine.classify(item).matched


@pytest.mark.parametrize("title", ["Financial Trend Analysis", "Exceptive Relief", "Advisory"])
@pytest.mark.parametrize("source", ["fincen_press", "fincen_advisories", "fincen_enforcement"])
def test_domestic_sar_is_not_sanctions_context(engine, title, source):
    body = "FinCEN identity fraud SAR filings, AML, anti-money laundering and Bank Secrecy Act."
    assert not engine.classify(entry(source, title, body)).matched


@pytest.mark.parametrize("law", ["IEEPA", "International Emergency Economic Powers Act",
                                 "Trading with the Enemy Act"])
def test_whistleblower_statutes(engine, law):
    item = entry("fincen_press", "FinCEN whistleblower awards", f"Violations of {law}.")
    assert engine.classify(item).match_tracks == [GUIDANCE]
    assert f"context:{law}" in item.matched_rules


@pytest.mark.parametrize("text,expected", [("Committee meeting", []), ("China", [CHINA]),
                                          ("Outbound investment", [CONTROL]), ("Sanctions", [CONTROL])])
def test_investment_office_has_no_automatic_ofac_control(engine, text, expected):
    item = entry("federal_register", "Notice", text, agency_group="OFAC",
                 source_metadata={"primary_slug": "investment-security-office"})
    assert engine.classify(item).match_tracks == expected
    assert "agency:OFAC" not in item.matched_rules


def test_new_domestic_regex_is_applied_from_settings():
    settings = load_config(environ={})
    settings.rules["fincen_domestic_routine_patterns"].append(r"\bannual filing\b")
    item = entry("fincen_advisories", "Alert about annual filing")
    assert not RulesEngine(settings).classify(item).matched


@pytest.mark.parametrize("stage", LEGISLATIVE_STAGES)
def test_congress_requires_a_milestone_and_strong_signal(engine, stage):
    item = entry("congress_api", "An act imposing restrictions on semiconductor sales in China",
                 legislative_stage=stage)
    assert not engine.classify(item).matched
    item.content_text = "Export Controls on Russia."
    assert engine.classify(item).match_tracks == [CHINA, CONTROL]
    item.title = "Foreign policy bill"
    result = engine.classify(item)
    assert result.match_tracks == [CONTROL] and result.high_confidence
    assert not engine.classify(entry("congress_api", "Sanctions on Russia")).matched


def test_excerpt_prioritizes_tail_names_and_preserves_original(engine):
    settings = load_config(environ={})
    body = ("China-related background.\n" * 150 + "Other provisions.\n" * 1200
            + "Shanghai Ocean Trading Co., Ltd., SHANGHAI, China [SDN]\n"
            + "Delta Supplies Ltd., Hong\nKong, listed under section 2.")
    item = entry("govinfo_plaw", "Sanctions Act", body, legislative_stage="SIGNED_INTO_LAW")
    assert engine.classify(item).match_tracks == [CHINA, CONTROL]
    excerpts = extract_china_excerpts(item, settings)
    assert len(excerpts) <= settings.rules["llm_review"]["max_china_excerpt_chars"]
    assert excerpts.count("Shanghai Ocean Trading Co., Ltd.") == 1
    assert "Delta Supplies Ltd., Hong\nKong, listed under section 2." in excerpts
    assert item.content_text == body


def test_excerpt_uses_local_mask_and_configured_budget_on_long_single_line(engine):
    settings = load_config(environ={})
    settings.rules["llm_review"]["max_china_excerpt_chars"] = 86
    body = "Indochina, fine\nchina, china clay and BONE CHINA.\n" + "Other names. " * 800
    item = entry("ofac_recent", "Updates", body)
    assert extract_china_excerpts(item, settings) == ""
    assert engine.classify(item).match_tracks == [CONTROL]
    item.content_text += "SUNRISE LTD., MACAO [SDN]."
    excerpt = extract_china_excerpts(item, settings)
    assert "SUNRISE LTD., MACAO [SDN]." in excerpt and len(excerpt) <= 86
    assert engine.classify(item).match_tracks == [CHINA, CONTROL]
    assert "china:MACAO" in item.matched_rules


def test_excerpt_keeps_entity_name_above_address_without_unrelated_paragraphs():
    settings = load_config(environ={})
    entry_text = "SUNRISE TRADING LTD.\nAddress: 10 Example Street, Shenzhen, China.\n[SDN]"
    item = entry("ofac_recent", "Changes", f"Imports of fine china.\n\n{entry_text}\n\nOther changes.")
    assert extract_china_excerpts(item, settings) == entry_text


def test_terminal_standard_signal_survives_dense_precise_hits():
    settings = load_config(environ={})
    settings.rules["llm_review"]["max_china_excerpt_chars"] = 1050
    body = "Other names. " * 500 + "PRC-based supplier. " * 300 + "Other. " * 100 + "Final Firm, China."
    result = extract_china_excerpts(entry("ofac_recent", "Updates", body), settings)
    assert "PRC-based supplier" in result and "Final Firm, China." in result
    assert len(result) <= 1050


def test_country_heading_beats_dense_tail_references():
    settings = load_config(environ={})
    body = ("BRAZIL\n" + "Background. " * 500
            + "\nCHINA, PEOPLE S REPUBLIC OF\nAlpha Trading Ltd.\n* * *\n\n"
            + "Beta Controls Ltd., alias Delta, subject to section 744.\nFRANCE\n"
            + "Foreign firm. " * 500 + "\nTAIWAN\n" + "See Hong Kong and China. " * 400
            + "Tail Entity, PRC.")
    result = extract_china_excerpts(entry("ofac_recent", "Updates", body), settings)
    assert result.index("Alpha Trading") < result.index("Beta Controls") < result.index("Tail Entity")
    assert result.count("Beta Controls") == 1
    assert len(result) <= settings.rules["llm_review"]["max_china_excerpt_chars"]


def test_excludes_bis_omb_paperwork_collection_notices():
    engine = RulesEngine(load_config())
    item = Article(
        source="federal_register",
        agency_group="COMMERCE",
        title="Agency Information Collection Activities; Submission to the Office of Management and Budget (OMB) for Review and Approval; Comment Request; License Exceptions",
        url="https://www.federalregister.gov/d/2026-25900",
        published_at="2026-12-14",
        content_text="BIS requests OMB approval under the Paperwork Reduction Act for Export Administration Regulations forms.",
        source_metadata={"primary_slug": "industry-and-security-bureau", "agencies": [{"slug": "industry-and-security-bureau"}]},
    )
    assert not engine.classify(item).matched


def test_excludes_ita_countervailing_duty_even_with_apo_sanction_boilerplate():
    engine = RulesEngine(load_config())
    item = Article(
        source="federal_register",
        agency_group="COMMERCE",
        title="Certain Steel Nails from Socialist Republic of Vietnam: Rescission of Countervailing Duty Administrative Review; 2025",
        url="https://www.federalregister.gov/d/2026-26100",
        published_at="2026-12-23",
        content_text="International Trade Administration rescinds review. Violation of an APO is subject to sanction. Footnote cites China benchmark.",
        source_metadata={"primary_slug": "commerce-department", "agencies": [{"slug": "commerce-department"}, {"slug": "international-trade-administration"}]},
    )
    assert not engine.classify(item).matched


def test_ita_solar_review_2026_26341_keeps_original_text(engine):
    body = (
        "Jinko Solar Technology Sdn. Bhd, LONGi Malaysia Sdn. Bhd, ACME SDN. BHD.\n"
        "Failure to comply with the regulations and terms of an APO is a violation "
        "subject to sanction."
    )
    item = Article(
        source="federal_register",
        agency_group="COMMERCE",
        title="Crystalline Silicon Photovoltaic Cells ... Final Results of Antidumping Duty Administrative Review",
        url="https://www.federalregister.gov/d/2026-26341",
        published_at="2026-12-28",
        content_text=body,
        source_metadata={"agencies": ["commerce-department", "international-trade-administration"]},
    )
    assert not engine.classify(item).matched
    assert item.content_text == body


@pytest.mark.parametrize("measure", [
    "Anti-Dumping", "Countervailing Duties", "Changed Circumstances Review", "New Shipper Review",
])
@pytest.mark.parametrize("clause", [
    "Violations of an administrative protective order (APO) are subject to sanctions.",
    "APO sanctions apply.",
])
def test_ita_review_variants_exclude_apo_penalties(engine, measure, clause):
    # 无贸易救济过滤时，China 和 restrictions 会进入灰区，不能仅靠遮罩通过。
    item = entry("federal_register", measure, f"Restrictions on imports from China. ACME Sdn Bhd. {clause}",
                 agency_group="COMMERCE", source_metadata={"agencies": ["international-trade-administration"]})
    assert not engine.classify(item).matched


@pytest.mark.parametrize("clause", [
    "Failure to comply with the terms of an APO is a violation subject to sanction.",
    "Violations of an administrative protective order are subject to sanctions.",
    "Sanctions for violations of an APO.",
    "APO violations may result in sanctions.",
])
def test_apo_alone_supplies_neither_control_nor_guidance_context(engine, clause):
    # 不含贸易救济词，单独验证强信号和合规提示语境。
    item = entry("federal_register", "Guidance", clause, agency_group="COMMERCE")
    assert not engine.classify(item).matched


@pytest.mark.parametrize("signal", [
    "SDN List", "Specially Designated National", "Specially Designated Nationals", "OFAC", "Sanctions",
])
def test_ita_review_keeps_independent_sanctions_evidence(engine, signal):
    body = f"ACME Sdn. Bhd. APO sanctions apply separately from the {signal} provisions."
    item = entry("federal_register", "Antidumping Review", body, agency_group="COMMERCE",
                 source_metadata={"agencies": ["international-trade-administration"]})
    result = engine.classify(item)
    assert result.match_tracks == [CONTROL]
    assert f"trade_exception:{signal}" in result.matched_rules
    assert f"sanctions:{signal}" in result.matched_rules
    assert "sanctions:sanctions" not in result.matched_rules
    assert item.content_text == body


def test_non_apo_singular_sanction_remains_a_strong_signal(engine):
    item = entry("treasury_press", "New measures", "An economic sanction applies to the bank.")
    assert "sanctions:sanction" in engine.classify(item).matched_rules


def test_ofac_keeps_malaysian_company_name(engine):
    item = entry("ofac_recent", "List updates", "Jinko Solar Technology Sdn. Bhd.")
    result = engine.classify(item)
    assert result.match_tracks == [CONTROL]
    assert "agency:OFAC" in result.matched_rules

