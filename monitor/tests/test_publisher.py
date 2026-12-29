import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from bs4 import BeautifulSoup

from sanctions_watch.models import Article
from sanctions_watch.publisher import FeedBuilder, StateStore
from sanctions_watch.publisher.feed_builder import write_json_atomic


NOW = datetime(2026, 12, 27, 11, 30, tzinfo=timezone.utc)


def _release(number=1):
    return Article(
        "federal_register", f'China & sanctions <script>alert("{number}")</script>',
        f"https://example.gov/{number}", NOW - timedelta(minutes=number),
        agency_group="OFAC", native_id=f"doc_{number}", fetched_at=NOW,
        content_text="Official English\n\n<svg onload=alert(1)>" + "x" * 420,
        attachments=[
            {"label": "<b>English PDF</b>", "url": "https://example.gov/a.pdf?x=1&y=2"},
            {"label": "unsafe", "url": "javascript:alert(1)"},
        ],
        source_metadata={"document_number": str(number)},
        is_china_related=True,
        match_tracks=["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_GUIDANCE"],
        matched_rules=["china:China", "sanctions:sanctions"],
        ai_summary_zh="导读 <img src=x onerror=alert(1)>", ai_reason_zh="研判 & 依据",
    )


def test_publish_contract_safe_html_and_native_id_retry(tmp_path):
    builder = FeedBuilder(tmp_path, "https://example.github.io/watch")
    article = _release()
    result = builder.publish([article], now=NOW)
    assert json.loads((tmp_path / "index.json").read_text("utf-8")) == result == {
        "schema_version": 1,
        "generated_at": "2026-12-27T11:30:00Z",
        "feed_title": "US Sanctions & Legislation Watch",
        "base_web_url": "https://example.github.io/watch/",
        "total_count": 1, "items": [article.to_index_item()],
    }
    full = json.loads((tmp_path / article.article_path).read_text("utf-8"))
    assert full == builder.load_article(article.id).to_dict() == article.to_dict()
    assert full["content_excerpt"] == article.content_text[:400]
    assert "native_id" not in full
    index = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    assert index.select_one("li a")["href"] == article.web_archive_path
    page = BeautifulSoup((tmp_path / article.web_archive_path).read_text("utf-8"), "html.parser")
    for html in (index, page):
        assert not html.select("script, svg, img, b")
        assert html.select_one("meta[name=viewport]") and article.title in html.get_text()
        assert "合规提示·分析" in html.get_text() and "涉华焦点" in html.get_text()
    assert page.select_one(".body").get_text() == article.content_text
    assert article.ai_summary_zh in page.get_text() and article.ai_reason_zh in page.get_text()
    links = [anchor["href"] for anchor in page.select("a[href]")]
    assert article.url in links and article.attachments[0]["url"] in links
    assert article.attachments[1]["url"] not in links


def test_bilingual_pages_preserve_paragraphs_and_escape_both_languages(tmp_path):
    builder = FeedBuilder(tmp_path)
    article = _release()
    article.ai_title_zh = '涉华制裁 </title><script>alert("标题")</script> & OFAC'
    article.ai_translation_zh = "第一段 & 第 1 条。\n\n第二段。\n</div><img src=x onerror=alert(1)>"
    builder.publish([article], now=NOW)
    item, = json.loads((tmp_path / "index.json").read_text("utf-8"))["items"]
    assert item["ai_title_zh"] == article.ai_title_zh and "ai_translation_zh" not in item
    assert builder.load_article(article.id).to_dict() == article.to_dict()

    index = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    page = BeautifulSoup((tmp_path / article.web_archive_path).read_text("utf-8"), "html.parser")
    for html in (index, page):
        assert not html.select("script, svg, img")
    heading = f"🔴【涉华】 {article.ai_title_zh}"
    assert index.select_one("li a").get_text() == heading
    assert index.select_one("li a + small[lang=en]").get_text() == article.title
    assert article.ai_translation_zh not in index.get_text()
    assert page.title.get_text().startswith(heading)
    assert page.h1.get_text() == heading
    assert page.select_one("h1 + [lang=en]").get_text() == article.title
    headings = [h.get_text() for h in page.select("h2")]
    assert headings.index("中文导读") < headings.index("中文译文") < headings.index("官方原文")
    assert page.select_one(".translation").get_text() == article.ai_translation_zh
    assert page.select_one(".body").get_text() == article.content_text


