import re

import pytest
from bs4 import BeautifulSoup

from sanctions_watch import pipeline
from sanctions_watch.classifier import LLMReviewer
from sanctions_watch.config import load_config
from sanctions_watch.models import Article, RuleResult
from sanctions_watch.notifiers.dingtalk_cards import build_article_payload
from sanctions_watch.notifiers.email_smtp import _bodies
from sanctions_watch.publisher import FeedBuilder
from sanctions_watch.text_format import (
    clean_english_punctuation_in_zh, clean_reason_zh, format_chinese_paragraphs,
    format_english_paragraphs, strip_invisible,
)


@pytest.mark.parametrize("raw,expected", [
    ("公告新增制裁对象，符合GLOBAL_SANCTIONS_CONTROL轨道。", "公告新增制裁对象。"),
    ("涉及中国企业，故保留CHINA_SANCTIONS与GLOBAL_SANCTIONS_CONTROL两轨。", "涉及中国企业。"),
    ("属于全球制裁控制及指引轨道；材料未涉及中国主体，故不保留涉华轨道。",
     "属于全球制裁控制及指引范畴；材料未涉及中国主体，不涉华。"),
    ("被制裁人均为俄籍，故不涉华，不保留CHINA_SANCTIONS。", "被制裁人均为俄籍，故不涉华。"),
    ("不涉华，故不保留涉华轨道。", "不涉华。"),
    ("公告列出受限实体；因此不保留 CHINA_SANCTIONS 候选轨道", "公告列出受限实体；不涉华。"),
    ("新增对华出口限制，两条候选轨道均适用。", "新增对华出口限制。"),
    ("解释制裁豁免，与候选轨道GLOBAL_SANCTIONS_GUIDANCE匹配。", "解释制裁豁免。"),
    ("明确许可条件，与轨道匹配。", "明确许可条件。"),
    ("涉及中国银行，予以保留候选轨道 CHINA_SANCTIONS。", "涉及中国银行。"),
    ("公布合规要求，遂归入全球制裁指引轨道；不涉华。", "公布合规要求；不涉华。"),
    ("香港公司遭处罚，所以纳入涉华轨道。", "香港公司遭处罚。"),
    ("更新实体清单，匹配三条候选轨道。", "更新实体清单。"),
    ("调整对华禁令，应适用两轨。", "调整对华禁令。"),
    ("发布合规指引，符合GLOBAL_SANCTIONS_GUIDANCE，；；涵盖许可申请，；。", "发布合规指引；涵盖许可申请。"),
    ("保留CHINA_SANCTIONS、GLOBAL_SANCTIONS_CONTROL及GLOBAL_SANCTIONS_GUIDANCE三轨。",
     "符合制裁与出口管制监测收录范围。"),
    ("，CHINA_SANCTIONS；涉华企业被列名，轨道。", "涉华企业被列名。"),
    ("涉及对华出口，符合CHINA_SANCTIONS、GLOBAL_SANCTIONS_CONTROL两个轨道。", "涉及对华出口。"),
    ("涉华，保留CHINA_SANCTIONS并匹配GLOBAL_SANCTIONS_CONTROL。", "涉华。"),
])
def test_reason_keeps_facts_and_china_conclusion(raw, expected):
    result = clean_reason_zh(raw)
    assert result == expected
    assert not re.search(r"轨道|两轨|三轨|CHINA_SANCTIONS|GLOBAL_SANCTIONS_(CONTROL|GUIDANCE)", result)
    assert clean_reason_zh(result) == result


def test_substantive_orbit_reference():
    assert clean_reason_zh("涉及受控卫星轨道参数，适用候选轨道。") == "涉及受控卫星轨道参数。"


def test_system_reasons_and_empty_text():
    for reason in ("", "未取得有效复核结果，按高置信度规则放行。", "未命中筛选规则", "保留受保护来源的高置信度规则命中。"):
        assert clean_reason_zh(" " + reason + "\n") == reason
    assert strip_invisible("\ufeffA\u200b\u200c\r\nB\u200d\rC\u00ad") == "A\nB\nC"
    assert format_english_paragraphs("\u200b \r\n") == format_chinese_paragraphs("\ufeff") == []


COMPANY = "长鑫（ChangXin Memory Technologies, Inc.，CXMT）"
CLEAN = "长鑫（ChangXin Memory Technologies, Inc., CXMT）"


