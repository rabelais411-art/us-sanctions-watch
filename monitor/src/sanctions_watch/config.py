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


@dataclass
class Settings:
    rules: dict[str, Any]
    congress_api_key: str = field(default="", repr=False)
    llm_api_base: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = ""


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


def validate_rules(doc: dict) -> None:
    if not isinstance(doc, dict):
        raise ValueError("rules.yaml must contain a mapping")
    _limit(doc, "general.default_lookback_days", 0)
    _limit(doc, "general.source_failure_alert_threshold")
    for key in ("max_notify_per_run", "max_content_chars", "email_attachment_threshold_bytes"):
        _limit(doc, f"general.{key}")
    for path in ("general.include_trade_remedies", "general.include_non_china_general_license",
                 "sources.congress.include_introduced_stage",
                 "llm_review.enabled_when_api_key_present", "llm_review.fail_open_on_high_confidence"):
        _require(doc, path, bool)
    for path in (
        "fincen_domestic_routine_patterns",
        "trade_remedy_patterns", "china_signals.high_precision", "china_signals.standard",
        "sanctions_restriction_signals.strong", "sanctions_restriction_signals.supporting",
        "guidance_alert_signals.title_or_category",
        "guidance_alert_signals.sanctions_context_for_general_agencies",
    ):
        for index, pattern in enumerate(_require(doc, path, list)):
            try:
                re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"Invalid regex in {path}[{index}]") from exc

    _require(doc, "negative_china_phrases", list)
    for name in sorted(set(SOURCE_CONFIG.values())):
        _require(doc, f"sources.{name}.enabled", bool)
        _limit(doc, f"sources.{name}.max_items_per_run")
    _require(doc, "sources.ofac_recent.auto_guidance_categories", list)
    for path in ("sources.congress.govinfo_rss_url", "sources.congress.govinfo_plaw_rss_url",
                 "sources.dod_rss.rss_url"):
        url = urlsplit(_require(doc, path, str))
        if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
            raise ValueError(f"Invalid URL in {path}")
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


def load_config(
    path: str | Path | None = None, *, environ: Mapping[str, str] | None = None,
) -> Settings:
    rules_path = Path(path) if path is not None else DEFAULT_RULES_PATH
    try:
        doc = yaml.safe_load(rules_path.read_text(encoding="utf-8-sig"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {rules_path}") from exc
    validate_rules(doc)
    env = os.environ if environ is None else environ
    return Settings(
        rules=doc,
        congress_api_key=env.get("CONGRESS_API_KEY", "").strip(),
        llm_api_base=env.get("LLM_API_BASE", "").strip().rstrip("/"),
        llm_api_key=env.get("LLM_API_KEY", "").strip(),
        llm_model=env.get("LLM_MODEL", "").strip(),
    )