def test_legacy_index_merge_and_article_retry_without_translation_fields(tmp_path):
    builder = FeedBuilder(tmp_path)
    legacy = _release(2)
    index = builder.publish([legacy], now=NOW)
    del index["items"][0]["ai_title_zh"]
    write_json_atomic(tmp_path / "index.json", index)
    archive = legacy.to_dict()
    del archive["ai_title_zh"], archive["ai_translation_zh"]
    write_json_atomic(tmp_path / legacy.article_path, archive)

    restored = builder.load_article(legacy.id)
    assert restored.ai_title_zh == restored.ai_translation_zh == ""
    assert restored.to_dict() == legacy.to_dict()
    assert builder.publish([], now=NOW + timedelta(minutes=15)) == index
    newer = _release(1)
    newer.ai_title_zh = "新公告"
    merged = builder.publish([newer], now=NOW + timedelta(minutes=30))
    assert [item["id"] for item in merged["items"]] == [newer.id, legacy.id]
    page = BeautifulSoup((tmp_path / legacy.web_archive_path).read_text("utf-8"), "html.parser")
    assert page.select_one("h1[lang=en]").get_text() == f"🔴【涉华】 {legacy.title}"
    assert not page.select(".translation, .original") and "中文译文" not in page.get_text()
    listing = BeautifulSoup((tmp_path / "index.html").read_text("utf-8"), "html.parser")
    assert [a.get_text() for a in listing.select("li a")] == [
        f"🔴【涉华】 {newer.ai_title_zh}", f"🔴【涉华】 {legacy.title}",
    ]
    assert len(listing.select("li small")) == 1
    assert json.loads((tmp_path / legacy.article_path).read_text("utf-8")) == archive


def test_incremental_history_limit_and_stable_empty_runs(tmp_path):
    builder = FeedBuilder(tmp_path)
    oldest = _release(500)
    first = builder.publish([oldest, _release(2)], now=NOW)
    assert first["items"][0]["id"] == _release(2).id
    # Seed 498 historical rows without running 996 extra file writes.
    first["items"] = [_release(i).to_index_item() for i in range(1, 501)]
    first["total_count"] = 500
    write_json_atomic(tmp_path / "index.json", first)
    result = builder.publish([_release(0)], now=NOW + timedelta(minutes=30))
    assert result["total_count"] == len(result["items"]) == 500
    assert [i["id"] for i in result["items"]] == [_release(i).id for i in range(500)]
    assert builder.load_article(oldest.id).to_dict() == oldest.to_dict()
    assert (tmp_path / oldest.web_archive_path).exists()
    snapshot = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*") if p.is_file()}
    for items in ([], [_release(0)]):
        assert builder.publish(items, now=NOW + timedelta(hours=1)) == result
        assert all(p.stat().st_mtime_ns == mtime for p, mtime in snapshot.items())


def test_publish_initial_empty_and_replace_same_id(tmp_path):
    builder = FeedBuilder(tmp_path)
    assert builder.publish([], now=NOW)["items"] == []
    assert (tmp_path / "index.html").exists()
    article = _release()
    builder.publish([article], now=NOW)
    article.content_text = "Corrected original."
    result = builder.publish([article], now=NOW + timedelta(hours=1))
    assert result["items"] == [article.to_index_item()]
    assert builder.load_article(article.id).content_text == article.content_text
    with pytest.raises(FileNotFoundError):
        builder.load_article(_release(3).id)


