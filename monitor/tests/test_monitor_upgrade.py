"""Offline regression tests for durable identities, rendering, and repair."""

import json
from datetime import datetime, timedelta, timezone
from threading import Barrier, get_ident
from xml.etree import ElementTree as ET

import httpx
import pytest
from bs4 import BeautifulSoup

from sanctions_watch import cli, pipeline
from sanctions_watch.config import load_config
from sanctions_watch.models import AGENCY_LABELS, Article, deduplicate, normalized_title_key, unique_articles
from sanctions_watch.notifiers import build_notifiers
from sanctions_watch.publisher import FeedBuilder, SourceHealthStore, StateStore
from sanctions_watch.publisher.state_store import _legacy_title_key

NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)
BASE = "https://pages.test/watch/"
NS = "{http://www.w3.org/2005/Atom}"


def item(source, path, title, body="Official English text.", **kwargs):
    return Article(source, title, f"https://example.gov/{path}", NOW, body, fetched_at=NOW, **kwargs)


def snapshot(root):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def test_treasury_keys_order_and_legacy_receipts(tmp_path):
    first = item("treasury_press", "a", "Treasury Press Release:  FinCEN: Sanctions", "Twitter")
    second = item("fincen_press", "b", "Press Release: SANCTIONS", "Longer " * 20)
    third = item("ofac_recent", "c", "Sanctions", "Longest " * 30)
    other = item("dod_rss", "d", "Sanctions")
    assert normalized_title_key(first.title) == "sanctions"
    assert list(unique_articles([first, other, second])) == [first, other]
    assert deduplicate([first, other, second, third]) == [second, other]
    store = StateStore(tmp_path)
    store.record(first, now=NOW)
    store.save(now=NOW)
    assert StateStore(tmp_path).find_id(second) == first.id
    second.published_at = "2026-12-28T00:00:00Z"
    assert not store.is_seen(second) and not store.is_seen(other)
    legacy = json.loads(store.path.read_text("utf-8"))
    legacy["seen_ids"][first.id]["title_hash"] = _legacy_title_key(first, "OFAC", "Treasury Press Release: Sanctions")
    store.path.write_text(json.dumps(legacy), encoding="utf-8")
    before = snapshot(tmp_path)
    store = StateStore(tmp_path)
    assert store.record(third) == first.id
    store.save()
    assert snapshot(tmp_path) == before


def test_health_threshold_recovery_partial_selection_and_noop(tmp_path, monkeypatch, caplog):
    settings = load_config(environ={})
    settings.rules["general"]["source_failure_alert_threshold"] = 2
    errors = {}

    def collect(*args, errors_out, **kwargs):
        errors_out.update(errors)
        return []

    monkeypatch.setattr(pipeline, "collect_all", collect)

    def run(source="ofac_recent", dry=False):
        pipeline.run_pipeline(settings, sources=[source], now=NOW, no_notify=True, dry_run=dry,
                              state_dir=tmp_path, feed_dir=tmp_path / "feed")

    run()
    assert not (tmp_path / "health.json").exists()
    errors["ofac_recent"] = "ReadTimeout"
    run(dry=True)
    assert not (tmp_path / "health.json").exists()
    run()
    errors.clear()
    before = snapshot(tmp_path)
    run("bis_news")
    assert snapshot(tmp_path) == before
    errors["ofac_recent"] = "ConnectError"
    run()
    assert SourceHealthStore(tmp_path).failures == {
        "ofac_recent": {"consecutive_failures": 2, "last_error": "ConnectError"}}
    assert "连续失败 2" in caplog.text and "ConnectError" in caplog.text
    errors.clear()
    run()
    assert SourceHealthStore(tmp_path).failures == {}
    before = snapshot(tmp_path)
    run()
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("workers", [1, 2])
def test_parallel_review_order_before_stage_record(tmp_path, monkeypatch, workers):
    settings = load_config(environ={})
    settings.rules["llm_review"]["max_concurrency"] = workers
    rows = [item("govinfo_bills", stage, "Sanctions", legislative_stage=stage,
                 source_metadata={"bill_id": "119-hr-1"}) for stage in ("PASSED_HOUSE", "COMMITTEE_REPORTED")]
    monkeypatch.setattr(pipeline, "collect_all", lambda *args, **kw: rows)
    barrier, threads = Barrier(workers, timeout=5), set()

    def review(self, article, rules):
        threads.add(get_ident())
        barrier.wait()
        return {"decision": "keep"}

    monkeypatch.setattr(pipeline.LLMReviewer, "review", review)
    pipeline.run_pipeline(settings, state_dir=tmp_path, feed_dir=tmp_path / "feed", no_notify=True)
    assert len(threads) == workers
    assert rows[0].is_stage_update and not rows[1].is_stage_update
    assert StateStore(tmp_path).bill_stages["119-hr-1"] == ["COMMITTEE_REPORTED", "PASSED_HOUSE"]


