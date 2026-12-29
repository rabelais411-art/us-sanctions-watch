"""v2.5 分源筛选、FinCEN 误报与模型否决来源。"""

import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from sanctions_watch.classifier import LLMReviewer, RulesEngine
from sanctions_watch.config import load_config
from sanctions_watch.models import Article


@pytest.fixture(scope="module")
def engine():
    return RulesEngine(load_config(environ={}))


def story(source, title, body="", **kwargs):
    return Article(source, title, "https://example.org/news", "2026-12-29", body, **kwargs)


@pytest.mark.parametrize("agency,source,action", [
    ("WHITEHOUSE", "whitehouse_rss", "IEEPA"),
    ("WHITEHOUSE", "whitehouse_rss", "International Emergency Economic Powers Act"),
    ("WHITEHOUSE", "whitehouse_rss", "Continuation of the National Emergency With Respect to Iran"),
    ("WHITEHOUSE", "whitehouse_rss", "National emergency with respect to the situation in Ukraine"),
    ("WHITEHOUSE", "whitehouse_rss", "National emergency over a threat originating outside the United States"),
    ("WHITEHOUSE", "whitehouse_rss", "E.O. 14105"),
    ("WHITEHOUSE", "whitehouse_rss", "Executive Order 14117"),
    ("WHITEHOUSE", "whitehouse_rss", "Bulk sensitive personal data of Americans"),
    ("WHITEHOUSE", "whitehouse_rss", "Export controls on advanced computers"),
    ("DOJ", "doj_news", "Sanctions evasion"),
    ("DOJ", "doj_news", "Violation of the IEEPA"),
    ("DOJ", "doj_news", "Export Control Reform Act"),
    ("DOJ", "doj_news", "ECRA"),
    ("DOJ", "doj_news", "AECA"),
    ("DOJ", "doj_news", "ITAR"),
    ("DOJ", "doj_news", "Disruptive Technology Strike Force"),
    ("DOJ", "doj_news", "Scheme to smuggle controlled AI chips to Russia"),
    ("DOJ", "doj_news", "Unlawful export of military-grade technology"),
    ("DOJ", "doj_news", "Military equipment smuggled abroad"),
    ("DOJ", "doj_news", "Forfeiture of Iranian oil tanker"),
    ("DOJ", "doj_news", "Iranian oil forfeiture"),
    ("DOJ", "doj_news", "IRGC assets seized"),
    ("DOJ", "doj_news", "E.O. 14117"),
    ("DOJ", "doj_news", "Countries of concern and bulk sensitive personal data"),
    ("FCC", "federal_register", "Additions to the Covered List"),
    ("FCC", "federal_register", "Secure and Trusted Communications Networks Act"),
    ("FCC", "federal_register", "Section 214 revocation on national security grounds"),
    ("FCC", "federal_register", "FCC bans Chinese carriers under § 214"),
])
def test_official_action_gates_apply_to_feeds_and_register(engine, agency, source, action):
    for channel in {source, "federal_register"}:
        item = story(channel, "Order", action, agency_group=agency)
        result = engine.classify(item)
        assert result.high_confidence and not result.gray_zone
        assert "GLOBAL_SANCTIONS_CONTROL" in result.match_tracks


@pytest.mark.parametrize("agency,source,title", [
    ("WHITEHOUSE", "whitehouse_rss", "National emergency following a hurricane"),
    ("WHITEHOUSE", "whitehouse_rss", "National Emergency With Respect to Wildfires in California"),
    ("WHITEHOUSE", "whitehouse_rss", "National Emergency With Respect to the COVID-19 Outbreak"),
    ("WHITEHOUSE", "whitehouse_rss", "Fact sheet on domestic procurement"),
    ("WHITEHOUSE", "whitehouse_rss", "Meeting with the Chinese Ambassador"),
    ("DOJ", "doj_news", "China-based company pays a civil penalty for consumer fraud"),
    ("DOJ", "doj_news", "FARA indictment in Russia"),
    ("DOJ", "doj_news", "Forfeiture of assets from drug smuggling"),
    ("DOJ", "doj_news", "Chinese semiconductor factory opens"),
    ("FCC", "federal_register", "Sanctions for interference with broadcasts"),
    ("FCC", "federal_register", "Section 214 application from a Chinese carrier"),
    ("FCC", "federal_register", "Section 214 revocation for non-payment"),
    ("FCC", "federal_register", "China and national security restrictions on equipment"),
])
def test_official_routine_notices_do_not_leak_through_general_routes(engine, agency, source, title):
    for channel in {source, "federal_register"}:
        assert not engine.classify(story(channel, title, agency_group=agency)).matched


def test_white_house_combined_china_and_supporting_signal(engine):
    item = story("whitehouse_rss", "Restrictions on investment", "Transactions in China")
    assert "CHINA_SANCTIONS" in engine.classify(item).match_tracks


@pytest.mark.parametrize("source", ["wikiran", "kharon_rss"])
def test_open_investigation_gate_is_high_confidence_but_vetoable(engine, source):
    for headline in ("China and the economy", "US chip export controls on China", "Iran sanctions"):
        assert not engine.classify(story(source, headline)).matched
    for headline in ("ICBC finances sanctioned counterparties", "Hong Kong firms evade export bans",
                     "Chinese shipping network evades sanctions"):
        decision = engine.classify(story(source, headline))
        assert decision.match_tracks == ["CHINA_SANCTIONS"]
        assert decision.high_confidence and not decision.gray_zone