def test_reject_unsafe_paths_and_preserve_broken_history(tmp_path):
    with pytest.raises(ValueError):
        FeedBuilder(tmp_path, "javascript:alert(1)")
    builder = FeedBuilder(tmp_path)
    with pytest.raises(ValueError):
        builder.load_article("../index")
    article = _release()
    article.web_archive_path = "../outside.html"
    with pytest.raises(ValueError):
        builder.publish([article])
    assert not list(tmp_path.iterdir())
    path = tmp_path / "index.json"
    path.write_bytes(b"{")
    with pytest.raises(ValueError):
        builder.publish([_release()])
    assert path.read_bytes() == b"{"


def test_atomic_replace_failure_keeps_previous_file(tmp_path, monkeypatch):
    path = tmp_path / "index.json"
    write_json_atomic(path, {"previous": True})

    def fail(source, destination):
        assert source.parent == destination.parent == tmp_path
        raise OSError("write failed")

    monkeypatch.setattr("sanctions_watch.publisher.feed_builder.os.replace", fail)
    with pytest.raises(OSError):
        write_json_atomic(path, {"new": True})
    assert json.loads(path.read_text("utf-8")) == {"previous": True}
    assert list(tmp_path.iterdir()) == [path]


def test_state_cold_start_schema_and_stable_noop(tmp_path):
    directory = tmp_path / "data"
    store = StateStore(directory)
    article = _release()
    assert not directory.exists() and not store.is_seen(article)
    assert list(store.pending(["email"], now=NOW)) == []
    store.save(now=NOW)
    path = directory / "state.json"
    assert json.loads(path.read_text("utf-8")) == {
        "schema_version": 1, "updated_at": "2026-12-27T11:30:00Z",
        "seen_ids": {}, "seen_urls": {}, "bill_stages": {},
    }
    store.record(article, now=NOW)
    store.save(now=NOW)
    state = json.loads(path.read_text("utf-8"))
    digest = state["seen_ids"][article.id]["title_hash"]
    assert len(digest) == 40 and int(digest, 16) >= 0
    assert state == {
        "schema_version": 1, "updated_at": "2026-12-27T11:30:00Z",
        "seen_ids": {article.id: {
            "url": article.url, "title_hash": digest, "first_seen_at": "2026-12-27T11:30:00Z",
            "notified": False, "pushed_channels": [], "document_number": "1",
        }},
        "seen_urls": {article.url: article.id}, "bill_stages": {},
    }
    snapshot = path.read_bytes(), path.stat().st_mtime_ns
    later = NOW + timedelta(hours=12)
    restored = StateStore(directory)
    assert restored.record(article, now=later) == article.id
    restored.save(now=later)
    assert (path.read_bytes(), path.stat().st_mtime_ns) == snapshot


def test_state_id_canonical_url_and_scoped_title_across_restarts(tmp_path):
    store = StateStore(tmp_path)
    item = _release()
    store.record(item, now=NOW)
    store.save(now=NOW)
    same_id = replace(item, title="Updated", url="https://example.gov/moved")
    same_url = replace(_release(2), url=item.url + "/?utm_source=test&fbclid=ad#top")
    same_title = replace(_release(3), title=item.title.upper().replace(" ", "  "))
    same_number = replace(item, title="Published notice", url="https://example.gov/published",
                          published_at=NOW + timedelta(days=1), native_id="new-native-id")
    assert same_number.id[-10:] != item.id[-10:]
    assert same_id.id == item.id and same_url.id != item.id and same_title.id != item.id
    for current in (store, StateStore(tmp_path)):
        for duplicate in (same_id, same_url, same_title, same_number):
            assert current.find_id(duplicate) == item.id
            assert current.record(duplicate, now=NOW + timedelta(days=1)) == item.id
        assert list(current.seen_ids) == [item.id]
        assert not current.is_seen(replace(same_title, agency_group="DOD"))
        assert not current.is_seen(replace(same_title, published_at=NOW + timedelta(days=1)))
        assert not current.is_seen(replace(same_url, url=item.url + "?id=42"))