def test_only_english_commas_change():
    normal = "OFAC，BIS发布公告，涉及A，B两项及（甲，乙），Inc.，后接中文。"
    assert clean_english_punctuation_in_zh(normal) == normal
    assert clean_english_punctuation_in_zh(COMPANY + "(A，B，2，U.S.，C)") == CLEAN + "(A, B, 2, U.S., C)"
    for suffix in ("Inc.", "Ltd.", "Corp.", "Co.", "LLC", "L.P.", "S.A."):
        assert clean_english_punctuation_in_zh(f"Acme {suffix}，USA") == f"Acme {suffix}, USA"
    assert format_chinese_paragraphs(COMPANY + "\r\n第二行\n\n第三段。\n</div>") == [
        CLEAN, "第二行", "第三段。\n</div>"]


def test_wrapped_pdf_and_register_lines():
    first = "The Department of the Treasury announces the following restrictions covering"
    text = ("AGENCY: Office of the Under Secretary of Defense (Acquisition and Sustainment),\n"
            "Department of Defense.\n"
            "ACTION: Notice of removal of a Company from the Section 1260H List of Chinese\n"
            "military companies operating in the United States.\n"
            "SUPPLEMENTARY INFORMATION: Section 1260H of the William M. (Mac)\n"
            "Thornberry National Defense Authorization Act for Fiscal Year 2021.\n"
            "SUMMARY: The U.S. Department of the Treasury’s Office of Foreign Assets Control\n"
            "(OFAC) is publishing the names of persons.\n\n"
            + first + "\nRussian entities and the\nUnited States persons who deal\nwith them.\n \n"
            "Contact the office or\nhttps://ofac.treasury.gov/\u200bcontact-ofac.")
    assert format_english_paragraphs(text) == [
        "AGENCY: Office of the Under Secretary of Defense (Acquisition and Sustainment), Department of Defense.",
        "ACTION: Notice of removal of a Company from the Section 1260H List of Chinese military companies operating in the United States.",
        "SUPPLEMENTARY INFORMATION: Section 1260H of the William M. (Mac) Thornberry National Defense Authorization Act for Fiscal Year 2021.",
        "SUMMARY: The U.S. Department of the Treasury’s Office of Foreign Assets Control (OFAC) is publishing the names of persons.",
        first + " Russian entities and the United States persons who deal with them.",
        "Contact the office or https://ofac.treasury.gov/contact-ofac.",
    ]


def test_legislation_boundaries_stop_wrapping_on_both_sides():
    for line in ("____", "----", "<DOC>", "[FR Doc. 123]", "(printed page 21)", "BILLING CODE 123",
                 "RIN 123", "31 CFR Part 1", "•", "22", "GENERAL PROVISIONS"):
        assert format_english_paragraphs(f"Subject to\n{line}\nmore text") == ["Subject to", line, "more text"]
    for line in ("Authority: Statute.", "1. First item.", "A. Second item.", "(a) Third item.",
                 "SEC. 2. Title.", "SECTION 3 Title."):
        assert format_english_paragraphs(f"Subject to\n{line}\nNext paragraph.") == [
            "Subject to", line, "Next paragraph."]
    assert format_english_paragraphs("1. First item covering\nadditional entities.\n2. Second item.") == [
        "1. First item covering additional entities.", "2. Second item."]
    assert format_english_paragraphs("One\n\nlowercase\nsecond line") == ["One", "lowercase second line"]


def _article(source="ofac_recent", **kwargs):
    return Article(source, "New sanctions (OFAC) [official]", "https://example.gov/notice",
                   "2026-12-27T03:00:00Z", match_tracks=["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"],
                   is_china_related=True, china_focus_zh=COMPANY, ai_summary_zh="\u200b" + COMPANY,
                   ai_reason_zh="对华出口管制，故保留CHINA_SANCTIONS与GLOBAL_SANCTIONS_CONTROL两轨。",
                   **kwargs)


def test_public_pages_format_only_for_display(tmp_path):
    article = _article(content_text="Official English\n\nA line of\nEnglish text.\n\n<svg onload=alert(1)>",
                       ai_translation_zh=COMPANY + "\n第二段。\n\n第三段。")
    feed = FeedBuilder(tmp_path)
    feed.publish([article])
    index = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    page = BeautifulSoup((tmp_path / article.web_archive_path).read_text("utf-8"), "html.parser")
    assert "全部分类" in index.text and "全部轨道" not in index.text
    assert index.select_one('fieldset[aria-label="分类筛选"] input#track-all[name="track"]')
    for doc in (index, page):
        style = doc.style.string
        body = re.search(r"\bbody\{([^}]*)\}", style)[1]
        assert "word-break:normal" in body and "overflow-wrap:break-word" in body
        assert "overflow-wrap:anywhere" not in body and "hyphens:none" in style
        assert doc.select_one(".focus p").text == CLEAN and doc.text.count(CLEAN) >= 2
    assert index.select_one("details p").text == CLEAN
    assert "对华出口管制。" in page.text and "CHINA_SANCTIONS" not in page.text
    assert [p.text for p in page.select(".translation p")] == [CLEAN, "第二段。", "第三段。"]
    assert [p.text for p in page.select(".body p")] == ["Official English", "A line of English text.",
                                                        "<svg onload=alert(1)>"]
    assert not page.select("svg") and feed.load_article(article.id).to_dict() == article.to_dict()


