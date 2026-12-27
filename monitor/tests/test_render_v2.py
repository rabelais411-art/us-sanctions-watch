"""Cross-channel v2 presentation, byte limits and schema-1 retries."""

import json

import pytest
from bs4 import BeautifulSoup

from sanctions_watch.models import Article
from sanctions_watch.notifiers import DingTalkNotifier, EmailSMTPNotifier, FeishuNotifier
from sanctions_watch.notifiers.dingtalk import _message
from sanctions_watch.publisher import FeedBuilder
from sanctions_watch.publisher.feed_builder import write_json_atomic

BASE = "https://pages.test/watch/"


@pytest.fixture
def bill():
    return Article(
        "govinfo_bills", "Export Controls Act", "https://example.gov/bill/42", "2026-12-26",
        content_text="Section 1. Restrict exports to Shanghai Sample Co.",
        source_metadata={"bill_id": "119-hr-42"}, native_id="119-hr-42:PASSED_HOUSE",
        legislative_stage="PASSED_HOUSE", is_china_related=True,
        match_tracks=["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"],
        ai_title_zh="出口管制法案", ai_summary_zh="该法案规定出口限制。",
        china_focus_zh="第一条限制向上海示例公司 Shanghai Sample Co. 出口。",
        ai_translation_zh="第一条　限制向上海示例公司出口。",
    )


def _render(article, path):
    bot = DingTalkNotifier(environ={}, base_web_url=BASE)
    markdown = _message(article, bot.links(article))["markdown"]
    card = FeishuNotifier(environ={}, base_web_url=BASE)._card(article)
    mail = EmailSMTPNotifier(environ={"SMTP_USER": "sample@example.test"})._message(article)
    FeedBuilder(path, BASE).publish([article])
    page = BeautifulSoup((path / article.web_archive_path).read_text("utf-8"), "html.parser")
    index = BeautifulSoup((path / "index.html").read_text("utf-8"), "html.parser")
    email_html = BeautifulSoup(mail.get_body(("html",)).get_content(), "html.parser")
    return (
        (markdown["title"], markdown["text"]),
        (card["header"]["title"]["content"], "\n".join(
            block["text"]["content"] for block in card["elements"] if block["tag"] == "div"
        )),
        (str(mail["Subject"]), mail.get_body(("plain",)).get_content()),
        (email_html.h2.get_text(), email_html.get_text()),
        (page.h1.get_text(), page.article.get_text()),
        (index.select_one("li a").get_text(), index.li.get_text()),
    )


@pytest.mark.parametrize("update,status", [(False, "立法环节"), (True, "立法推进")])
def test_all_channels_have_bilingual_title_focus_and_stage(tmp_path, bill, update, status):
    bill.is_stage_update = update
    stage = f"【{status}：众议院通过】"
    rendered = _render(bill, tmp_path)
    for title, body in rendered:
        assert title.startswith("🔴【涉华】" + stage) and bill.ai_title_zh in title
        assert stage in body and bill.title in body
        assert "涉华焦点" in body and "全球制裁·管制" in body
        assert body.index("涉华专项标注") < body.index(bill.china_focus_zh) < body.index("中文导读")
        assert bill.ai_summary_zh in body
    for _, body in rendered[:-1]:
        assert body.index(bill.ai_translation_zh) < body.index(bill.content_text)
    assert bill.ai_translation_zh not in rendered[-1][1]
    assert FeedBuilder(tmp_path).load_article(bill.id).to_dict() == bill.to_dict()


@pytest.mark.parametrize("tracks,prefix", [
    (["GLOBAL_SANCTIONS_CONTROL"], "🌐【全球制裁·管制】"),
    (["GLOBAL_SANCTIONS_GUIDANCE"], "📌【合规提示】"),
    (["GLOBAL_SANCTIONS_CONTROL", "GLOBAL_SANCTIONS_GUIDANCE"], "🌐【全球制裁·管制】"),
])
def test_global_and_guidance_have_distinct_headers_and_no_focus(tmp_path, tracks, prefix):
    article = Article("ofac_recent", "Notice", "https://example.gov/notice", "2026-12-25",
                      match_tracks=tracks, china_focus_zh="不应展示")
    for title, body in _render(article, tmp_path):
        assert title.startswith(prefix) and article.title in title
        assert all(label not in body for label in ("不应展示", "涉华专项标注", "立法环节", "立法推进"))


def test_focus_cannot_inject_html_or_markdown(tmp_path, bill):
    bill.china_focus_zh = "<script>alert(1)</script> [链接](https://bad.test)"
    rendered = _render(bill, tmp_path)
    assert r"\<script\>" in rendered[0][1] and r"\[链接\]" in rendered[0][1]
    for _, body in rendered[1:]:
        assert bill.china_focus_zh in body


@pytest.mark.parametrize("extra_focus", [0, 12000])
def test_dingtalk_preserves_stage_full_excerpt_and_links_under_pressure(bill, extra_focus):
    bill.is_stage_update = True
    bill.content_text += "A" * 500
    bill.ai_translation_zh += '📜"\\' * 9000 + "译文末尾"
    bill.ai_summary_zh += "导读" * 6000
    bill.china_focus_zh += "说明" * extra_focus
    bot = DingTalkNotifier(environ={}, base_web_url=BASE)
    payload = _message(bill, bot.links(bill))
    assert len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= 16_000
    body = payload["markdown"]["text"]
    assert "译文末尾" not in body and "译文较长" in body
    assert "涉华专项标注" in body and bill.china_focus_zh[:40] in body
    assert body.count("【立法推进：众议院通过】") == 2
    assert bill.content_excerpt in body
    assert f"]({bill.url})" in body and f"]({BASE}{bill.web_archive_path})" in body


def test_schema_one_archive_and_index_without_v2_fields(tmp_path):
    article = Article("ofac_recent", "China Notice", "https://example.gov/notice", "2026-12-25",
                      match_tracks=["CHINA_SANCTIONS"])
    builder = FeedBuilder(tmp_path)
    index = builder.publish([article])
    archive = article.to_dict()
    for key in ("is_china_related", "china_focus_zh", "legislative_stage",
                "legislative_stage_label", "is_stage_update"):
        archive.pop(key)
        index["items"][0].pop(key)
    write_json_atomic(tmp_path / article.article_path, archive)
    write_json_atomic(tmp_path / "index.json", index)
    restored = builder.load_article(article.id)
    assert restored.is_china_related and not restored.is_stage_update
    assert restored.legislative_stage == restored.legislative_stage_label == restored.china_focus_zh == ""
    assert builder.publish([]) == index
    assert "🔴【涉华】" in (tmp_path / "index.html").read_text("utf-8")