def test_state_per_channel_receipts_and_strict_retry_window(tmp_path):
    store = StateStore(tmp_path)
    item = _release()
    key = store.record(item, now=NOW)
    channels = ["email", "feishu", "dingtalk", "feishu"]
    assert list(store.pending([], now=NOW)) == []
    assert list(store.pending(channels, now=NOW)) == [(key, channels[:3])]
    store.mark_pushed(key, "email")
    store.mark_pushed(key, "email")
    store.save(now=NOW)
    restored = StateStore(tmp_path)
    assert restored.seen_ids[key]["notified"] is True
    assert restored.seen_ids[key]["pushed_channels"] == ["email"]
    deadline = NOW + timedelta(hours=48)
    last = deadline - timedelta(seconds=1)
    restored.record(item, now=last)
    assert list(restored.pending(channels, now=last)) == [(key, ["feishu", "dingtalk"])]
    assert list(restored.pending(channels, now=deadline)) == []
    assert list(restored.pending(channels, now=deadline + timedelta(hours=1))) == []
    restored.mark_pushed(key, "feishu")
    restored.mark_pushed(key, "dingtalk")
    restored.save(now=last)
    assert list(StateStore(tmp_path).pending(channels, now=last)) == []


def test_state_atomic_failure_preserves_receipts_and_allows_retry(tmp_path, monkeypatch):
    store = StateStore(tmp_path)
    key = store.record(_release(), now=NOW)
    store.mark_pushed(key, "email")
    store.save(now=NOW)
    original = store.path.read_bytes()
    store.mark_pushed(key, "feishu")

    def fail(source, destination):
        assert source.parent == tmp_path and destination == store.path
        raise OSError("replacement failed")

    with monkeypatch.context() as patch:
        patch.setattr("sanctions_watch.publisher.feed_builder.os.replace", fail)
        with pytest.raises(OSError, match="replacement failed"):
            store.save(now=NOW)
    assert store.path.read_bytes() == original and list(tmp_path.iterdir()) == [store.path]
    assert StateStore(tmp_path).seen_ids[key]["pushed_channels"] == ["email"]
    store.save(now=NOW)
    assert StateStore(tmp_path).seen_ids[key]["pushed_channels"] == ["email", "feishu"]


@pytest.mark.parametrize("damage", ["truncated", "version", "dangling_url", "channels", "bill_stages"])
def test_state_damaged_history_is_preserved(tmp_path, damage):
    store = StateStore(tmp_path)
    item = _release()
    store.record(item, now=NOW)
    store.save(now=NOW)
    state = json.loads(store.path.read_text("utf-8"))
    if damage == "version":
        state["schema_version"] = 2
    elif damage == "dangling_url":
        state["seen_urls"][item.url] = _release(2).id
    elif damage == "channels":
        state["seen_ids"][item.id]["pushed_channels"] = "email"
    elif damage == "bill_stages":
        state["bill_stages"] = {"119-hr-5": ["UNKNOWN"]}
    payload = b"{" if damage == "truncated" else json.dumps(state).encode("utf-8")
    store.path.write_bytes(payload)
    with pytest.raises(ValueError):
        StateStore(tmp_path)
    assert store.path.read_bytes() == payload


def test_legacy_state_load_then_write_bill_history_without_losing_receipts(tmp_path):
    store = StateStore(tmp_path)
    old = _release()
    store.mark_pushed(store.record(old, now=NOW), "email")
    store.save(now=NOW)
    data = json.loads(store.path.read_text("utf-8"))
    data.pop("bill_stages")
    write_json_atomic(store.path, data)
    store = StateStore(tmp_path)
    assert store.bill_stages == {} and store.is_seen(old)
    first = Article("govinfo_bills", "Export controls", "https://example.gov/s", NOW,
                    source_metadata={"bill_id": "119-s-42"}, legislative_stage="PASSED_SENATE")
    store.record(first, now=NOW)
    store.save(now=NOW)
    other = replace(first, source="congress_api", url="https://example.gov/new", title="New title",
                    published_at=NOW + timedelta(days=1))
    store = StateStore(tmp_path)
    assert store.find_id(other) == first.id
    assert store.seen_ids[old.id]["pushed_channels"] == ["email"]
    assert store.bill_stages == {"119-s-42": ["PASSED_SENATE"]}