def test_css_atom_email_and_file_stability(tmp_path):
    article = item("ofac_recent", "a", "China & sanctions <script>", "English\x0cbody",
                   match_tracks=["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"],
                   ai_title_zh="中文标题", ai_translation_zh="译文 <img>", ai_summary_zh="导读 & 摘要")
    builder = FeedBuilder(tmp_path, BASE)
    index = builder.publish([article], now=NOW)
    html = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    assert html.select_one('header a[href="feed.xml"]')
    assert len(html.select("input[type=radio][name=track]")) == 4
    assert len(html.select("input[type=radio][name=agency]")) == len(AGENCY_LABELS) + 1
    assert len(html.select("input[checked]")) == 2
    assert html.select_one('li[data-agency=OFAC][data-track-china="1"][data-track-guidance="0"]')
    assert "prefers-color-scheme: dark" in html.style.string and ":has(" in html.style.string
    page = BeautifulSoup((tmp_path / article.web_archive_path).read_text("utf-8"), "html.parser")
    assert len(page.select("input[type=radio][name=read]")) == 3
    assert not page.select("script, img, b, svg")
    assert "#read-zh:checked" in page.style.string and "#read-en:checked" in page.style.string
    feed = ET.parse(tmp_path / "feed.xml").getroot()
    assert feed.tag == NS + "feed" and feed.findtext(NS + "updated") == index["generated_at"]
    entry = feed.find(NS + "entry")
    assert entry.find(NS + "link").attrib["href"] == BASE + article.web_archive_path
    assert entry.findtext(NS + "summary") == "导读 & 摘要"
    before = snapshot(tmp_path)
    builder.publish([], now=NOW + timedelta(days=1))
    assert before == snapshot(tmp_path)
    article.ai_translation_zh = ""
    builder.publish([article])
    page = BeautifulSoup((tmp_path / article.web_archive_path).read_text("utf-8"), "html.parser")
    assert not page.select("input, .translation")
    for base in [BASE, "javascript:evil()", "https://user@example.org", "https://example.gov/?a=b"]:
        email, *_ = build_notifiers(load_config(), base_web_url=base, environ={"SMTP_USER": "a@example.test"})
        message = email._message(article)
        for kind in ("plain", "html"):
            text = message.get_body((kind,)).get_content()
            assert ("查看云端双语全文页" in text) == (base == BASE)
            assert (BASE + article.web_archive_path in text) == (base == BASE)
            assert article.url in text


def test_repair_legacy_stage_filter_rebuild_and_no_notifications(tmp_path, monkeypatch, capsys):
    state, root = tmp_path / "data", tmp_path / "feed"
    store, feed = StateStore(state), FeedBuilder(root, BASE)
    args = ["--repair-feed", "--feed-dir", str(root), "--state-dir", str(state)]
    noise = "Document Headings\nHelp\nSee the Document Drafting Handbook for more details.\n"
    old = item("govinfo_bills", "BILLS-119hr1eh", "Export controls", native_id="BILLS-119hr1eh")
    bill = item("govinfo_bills", "v2", "Export controls", legislative_stage="PASSED_HOUSE",
                source_metadata={"bill_id": "119-hr-1"})
    law = item("govinfo_bills", "BILLS-119hr2es", "Sanctions Act")
    fr = item("federal_register", "fr", "Notice", noise + "Official.", agency_group="OFAC",
              source_metadata={"abstract": noise + "Abstract."})
    short = item("treasury_press", "short", "Treasury Press Release: Sanctions", "Short.")
    long = item("fincen_press", "long", "Sanctions", "Full body " * 30)
    dropped = [old, short, item("govinfo_bills", "BILLS-119hr3ih", "Sanctions proposal"),
               item("fincen_press", "boi", "FinCEN Guidance on BOI reporting"),
               item("federal_register", "ita", "Solar Antidumping Duty Administrative Review",
                    "China. APO sanctions apply.", agency_group="COMMERCE",
                    source_metadata={"agencies": ["international-trade-administration"]})]
    rows = dropped + [bill, law, fr, long]
    feed.publish(rows, now=NOW)
    for row in rows:
        store.record(row, now=NOW)
    store.mark_pushed(old.id, "email")
    store.save(now=NOW)
    for module in (pipeline, cli):
        monkeypatch.setattr(module, "build_notifiers", lambda *a, **k: pytest.fail("notify"))
    before = snapshot(tmp_path)
    assert cli.main(args + ["--dry-run"]) == 0
    assert before == snapshot(tmp_path)
    with pytest.raises(SystemExit):
        cli.main(args + ["--test-notify"])
    assert cli.main(args) == 0
    assert "清洗移除 5 条，正文修复 1 条，LLM 补译 0 条" in capsys.readouterr().out
    assert {i["id"] for i in feed.read_index()["items"]} == {i.id for i in (bill, law, fr, long)}
    assert feed.load_article(law.id).legislative_stage == "PASSED_SENATE"
    assert feed.load_article(fr.id).content_text == "Official."
    assert feed.load_article(fr.id).source_metadata["abstract"] == "Abstract."
    restored = StateStore(state)
    assert restored.seen_ids[bill.id]["pushed_channels"] == ["email"]
    pending = dict(restored.pending(["feishu"], now=NOW))
    for row in dropped:
        assert row.id not in pending
        for path in (root / row.article_path, root / row.web_archive_path):
            assert before[path] == (path.read_bytes(), path.stat().st_mtime_ns)
        for filename in ("index.html", "feed.xml"):
            assert row.web_archive_path not in (root / filename).read_text("utf-8")
    before = snapshot(tmp_path)
    assert cli.main(args) == 0
    assert before == snapshot(tmp_path)