@pytest.mark.parametrize("source,stage", [("ofac_recent", ""), ("govinfo_bills", "PASSED_HOUSE")])
def test_card_metadata_parentheses_and_excerpt(source, stage):
    article = _article(source, legislative_stage=stage, content_text="Original [text] (OFAC) and\nother agencies.")
    text = build_article_payload(article, card_mode="full")["actionCard"]["text"]
    expected = f"**{article.agency_label}** · 2026-12-27 11:00 (北京时间)"
    if stage:
        expected += " · **【立法环节：众议院通过】**"
    header_lines = [line for line in text.split("\n\n---")[0].splitlines() if line.strip()]
    assert header_lines[-2] == expected
    assert header_lines[-1].startswith("来源：") and "(example.gov)" in header_lines[-1]
    assert r"(OFAC) \[official\]" in text and r"\(OFAC\)" not in text
    assert CLEAN in text and r"Original \[text\] (OFAC) and other agencies." in text


def test_mail_reason_and_wrapping():
    plain, html = _bodies(_article(), "Text", False)
    assert all("对华出口管制。" in body and "CHINA_SANCTIONS" not in body for body in (plain, html))
    assert "word-break:normal;overflow-wrap:break-word" in html


def test_keep_review_normalizes_decision_and_article(monkeypatch):
    article = _article()
    reviewer = LLMReviewer(load_config(environ={}))
    rules = RuleResult(article.match_tracks, [], True, False)
    monkeypatch.setattr(reviewer, "_decide", lambda *_: dict(
        decision="keep", match_tracks=article.match_tracks.copy(), is_china_related=True,
        title_zh="公告", reason_zh=article.ai_reason_zh, china_focus_zh=COMPANY,
        summary_zh=COMPANY, translation_zh="\u200b" + COMPANY))
    decision = reviewer.review(article, rules)
    assert decision["reason_zh"] == article.ai_reason_zh == "对华出口管制。"
    assert decision["translation_zh"] == article.ai_translation_zh == CLEAN
    assert article.china_focus_zh == article.ai_summary_zh == CLEAN


def test_promotion_cleans_retained_fields_and_preserves_existing_translation():
    item = _article(ai_translation_zh="已有译文")
    reviewed = _article(ai_translation_zh="\u200b")
    reviewed.ai_summary_zh = "另一份导读"
    reviewed.ai_reason_zh = "新增限制，符合GLOBAL_SANCTIONS_CONTROL轨道。"
    assert pipeline._backfill_review(item, reviewed, {"decision": "keep"}, promotion=True)
    assert item.ai_summary_zh == item.china_focus_zh == CLEAN
    assert item.ai_reason_zh == "新增限制。" and item.ai_translation_zh == "已有译文"
    assert not pipeline._backfill_review(item, reviewed, {"decision": "keep"}, promotion=True)


@pytest.mark.parametrize("boilerplate", ["", "Document Headings\nSee the Document Drafting Handbook for more details.\n"])
def test_offline_repair_counts_once_and_rebuilds_page(tmp_path, monkeypatch, boilerplate):
    settings = load_config(environ={})
    assert not settings.llm_api_key
    monkeypatch.setattr(pipeline, "default_client", lambda: pytest.fail("unexpected network request"))
    paths = dict(feed_dir=tmp_path / "feed", state_dir=tmp_path / "data")
    feed = FeedBuilder(paths["feed_dir"])
    original = "OFAC imposes sanctions on a Chinese company and\nblocks its property."
    article = _article("federal_register", agency_group="OFAC", content_text=boilerplate + original,
                       ai_translation_zh=COMPANY + "\u200b")
    feed.publish([article])
    page = paths["feed_dir"] / article.web_archive_path
    page.write_text("旧页面", encoding="utf-8")
    result = pipeline.repair_feed(settings, **paths)
    assert (result.repaired, result.translated, result.removed) == (1, 0, 0)
    saved = feed.load_article(article.id)
    assert saved.ai_reason_zh == "对华出口管制。" and saved.content_text == original
    assert saved.china_focus_zh == saved.ai_summary_zh == saved.ai_translation_zh == CLEAN
    html = page.read_text("utf-8")
    assert "对华出口管制。" in html and "轨道" not in html and "and blocks" in html
    assert pipeline.repair_feed(settings, **paths).repaired == 0
