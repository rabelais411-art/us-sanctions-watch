import hashlib
import json
import re
from pathlib import Path

import pytest

from sanctions_watch.config import load_config, validate_rules
from sanctions_watch.models import Article, canonical_url, deduplicate, iso_utc


def test_defaults_environment_and_secret_redaction(monkeypatch):
    defaults = load_config()
    assert defaults.rules["general"]["default_lookback_days"] == 3
    assert defaults.rules["sources"]["congress"]["bill_scan_chars"] == 18000
    assert defaults.congress_api_key == defaults.llm_api_key == ""
    monkeypatch.setenv("CONGRESS_API_KEY", " mock-congress ")
    monkeypatch.setenv("LLM_API_KEY", "mock-llm")
    monkeypatch.setenv("LLM_API_BASE", "https://provider.test/v1/")
    monkeypatch.setenv("LLM_MODEL", "model-id")
    settings = load_config()
    assert settings.congress_api_key == "mock-congress" and settings.llm_api_key == "mock-llm"
    assert settings.llm_api_base == "https://provider.test/v1" and settings.llm_model == "model-id"
    assert "mock-llm" not in repr(settings) and "mock-congress" not in repr(settings)


@pytest.mark.parametrize("path,value", [
    ("general.include_trade_remedies", 1),
    ("general.max_content_chars", -1),
    ("sources.ofac_recent.enabled", "false"),
    ("sources.federal_register.agencies", ["treasury-department"]),
    ("sources.congress.govinfo_rss_url", "file:///local"),
    ("sources.dod_rss.max_items_per_run", False),
    ("sources.congress.bill_scan_chars", 0),
    ("llm_review.allow_llm_drop_for_sources", ["other"]),
    ("llm_review.timeout_seconds", 0),
    ("negative_china_phrases", [""]),
    ("china_signals.standard", ["["]),
    ("sanctions_restriction_signals.strong", "unset"),
    ("guidance_alert_signals.title_or_category", [None]),
])
def test_reject_missing_or_invalid_config(path, value):
    doc = load_config().rules
    *keys, field = path.split(".")
    parent = doc
    for name in keys:
        parent = parent[name]
    parent[field] = value
    with pytest.raises(ValueError, match=re.escape(path)):
        validate_rules(doc)
    del parent[field]
    with pytest.raises(ValueError, match=re.escape(path)):
        validate_rules(doc)


@pytest.mark.parametrize("document", ["general: [}", "[]", "general: {}"])
def test_invalid_yaml_or_incomplete_document(monkeypatch, document):
    monkeypatch.setattr(Path, "read_text", lambda self, **kwargs: document)
    with pytest.raises(ValueError):
        load_config("fixture.yaml")


@pytest.mark.parametrize("date", [
    "20261226", "12/26/2026", "December 26, 2026", "Dec 26, 2026", "2026-12-26",
    "2026-12-26T08:00:00+08:00", "Fri, 25 Dec 2026 19:00:00 -0500",
    "1798243200", 1798243200000,
])
def test_utc_timestamps(date):
    assert iso_utc(date) == "2026-12-26T00:00:00Z"


def test_safe_ids_and_article_schema():
    url = "https://EXAMPLE.gov:443/release/?utm_medium=mail&id=42&b=3&gclid=4#fragment"
    entry = Article("ofac_recent", "  Title  with\nspacing  ", url, "2026-12-26", "X" * 401)
    expected = "https://example.gov/release?b=3&id=42"
    assert entry.url == expected == canonical_url("https://example.gov/release?b=3&id=42&FBCLID=x")
    assert entry.url != canonical_url("https://example.gov/release?b=3&id=43")
    assert entry.id == "ofac-20261226-" + hashlib.sha1(expected.encode()).hexdigest()[:10]
    assert entry.agency_label == "财政部 OFAC" and entry.title == "Title with spacing"
    assert entry.article_path == f"articles/{entry.id}.json"
    assert entry.web_archive_path == f"web/{entry.id}.html"
    index = entry.to_index_item()
    assert set(index) == {
        "id", "source", "agency_group", "agency_label", "title", "published_at", "fetched_at",
        "url", "article_path", "web_archive_path", "match_tracks", "matched_rules", "raw_category",
        "ai_title_zh", "ai_summary_zh", "ai_reason_zh", "content_excerpt", "content_length",
        "content_truncated",
    }
    assert index["content_excerpt"] == "X" * 400 and index["content_length"] == 401
    full = json.loads(json.dumps(entry.to_dict()))
    assert set(full) - set(index) == {"content_text", "attachments", "source_metadata", "ai_translation_zh"}
    assert index["ai_title_zh"] == full["ai_title_zh"] == full["ai_translation_zh"] == ""
    assert full["content_text"] == entry.content_text


def test_chinese_title_in_index_translation_in_archive_only():
    article = Article("govinfo_bills", "H.R. 123", "https://example.gov/bill", "2026-12-26",
                      "Section 1.\n\nSection 2.", ai_title_zh="H.R. 123 法案",
                      ai_translation_zh="第一条。\n\n第二条。")
    full = json.loads(json.dumps(article.to_dict()))
    item = article.to_index_item()
    assert item["title"] == full["title"] == "H.R. 123"
    assert item["ai_title_zh"] == full["ai_title_zh"] == article.ai_title_zh
    assert full["ai_translation_zh"] == article.ai_translation_zh
    assert "ai_translation_zh" not in item and "content_text" not in item


def test_all_deduplication_keys_and_group_day_scope():
    def make(source="ofac_recent", title="New sanctions", path="first", day="26", native_id=None):
        return Article(source, title, f"https://example.gov/{path}", f"2026-12-{day}", native_id=native_id)

    first = make(native_id="abc")
    by_url = make("fincen_press", "Updated", "first/?utm_source=feed")
    by_id = make(title="Correction", path="second", native_id="abc")
    by_title = make("treasury_press", "New   SANCTIONS", "third")
    other_group = make("dod_rss", path="fourth")
    other_date = make(day="27", path="fifth")
    assert by_id.id == first.id and re.fullmatch(r"[a-z0-9-]+", first.id)
    assert deduplicate([first, by_url, by_id, by_title, other_group, other_date]) == [
        first, other_group, other_date,
    ]


@pytest.mark.parametrize("source,group,url", [
    ("bad_feed", None, "https://example.gov"),
    ("federal_register", None, "https://example.gov"),
    ("federal_register", "CONGRESS", "https://example.gov"),
    ("ofac_recent", "DOD", "https://example.gov"),
    ("dod_rss", None, "javascript:alert(1)"),
    ("congress_api", None, "https://user:pass@example.gov"),
])
def test_invalid_identity(source, group, url):
    with pytest.raises(ValueError):
        Article(source, "Headline", url, "2026-12-26", agency_group=group)