@pytest.mark.parametrize("domestic", [
    "Identity-related suspicious activity", "Check fraud", "Mail theft",
    "Elder financial exploitation", "Healthcare fraud", "Human trafficking",
    "Human smuggling", "Child sexual exploitation",
])
def test_domestic_fincen_notices_reject_generic_context_but_keep_real_actions(engine, domestic):
    item = story("fincen_press", "Financial Trend Analysis", domestic + " and procurement fraud")
    assert not engine.classify(item).matched
    item.content_text += " linked to sanctions evasion through banks."
    assert "GLOBAL_SANCTIONS_GUIDANCE" in engine.classify(item).match_tracks


def test_domestic_fincen_headline_ignores_buried_pdf_appendix_mention_and_routine_fr_paperwork(engine):
    buried = story(
        "fincen_press",
        "Treasury Press Release: FinCEN Analysis Reveals $319 Billion Linked to Identity-Related Suspicious Activity",
        ("Fraud and BSA identity statistics. " * 200)
        + " Appendix 2: such as when conducting OFAC sanctions screening.",
    )
    assert not engine.classify(buried).matched
    real_lead = story(
        "fincen_press",
        "FinCEN Analysis on Identity-Related Suspicious Activity Tied to OFAC Sanctions Evasion",
        "Executive summary covers OFAC sanctions evasion networks.",
    )
    assert "GLOBAL_SANCTIONS_CONTROL" in engine.classify(real_lead).match_tracks
    fcc_pra = story(
        "federal_register",
        "Information Collection Being Reviewed by the Federal Communications Commission",
        "Covered List paperwork burden renewal.",
        agency_group="FCC",
    )
    assert not engine.classify(fcc_pra).matched
    doj_tunney = story(
        "federal_register",
        "United States et al. v. Example Corp.; Proposed Final Judgment and Competitive Impact Statement",
        "Contempt of court may result in sanctions.",
        agency_group="DOJ",
    )
    assert not engine.classify(doj_tunney).matched


@pytest.mark.parametrize("evasion", [
    "tax evasion", "tax evasion networks", "domestic check fraud and evasion networks",
    "evading reporting requirements", "circumventing KYC",
])
def test_bare_evasion_neither_fincen_control_nor_guidance_context(engine, evasion):
    for source in ("fincen_press", "fincen_advisories", "fincen_enforcement", "treasury_press"):
        assert not engine.classify(story(source, "Alert", evasion)).matched


@pytest.mark.parametrize("signal", [
    "customs evasion", "tariff evasion", "embargo evasion", "export control evasion",
    "evading U.S. sanctions", "evaded international export controls", "evades economic embargoes",
])
def test_relevant_control_evasion_still_qualifies_for_guidance(engine, signal):
    item = story("fincen_press", "Financial Trend Analysis", signal)
    assert "GLOBAL_SANCTIONS_GUIDANCE" in engine.classify(item).match_tracks


def test_fincen_mission_excluded_from_search_only(engine):
    mission = ("FinCEN is a bureau of the U.S. Department of the Treasury. "
               "It combats terrorist financing and proliferation.")
    body = "BSA statistics.\n\n" + mission
    item = story("federal_register", "Advisory", body, agency_group="FINCEN",
                 source_metadata={"abstract": mission})
    assert not engine.classify(item).matched
    assert item.content_text == body and item.source_metadata["abstract"] == mission
    item.content_text = "Terrorist financing risks.\n" + body
    assert engine.classify(item).match_tracks == ["GLOBAL_SANCTIONS_GUIDANCE"]


def test_parallel_review_records_only_valid_effective_vetoes():
    settings = load_config(environ={"LLM_API_BASE": "https://example.org/v1", "LLM_MODEL": "test",
                                    "LLM_API_KEY": "fixture"})
    settings.rules["llm_review"]["max_retries"] = 0
    drop = dict(decision="drop", match_tracks=[], title_zh="", reason_zh="无关", summary_zh="",
                translation_zh="", is_china_related=False, china_focus_zh="")

    def respond(request):
        system, user = json.loads(request.content)["messages"]
        assert all(word in system["content"] for word in ("kharon_rss", "Section 311", "BSA", "身份欺诈"))
        title = json.loads(user["content"])["title"]
        if "timeout" in title:
            raise httpx.ReadTimeout("offline")
        if "denied" in title:
            return httpx.Response(403)
        content = "{}" if "invalid" in title else json.dumps(drop)
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    rows = [story(source, "ZTE sanctions " + label, native_id=label)
            for source, label in (("whitehouse_rss", "a"), ("doj_news", "b"), ("kharon_rss", "c"),
                                  ("ft_rss", "d"), ("ft_rss", "timeout"), ("ft_rss", "denied"),
                                  ("nyt_rss", "invalid"), ("ofac_recent", "protected"))]
    with httpx.Client(transport=httpx.MockTransport(respond)) as client, ThreadPoolExecutor(4) as pool:
        reviewer = LLMReviewer(settings, client=client)
        decisions = list(pool.map(reviewer.review, rows))
    assert all(set(d) == set(drop) for d in decisions)
    assert [d["decision"] for d in decisions] == ["drop"] * 7 + ["keep"]
    assert reviewer.llm_vetoed_ids == {row.id for row in rows[:4]}
    assert reviewer.failed_calls == 3
