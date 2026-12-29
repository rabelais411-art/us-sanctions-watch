import hashlib
import json
import re
from pathlib import Path

import pytest

from sanctions_watch.config import load_config, validate_rules
from sanctions_watch.models import LEGISLATIVE_STAGES, TRACKS, Article, canonical_url, deduplicate, iso_utc


def test_defaults_environment_and_secret_redaction(monkeypatch):
    defaults = load_config()
    assert defaults.rules["general"]["default_lookback_days"] == 3
    assert defaults.rules["sources"]["federal_register"]["include_public_inspection"] is True
    assert defaults.rules["sources"]["congress"]["bill_scan_chars"] == 18000
    assert defaults.rules["sources"]["congress"]["min_congress"] == 119
    assert not defaults.rules["sources"]["congress"]["include_introduced_stage"]
    assert TRACKS == ("CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL", "GLOBAL_SANCTIONS_GUIDANCE")
    assert defaults.congress_api_key == defaults.llm_api_key == defaults.nyt_api_key == ""
    monkeypatch.setenv("NYT_API_KEY", " mock-nyt ")
    monkeypatch.setenv("CONGRESS_API_KEY", " mock-congress ")
    monkeypatch.setenv("LLM_API_KEY", "mock-llm")
    monkeypatch.setenv("LLM_API_BASE", "https://provider.test/v1/")
    monkeypatch.setenv("LLM_MODEL", "model-id")
    settings = load_config()
    assert settings.nyt_api_key == "mock-nyt" and "mock-nyt" not in repr(settings)
    assert settings.congress_api_key == "mock-congress" and settings.llm_api_key == "mock-llm"
    assert settings.llm_api_base == "https://provider.test/v1" and settings.llm_model == "model-id"
    assert "mock-llm" not in repr(settings) and "mock-congress" not in repr(settings)


@pytest.mark.parametrize("path,value", [
    ("general.source_failure_alert_threshold", 0),
    ("external_media_sanctions_signals", []),
    ("external_media_sanctions_signals", ["("]),
    ("external_media_bank_signals", []),
    ("external_media_bank_signals", ["("]),
    ("external_media_counterparty_or_entity_signals", []),
    ("external_media_counterparty_or_entity_signals", ["["]),
    ("sources.federal_register.include_public_inspection", "true"),
    ("sources.federal_register.include_public_inspection", 1),
    ("sources.wikiran.listing_urls", []),
    ("sources.wikiran.listing_urls", ["file:///local"]),
    ("sources.ft_rss.feed_urls", ["https://user@ft.com/"]),
    ("sources.ft_rss.feed_urls", "https://ft.com/"),
    ("sources.nyt_rss.feed_urls", ["https://rss.nytimes.com:bad/"]),
    ("sources.nyt_rss.feed_urls", ["http://"]),
    ("dingtalk.mention_external_sources", 0),
    ("llm_review.max_tokens", 255),
    ("llm_review.max_retries", -1),
    ("llm_review.retry_backoff_seconds", -0.1),
    ("llm_review.retry_backoff_seconds", False),
    ("llm_review.retry_backoff_seconds", float("nan")),
    ("llm_review.max_concurrency", 0),
    ("general.include_trade_remedies", 1),
    ("general.max_content_chars", -1),
    ("sources.ofac_recent.enabled", "false"),
    ("sources.federal_register.agencies", ["treasury-department"]),
    ("sources.congress.govinfo_rss_url", "file:///local"),
    ("sources.congress.govinfo_plaw_rss_url", "file:///local"),
    ("sources.congress.include_introduced_stage", "false"),
    ("sources.congress.min_congress", False),
    ("fincen_domestic_routine_patterns", ["("]),
    ("sources.dod_rss.max_items_per_run", False),
    ("sources.congress.bill_scan_chars", 0),
    ("llm_review.allow_llm_drop_for_sources", ["other"]),
    ("llm_review.timeout_seconds", 0),
    ("llm_review.max_china_excerpt_chars", -1),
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
        "content_truncated", "is_china_related", "china_focus_zh", "legislative_stage",
        "legislative_stage_label", "is_stage_update", "story_parent_id", "story_update_note_zh",
        "related_coverage_count",
    }
    assert index["is_china_related"] is index["is_stage_update"] is False
    assert index["legislative_stage"] == index["legislative_stage_label"] == index["china_focus_zh"] == ""
    assert index["story_parent_id"] == index["story_update_note_zh"] == ""
    assert index["related_coverage_count"] == 0
    assert index["content_excerpt"] == "X" * 400 and index["content_length"] == 401
    full = json.loads(json.dumps(entry.to_dict()))
    assert set(full) - set(index) == {
        "content_text", "attachments", "source_metadata", "ai_translation_zh", "related_coverage",
    }
    assert full["related_coverage"] == []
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
    ("congress_api", None, "https://user:stub@example.gov"),
])
def test_invalid_identity(source, group, url):
    with pytest.raises(ValueError):
        Article(source, "Headline", url, "2026-12-26", agency_group=group)


def test_congress_stage_identity_and_same_day_deduplication():
    assert LEGISLATIVE_STAGES == {
        "COMMITTEE_REPORTED": "委员会审议报告", "PASSED_HOUSE": "众议院通过",
        "PASSED_SENATE": "参议院通过", "ENROLLED": "两院通过·呈送总统",
        "SIGNED_INTO_LAW": "总统签署生效",
    }
    entries = [
        Article("congress_api", "Sanctions Act", "https://example.gov/bill", "2026-12-26",
                source_metadata={"bill_id": "119-s-6088"}, legislative_stage=stage,
                legislative_stage_label="旧标签", is_china_related=True, china_focus_zh="涉华条款")
        for stage in LEGISLATIVE_STAGES
    ]
    assert len({a.id for a in entries}) == 5
    assert deduplicate(entries + entries) == entries
    for entry in entries:
        item = entry.to_index_item()
        assert entry.native_id == f"119-s-6088:{entry.legislative_stage}"
        assert item["legislative_stage_label"] == LEGISLATIVE_STAGES[entry.legislative_stage]
        assert item["is_china_related"] and item["china_focus_zh"] == "涉华条款"


@pytest.mark.parametrize("source,stage", [
    ("govinfo_bills", "INTRODUCED"), ("govinfo_plaw", "INVALID"), ("ofac_recent", "ENROLLED"),
])
def test_invalid_legislative_stage(source, stage):
    with pytest.raises(ValueError, match="legislative_stage"):
        Article(source, "Release", "https://example.gov", "2026-12-26", legislative_stage=stage)
