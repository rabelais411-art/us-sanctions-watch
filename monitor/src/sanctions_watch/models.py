"""Shared feed values. All timestamps are UTC with second precision."""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterable, Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

AGENCY_LABELS = {
    "CONGRESS": "美国国会",
    "OFAC": "财政部 OFAC",
    "FINCEN": "财政部 FinCEN",
    "DOD": "美国国防部",
    "COMMERCE": "商务部 / BIS",
}
FR_AGENCIES = {
    "foreign-assets-control-office": "OFAC",
    "financial-crimes-enforcement-network": "FINCEN",
    "defense-department": "DOD",
    "industry-and-security-bureau": "COMMERCE",
    "commerce-department": "COMMERCE",
}
# source -> (rules.yaml key, agency, stable filename prefix)
_SOURCES = {
    "ofac_recent": ("ofac_recent", "OFAC", "ofac"),
    "treasury_press": ("treasury_press", "OFAC", "treasury"),
    "fincen_advisories": ("fincen", "FINCEN", "fincen-advisories"),
    "fincen_press": ("fincen", "FINCEN", "fincen-press"),
    "fincen_enforcement": ("fincen", "FINCEN", "fincen-enforcement"),
    "dod_rss": ("dod_rss", "DOD", "dod"),
    "bis_news": ("bis_news", "COMMERCE", "bis"),
    "federal_register": ("federal_register", None, "fr"),
    "govinfo_bills": ("congress", "CONGRESS", "govinfo"),
    "govinfo_plaw": ("congress", "CONGRESS", "govinfo-plaw"),
    "congress_api": ("congress", "CONGRESS", "congress"),
}
SOURCE_CONFIG = {source: row[0] for source, row in _SOURCES.items()}
TRACKS = ("CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL", "GLOBAL_SANCTIONS_GUIDANCE")
LEGISLATIVE_STAGES = {
    "COMMITTEE_REPORTED": "委员会审议报告",
    "PASSED_HOUSE": "众议院通过",
    "PASSED_SENATE": "参议院通过",
    "ENROLLED": "两院通过·呈送总统",
    "SIGNED_INTO_LAW": "总统签署生效",
}

_TRACKING_PARAMS = {"fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "_ga"}


def canonical_url(url: str) -> str:
    """Normalize comparison keys without dropping document selectors such as ?id=."""
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
        raise ValueError("Expected an absolute HTTP(S) URL without credentials")
    host = parts.hostname
    if ":" in host:
        host = f"[{host}]"
    if parts.port is not None and parts.port != {"http": 80, "https": 443}[parts.scheme]:
        host += f":{parts.port}"
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS and not key.lower().startswith("utm_")
    )
    return urlunsplit((parts.scheme, host, parts.path.rstrip("/"), urlencode(query), ""))


def parse_date(value: datetime | date | str | int | float) -> datetime:
    """Interpret unzoned official calendar dates as midnight UTC."""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, datetime.min.time())
    else:
        raw = " ".join(str(value).split())
        if re.fullmatch(r"\d{10}(?:\.\d+)?|\d{13}", raw):
            seconds = float(raw) / (1000 if len(raw.split(".")[0]) == 13 else 1)
            return datetime.fromtimestamp(seconds, timezone.utc)
        try:
            dt = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
        except ValueError:
            for fmt in ("%Y%m%d", "%m/%d/%Y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y",
                        "%Y-%m-%d", "%m-%d-%Y", "%b. %d, %Y", "%m/%d/%y"):
                try:
                    dt = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
            else:
                try:
                    dt = parsedate_to_datetime(raw)
                except (ValueError, TypeError, OverflowError, IndexError) as exc:
                    raise ValueError(f"Invalid publication date {raw!r}") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso_utc(value: datetime | date | str | int | float) -> str:
    return parse_date(value).isoformat(timespec="seconds").replace("+00:00", "Z")