def test_refetch_backfill_dry_run_and_failure_preserves_content(tmp_path, monkeypatch, caplog):
    settings = load_config(environ={"LLM_API_KEY": "stub", "LLM_API_BASE": "https://model.test", "LLM_MODEL": "demo"})
    feed = FeedBuilder(tmp_path)
    good = item("treasury_press", "good", "PRC Sanctions", "Twitter\nFacebook")
    bad = item("ofac_recent", "bad", "Update", "", ai_title_zh="原标题", ai_translation_zh="原译",
               ai_reason_zh="未取得有效复核结果，按高置信度规则放行。")
    feed.publish([good, bad], now=NOW)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/good":
            return httpx.Response(200, text='<article><div class="field--name-body">New body.</div></article>')
        raise httpx.ReadTimeout("private")

    def review(self, article, rules):
        calls.append(article.id)
        article.ai_translation_zh = ""
        if article.id == good.id:
            article.ai_title_zh, article.ai_summary_zh = "标题", "导读"
            article.ai_translation_zh, article.china_focus_zh = "译文", "涉华主体"
            article.ai_reason_zh = "依据"
        return {"decision": "keep"}

    monkeypatch.setattr(pipeline, "default_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(pipeline.LLMReviewer, "review", review)
    before = snapshot(tmp_path)
    pipeline.repair_feed(settings, state_dir=tmp_path, feed_dir=tmp_path, dry_run=True)
    assert not calls and before == snapshot(tmp_path)
    result = pipeline.repair_feed(settings, state_dir=tmp_path, feed_dir=tmp_path)
    assert result == pipeline.RepairResult(0, 1, 1)
    assert set(calls) == {"/good", "/bad", good.id, bad.id}
    assert "ReadTimeout" in caplog.text and "private" not in caplog.text
    restored = feed.load_article(good.id)
    assert restored.content_text == "New body." and restored.ai_translation_zh == "译文"
    assert restored.ai_title_zh == "标题" and restored.china_focus_zh == "涉华主体"
    assert restored.ai_summary_zh == "导读" and restored.ai_reason_zh == "依据"
    restored = feed.load_article(bad.id)
    assert not restored.content_text and restored.ai_translation_zh == "原译"
    assert not list(StateStore(tmp_path).pending(["email"], now=NOW))


@pytest.mark.parametrize("source,html,expected", [
    ("fincen_press", "<article><p>FinCEN release.</p></article>", "FinCEN release."),
    ("bis_news", '<div class="press-release-body">BIS release.</div>', "BIS release."),
    ("govinfo_bills", "<pre>Section 1.</pre><pre>Section 2.</pre>", "Section 1.\n\nSection 2."),
    ("govinfo_plaw", "<pre>Public Law</pre>", "Public Law"),
    ("federal_register", "<main>Document Headings Help. See the Document Drafting Handbook "
                         "for more details. Notice.</main>", "Notice."),
    ("dod_rss", '<div class="article-body">Military companies.</div>', "Military companies."),
])
def test_repair_collector_details(source, html, expected):
    article = item(source, "detail", "Sanctions", "",
                   agency_group="OFAC" if source == "federal_register" else None)
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=html))) as client:
        text, links = pipeline._refetch(load_config(environ={}), article, client)
    assert text == expected and links == []


def test_repair_damaged_index_does_not_rewrite_or_notify(tmp_path):
    feed = FeedBuilder(tmp_path)
    article = item("ofac_recent", "a", "Sanctions")
    feed.publish([article])
    (tmp_path / article.article_path).write_text("{", encoding="utf-8")
    before = snapshot(tmp_path)
    with pytest.raises(ValueError):
        pipeline.repair_feed(load_config(), feed_dir=tmp_path, state_dir=tmp_path)
    assert before == snapshot(tmp_path)
