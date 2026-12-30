"""Validate the shared rules document before making any network requests."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import yaml

from .models import FR_AGENCIES, SOURCE_CONFIG

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[3] / "config" / "rules.yaml"

DINGTALK_DEFAULTS = {
    "card_mode": "compact", "message_type": "smart", "mention_policy": "direct_china_and_major_law",
    "inline_translation_max_chars": 650, "quiet_hours_bj": "",
    "at_all_on_mention": True, "burst_digest_threshold": 4, "min_interval_seconds": 3.1,
    "max_retries": 2, "retry_backoff_seconds": 4.0, "ops_alerts_enabled": True,
    "ops_alerts_require_ops_webhook": False,
    "ops_mirror_articles": False,
    "ops_alert_cooldown_hours": 24, "weekly_digest_days": 7,
    # CI 已关闭钉钉每周汇总，仅保留 CLI --weekly-digest 供手动选用。
    "weekly_heartbeat_when_empty": False,
    "mention_external_sources": False,
}

STORY_DEDUP_DEFAULTS = {
    "enabled": True,
    "window_hours": 72,
    "max_candidates": 40,
    "timeout_seconds": 45,
    "max_retries": 2,
    "retry_backoff_seconds": 2.0,
    "dedup_media_sources": True,
    "dedup_osint_sources": True,
    "max_related_coverage": 15,
}


@dataclass
class Settings:
    rules: dict[str, Any]
    congress_api_key: str = field(default="", repr=False)
    llm_api_base: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""
    nyt_api_key: str = field(default="", repr=False)


def _require(doc: dict, path: str, kind: type) -> Any:
    node = doc
    for name in path.split("."):
        if not isinstance(node, dict) or name not in node:
            raise ValueError(f"Missing field {path}")
        node = node[name]
    # In particular, true is not a valid integer limit.
    if type(node) is not kind:
        raise ValueError(f"{path} must be {kind.__name__}")
    if kind is list and any(not isinstance(x, str) or not x.strip() for x in node):
        raise ValueError(f"{path} must contain nonempty strings")
    return node


def _limit(doc: dict, path: str, minimum: int = 1) -> None:
    if _require(doc, path, int) < minimum:
        raise ValueError(f"{path} must be >= {minimum}")


def _validate_url(value: str, path: str) -> None:
    try:
        url = urlsplit(value)
        valid = (url.scheme in ("http", "https") and url.hostname and url.username is None
                 and not re.search(r"[\s\\]", value) and url.port != 0)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"Invalid URL in {path}")


def validate_rules(doc: dict) -> None:
    if not isinstance(doc, dict):
        raise ValueError("rules.yaml must contain a mapping")
    doc.setdefault("dingtalk", DINGTALK_DEFAULTS.copy())
    ding = _require(doc, "dingtalk", dict)
    for key, choices in {
        "card_mode": ("compact", "full"), "message_type": ("smart", "markdown"),
        "mention_policy": ("direct_china_and_major_law", "china_and_major_law", "china_only", "all", "none"),
    }.items():
        if _require(doc, f"dingtalk.{key}", str) not in choices:
            raise ValueError(f"Invalid dingtalk.{key}")
    for key in ("at_all_on_mention", "ops_alerts_enabled", "weekly_heartbeat_when_empty",
                "mention_external_sources", "ops_alerts_require_ops_webhook", "ops_mirror_articles"):
        _require(doc, f"dingtalk.{key}", bool)
    quiet = _require(doc, "dingtalk.quiet_hours_bj", str)
    clock = r"(?:[01][0-9]|2[0-3]):[0-5][0-9]"
    if quiet and not re.fullmatch(f"{clock}-{clock}", quiet):
        raise ValueError("Invalid dingtalk.quiet_hours_bj")
    for key in ("burst_digest_threshold", "max_retries", "inline_translation_max_chars"):
        _limit(doc, f"dingtalk.{key}", 0)
    for key in ("ops_alert_cooldown_hours", "weekly_digest_days"):
        _limit(doc, f"dingtalk.{key}")
    for key in ("min_interval_seconds", "retry_backoff_seconds"):
        value = ding.get(key)
        if (type(value) not in (int, float) or value < 0
                or (type(value) is float and not math.isfinite(value))):
            raise ValueError(f"dingtalk.{key} must be a finite nonnegative number")
    _limit(doc, "general.default_lookback_days", 0)
    _limit(doc, "general.source_failure_alert_threshold")
    for key in ("max_notify_per_run", "max_content_chars", "email_attachment_threshold_bytes"):
        _limit(doc, f"general.{key}")
    for path in ("general.include_trade_remedies", "general.include_non_china_general_license",
                 "sources.federal_register.include_public_inspection",
                 "sources.congress.include_introduced_stage",
                 "llm_review.enabled_when_api_key_present", "llm_review.fail_open_on_high_confidence"):
        _require(doc, path, bool)
    for path in (
        "fincen_domestic_routine_patterns", "external_media_sanctions_signals",
        "external_media_bank_signals", "external_media_counterparty_or_entity_signals",
        "trade_remedy_patterns", "china_signals.high_precision", "china_signals.standard",
        "sanctions_restriction_signals.strong", "sanctions_restriction_signals.supporting",
        "guidance_alert_signals.title_or_category",
        "guidance_alert_signals.sanctions_context_for_general_agencies",
    ):
        patterns = _require(doc, path, list)
        if path.startswith("external_media_") and not patterns:
            raise ValueError(f"{path} must not be empty")
        for index, pattern in enumerate(patterns):
            try:
                re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"Invalid regex in {path}[{index}]") from exc

    _require(doc, "negative_china_phrases", list)
    for name in sorted(set(SOURCE_CONFIG.values())):
        _require(doc, f"sources.{name}.enabled", bool)
        _limit(doc, f"sources.{name}.max_items_per_run")
        source = doc["sources"][name]
        if "failure_alert_threshold" in source:
            _limit(doc, f"sources.{name}.failure_alert_threshold")
        for key in ("first_timeout_seconds", "fallback_timeout_seconds", "poll_interval_hours"):
            if key in source:
                value = source[key]
                if (type(value) not in (int, float) or value <= 0
                        or (type(value) is float and not math.isfinite(value))):
                    raise ValueError(f"sources.{name}.{key} must be a finite positive number")
    _require(doc, "sources.ofac_recent.auto_guidance_categories", list)
    for path in ("sources.congress.govinfo_rss_url", "sources.congress.govinfo_plaw_rss_url",
                 "sources.dod_rss.rss_url", "sources.state_rss.rss_url", "sources.whitehouse_rss.rss_url",
                 "sources.doj_news.nsd_url", "sources.doj_news.rss_url", "sources.kharon_rss.rss_url",
                 "sources.doj_api.api_url", "sources.house_ccp_rss.rss_url", "sources.iranwatch_rss.rss_url",
                 "sources.icij_rss.rss_url", "sources.theinsider_rss.rss_url",
                 "sources.occ_rss.rss_url", "sources.fed_enforcement_rss.rss_url",
                 "sources.uscc_research.listing_url", "sources.trmlabs_rss.rss_url",
                 "sources.chainalysis_rss.rss_url", "sources.sayari_rss.rss_url"):
        _validate_url(_require(doc, path, str), path)
    for key in ("page_size", "max_pages"):
        if key in doc["sources"]["doj_api"]:
            _limit(doc, f"sources.doj_api.{key}")
    for path in ("sources.wikiran.listing_urls", "sources.ft_rss.feed_urls", "sources.nyt_rss.feed_urls",
                 "sources.c4ads_rss.feed_urls", "sources.occrp_rss.feed_urls",
                 "sources.bloomberg_rss.feed_urls", "sources.scmp_rss.feed_urls"):
        urls = _require(doc, path, list)
        if not urls:
            raise ValueError(f"{path} must not be empty")
        for index, value in enumerate(urls):
            _validate_url(value, f"{path}[{index}]")
    _limit(doc, "sources.congress.bill_scan_chars")
    _limit(doc, "sources.congress.min_congress")
    agencies = _require(doc, "sources.federal_register.agencies", list)
    if not agencies or set(agencies).difference(FR_AGENCIES):
        raise ValueError("Invalid sources.federal_register.agencies")
    _limit(doc, "llm_review.timeout_seconds")
    _limit(doc, "llm_review.max_tokens", 256)
    _limit(doc, "llm_review.max_retries", 0)
    _limit(doc, "llm_review.max_concurrency")
    delay = doc["llm_review"].get("retry_backoff_seconds")
    if type(delay) not in (int, float) or delay < 0 or not math.isfinite(delay):
        raise ValueError("llm_review.retry_backoff_seconds must be a nonnegative number")
    if "append_excerpt_note" in doc["llm_review"]:
        _require(doc, "llm_review.append_excerpt_note", bool)
    _limit(doc, "llm_review.max_input_chars")
    _limit(doc, "llm_review.max_china_excerpt_chars")
    if set(_require(doc, "llm_review.allow_llm_drop_for_sources", list)).difference(SOURCE_CONFIG):
        raise ValueError("Invalid llm_review.allow_llm_drop_for_sources")
    if "story_dedup" not in doc:
        doc["story_dedup"] = STORY_DEDUP_DEFAULTS.copy()
    dedup = _require(doc, "story_dedup", dict)
    for key, value in STORY_DEDUP_DEFAULTS.items():
        dedup.setdefault(key, value)
    for key in ("enabled", "dedup_media_sources", "dedup_osint_sources"):
        _require(doc, f"story_dedup.{key}", bool)
    for key in ("window_hours", "max_candidates", "timeout_seconds", "max_related_coverage"):
        _limit(doc, f"story_dedup.{key}")
    _limit(doc, "story_dedup.max_retries", 0)
    dedup_delay = dedup.get("retry_backoff_seconds")
    if (type(dedup_delay) not in (int, float) or dedup_delay < 0
            or (type(dedup_delay) is float and not math.isfinite(dedup_delay))):
        raise ValueError("story_dedup.retry_backoff_seconds must be a finite nonnegative number")


def load_config(
    path: str | Path | None = None, *, environ: Mapping[str, str] | None = None,
) -> Settings:
    rules_path = Path(path) if path is not None else DEFAULT_RULES_PATH
    # A wheel installed in Actions does not have the checkout above site-packages.
    if path is None and not rules_path.is_file():
        rules_path = Path("config/rules.yaml")
    try:
        doc = yaml.safe_load(rules_path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {rules_path}") from exc
    validate_rules(doc)
    env = os.environ if environ is None else environ
    return Settings(
        rules=doc,
        congress_api_key=env.get("CONGRESS_API_KEY", "").strip(),
        nyt_api_key=env.get("NYT_API_KEY", "").strip(),
        llm_api_base=env.get("LLM_API_BASE", "").strip().rstrip("/"),
        llm_api_key=env.get("LLM_API_KEY", "").strip(),
        llm_model=env.get("LLM_MODEL", "").strip(),
    )