def _fingerprint(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()


@dataclass
class Article:
    source: str
    title: str
    url: str
    published_at: str
    content_text: str = ""
    agency_group: str | None = None
    raw_category: str = ""
    source_metadata: dict[str, Any] = field(default_factory=dict)
    attachments: list[dict[str, str]] = field(default_factory=list)
    fetched_at: str = field(default_factory=lambda: iso_utc(datetime.now(timezone.utc)))
    content_truncated: bool = False
    match_tracks: list[str] = field(default_factory=list)
    matched_rules: list[str] = field(default_factory=list)
    ai_summary_zh: str = ""
    ai_reason_zh: str = ""
    native_id: str | None = field(default=None, repr=False)
    ai_title_zh: str = ""
    ai_translation_zh: str = ""
    is_china_related: bool = False
    china_focus_zh: str = ""
    legislative_stage: str = ""
    legislative_stage_label: str = ""
    is_stage_update: bool = False
    id: str = field(init=False)
    agency_label: str = field(init=False)
    article_path: str = field(init=False)
    web_archive_path: str = field(init=False)

    def __post_init__(self) -> None:
        if self.source not in _SOURCES:
            raise ValueError(f"Unknown source {self.source!r}")
        _, fixed, prefix = _SOURCES[self.source]
        group = self.agency_group or fixed
        if (fixed and group != fixed) or (not fixed and group not in FR_AGENCIES.values()):
            raise ValueError(f"Invalid agency_group for {self.source}")
        self.agency_group = group
        self.agency_label = AGENCY_LABELS[group]
        if self.legislative_stage != "" and (
            group != "CONGRESS" or not isinstance(self.legislative_stage, str)
            or self.legislative_stage not in LEGISLATIVE_STAGES
        ):
            raise ValueError(f"Invalid legislative_stage for {self.source}")
        self.legislative_stage_label = LEGISLATIVE_STAGES.get(self.legislative_stage, "")
        if self.legislative_stage and self.bill_ids:
            self.native_id = f"{self.bill_ids[0]}:{self.legislative_stage}"
        self.title = " ".join(self.title.split())
        if not self.title:
            raise ValueError("Empty title")
        self.url = canonical_url(self.url)
        self.published_at = iso_utc(self.published_at)
        self.fetched_at = iso_utc(self.fetched_at)
        key = str(self.native_id).strip() if self.native_id is not None else ""
        stamp = self.published_at[:10].replace("-", "")
        self.id = f"{prefix}-{stamp}-{_fingerprint(key or self.url)[:10]}"
        self.article_path = f"articles/{self.id}.json"
        self.web_archive_path = f"web/{self.id}.html"

    @property
    def bill_ids(self) -> tuple[str, ...]:
        """Use an explicit bill ↔ public-law reference only for the signing milestone."""
        if self.agency_group != "CONGRESS":
            return ()
        bill = self.source_metadata.get("bill_id") or (self.native_id or "").partition(":")[0]
        identifiers = [bill]
        if self.legislative_stage == "SIGNED_INTO_LAW":
            identifiers.extend(self.source_metadata.get(k) for k in ("origin_bill_id", "public_law_id"))
        return tuple(dict.fromkeys(key for key in identifiers if key))

    @property
    def title_hash(self) -> str:
        return _fingerprint(self.title.casefold())

    @property
    def content_excerpt(self) -> str:
        return self.content_text[:400]

    @property
    def content_length(self) -> int:
        return len(self.content_text)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        del data["native_id"]
        return dict(data, content_excerpt=self.content_excerpt, content_length=self.content_length)

    def to_index_item(self) -> dict[str, Any]:
        return {k: v for k, v in self.to_dict().items()
                if k not in {"source_metadata", "attachments", "content_text", "ai_translation_zh"}}


def unique_articles(articles: Iterable[Article]) -> Iterator[Article]:
    """Congress.gov reuses the same page as a bill advances through Congress."""
    seen_ids, seen_urls, seen_titles = set(), set(), set()
    seen_stages: dict[tuple[str, str], Article] = {}
    for item in articles:
        stage = item.legislative_stage
        key = (item.published_at[:10], item.agency_group, item.title_hash, stage)
        milestones = [(bill, stage) for bill in item.bill_ids] if stage else []
        previous = next((seen_stages[k] for k in milestones if k in seen_stages), None)
        if previous is not None:
            # The first copy may be the law text without a bill citation. Retain
            # an explicit cross-reference from the API when both arrive together.
            if stage == "SIGNED_INTO_LAW" and len(item.bill_ids) == 2:
                alias = "origin_bill_id" if previous.source == "govinfo_plaw" else "public_law_id"
                for bill, _ in milestones:
                    if bill not in previous.bill_ids:
                        previous.source_metadata.setdefault(alias, bill)
                        seen_stages[bill, stage] = previous
            continue
        if item.id in seen_ids or (item.url, stage) in seen_urls or key in seen_titles:
            continue
        seen_ids.add(item.id)
        seen_urls.add((item.url, stage))
        seen_titles.add(key)
        for milestone in milestones:
            seen_stages[milestone] = item
        yield item


def deduplicate(articles: Iterable[Article]) -> list[Article]:
    return list(unique_articles(articles))


@dataclass
class RuleResult:
    match_tracks: list[str]
    matched_rules: list[str]
    high_confidence: bool
    gray_zone: bool

    @property
    def matched(self) -> bool:
        return bool(self.match_tracks)
