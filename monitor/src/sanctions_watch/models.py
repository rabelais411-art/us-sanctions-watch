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
    "WHITEHOUSE": "白宫 / 总统令",
    "OFAC": "财政部 OFAC",
    "FINCEN": "财政部 FinCEN",
    "STATE": "美国国务院",
    "DOD": "美国国防部",
    "COMMERCE": "商务部 / BIS",
    "DOJ": "美国司法部 / NSD",
    "DHS": "国土安全部 / UFLPA",
    "OCC": "货币监理署 OCC",
    "FED": "美联储 FRB",
    "WIKIRAN": "WikIran 调查",
    "KHARON": "Kharon 制裁情报",
    "IRANWATCH": "Iran Watch 调查",
    "C4ADS": "C4ADS 开源调查",
    "OCCRP": "OCCRP 跨国调查",
    "ICIJ": "ICIJ 跨国调查",
    "THEINSIDER": "The Insider 调查",
    "TRMLABS": "TRM Labs 调查",
    "CHAINALYSIS": "Chainalysis 调查",
    "SAYARI": "Sayari 调查",
    "FT": "金融时报 FT",
    "NYT": "纽约时报 NYT",
    "BLOOMBERG": "彭博 Bloomberg",
    "SCMP": "南华早报 SCMP",
}
AGENCY_SHORT_LABELS = {
    "CONGRESS": "国会", "WHITEHOUSE": "白宫", "OFAC": "OFAC", "FINCEN": "FinCEN",
    "STATE": "国务院", "DOD": "国防部", "COMMERCE": "BIS", "DOJ": "司法部",
    "DHS": "国土部", "OCC": "OCC", "FED": "美联储",
    "WIKIRAN": "WikIran", "KHARON": "Kharon",
    "IRANWATCH": "IranWatch", "C4ADS": "C4ADS", "OCCRP": "OCCRP",
    "ICIJ": "ICIJ", "THEINSIDER": "The Insider",
    "TRMLABS": "TRM Labs", "CHAINALYSIS": "Chainalysis", "SAYARI": "Sayari",
    "FT": "FT", "NYT": "NYT", "BLOOMBERG": "彭博", "SCMP": "SCMP",
}
BANK_REGULATOR_AGENCIES = frozenset({"OCC", "FED"})
CONGRESS_INVESTIGATIONS = frozenset({"house_ccp_rss", "uscc_research"})
OSINT_AGENCIES = frozenset({"WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER",
                            "TRMLABS", "CHAINALYSIS", "SAYARI"})
MEDIA_AGENCIES = frozenset({"FT", "NYT", "BLOOMBERG", "SCMP"})
EXTERNAL_AGENCIES = OSINT_AGENCIES | MEDIA_AGENCIES
OFFICIAL_AGENCIES = frozenset(AGENCY_LABELS) - EXTERNAL_AGENCIES
_ARTICLE_ID_RE = re.compile(r"^[a-z0-9-]+-\d{8}-[a-f0-9]{10}$", re.ASCII)
_COVERAGE_RELATIONS = frozenset({"coverage", "prior_report"})


def source_authority_tier(item: Any) -> int:
    """1=official primary release, 2=congress investigation / OSINT, 3=commercial media."""
    source = item.source if isinstance(item, Article) else item.get("source", "")
    group = item.agency_group if isinstance(item, Article) else item.get("agency_group", "")
    if group in MEDIA_AGENCIES:
        return 3
    if group in OSINT_AGENCIES or source in CONGRESS_INVESTIGATIONS:
        return 2
    return 1


def normalize_coverage_entry(entry: dict[str, Any]) -> dict[str, str]:
    """Validate and normalize a single attached coverage record."""
    if not isinstance(entry, dict):
        raise ValueError("Invalid related_coverage entry")
    entry_id = str(entry.get("id") or "").strip()
    if not _ARTICLE_ID_RE.fullmatch(entry_id):
        raise ValueError("Invalid related_coverage id")
    url = canonical_url(str(entry.get("url") or ""))
    source = str(entry.get("source") or "").strip()
    group = str(entry.get("agency_group") or "").strip()
    if group not in AGENCY_LABELS:
        raise ValueError("Invalid related_coverage agency_group")
    relation = str(entry.get("relation") or "coverage").strip()
    if relation not in _COVERAGE_RELATIONS:
        raise ValueError("Invalid related_coverage relation")
    title = " ".join(str(entry.get("title") or "").split())
    if not title:
        raise ValueError("Empty related_coverage title")
    return {
        "id": entry_id,
        "source": source,
        "agency_group": group,
        "agency_label": str(entry.get("agency_label") or AGENCY_LABELS[group]).strip(),
        "title": title[:300],
        "ai_title_zh": " ".join(str(entry.get("ai_title_zh") or "").split())[:240],
        "url": url,
        "published_at": iso_utc(entry.get("published_at") or datetime.now(timezone.utc)),
        "ai_summary_zh": " ".join(str(entry.get("ai_summary_zh") or "").split())[:320],
        "relation": relation,
    }


def make_related_coverage_entry(article: Article, *, relation: str = "coverage") -> dict[str, str]:
    summary = article.ai_summary_zh.strip() or article.content_excerpt[:240]
    return normalize_coverage_entry({
        "id": article.id,
        "source": article.source,
        "agency_group": article.agency_group,
        "agency_label": article.agency_label,
        "title": article.title,
        "ai_title_zh": article.ai_title_zh,
        "url": article.url,
        "published_at": article.published_at,
        "ai_summary_zh": summary,
        "relation": relation,
    })


def merge_related_coverage(
    existing: Iterable[dict[str, Any]], incoming: Iterable[dict[str, Any]], *, limit: int = 15,
) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    for raw in (*existing, *incoming):
        try:
            item = normalize_coverage_entry(raw)
        except ValueError:
            continue
        if item["id"] in seen_ids or item["url"] in seen_urls:
            continue
        seen_ids.add(item["id"])
        seen_urls.add(item["url"])
        merged.append(item)
        if len(merged) >= limit:
            break
    return merged
FR_AGENCIES = {
    "executive-office-of-the-president": "WHITEHOUSE",
    "foreign-assets-control-office": "OFAC",
    "investment-security-office": "OFAC",
    "financial-crimes-enforcement-network": "FINCEN",
    "state-department": "STATE",
    "defense-department": "DOD",
    "industry-and-security-bureau": "COMMERCE",
    "justice-department": "DOJ",
    "u-s-customs-and-border-protection": "DHS",
    "homeland-security-department": "DHS",
    "commerce-department": "COMMERCE",
}
# source -> (rules.yaml key, agency, stable filename prefix)
_SOURCES = {
    "whitehouse_rss": ("whitehouse_rss", "WHITEHOUSE", "whitehouse"),
    "ofac_recent": ("ofac_recent", "OFAC", "ofac"),
    "treasury_press": ("treasury_press", "OFAC", "treasury"),
    "fincen_advisories": ("fincen", "FINCEN", "fincen-advisories"),
    "fincen_press": ("fincen", "FINCEN", "fincen-press"),
    "fincen_enforcement": ("fincen", "FINCEN", "fincen-enforcement"),
    "state_rss": ("state_rss", "STATE", "state"),
    "dod_rss": ("dod_rss", "DOD", "dod"),
    "bis_news": ("bis_news", "COMMERCE", "bis"),
    "occ_rss": ("occ_rss", "OCC", "occ"),
    "fed_enforcement_rss": ("fed_enforcement_rss", "FED", "fed"),
    "doj_news": ("doj_news", "DOJ", "doj"),
    "doj_api": ("doj_api", "DOJ", "doj-api"),
    "federal_register": ("federal_register", None, "fr"),
    "govinfo_bills": ("congress", "CONGRESS", "govinfo"),
    "govinfo_plaw": ("congress", "CONGRESS", "govinfo-plaw"),
    "congress_api": ("congress", "CONGRESS", "congress"),
    "house_ccp_rss": ("house_ccp_rss", "CONGRESS", "house-ccp"),
    "uscc_research": ("uscc_research", "CONGRESS", "uscc"),
    "wikiran": ("wikiran", "WIKIRAN", "wikiran"),
    "kharon_rss": ("kharon_rss", "KHARON", "kharon"),
    "iranwatch_rss": ("iranwatch_rss", "IRANWATCH", "iranwatch"),
    "c4ads_rss": ("c4ads_rss", "C4ADS", "c4ads"),
    "occrp_rss": ("occrp_rss", "OCCRP", "occrp"),
    "icij_rss": ("icij_rss", "ICIJ", "icij"),
    "theinsider_rss": ("theinsider_rss", "THEINSIDER", "theinsider"),
    "trmlabs_rss": ("trmlabs_rss", "TRMLABS", "trmlabs"),
    "chainalysis_rss": ("chainalysis_rss", "CHAINALYSIS", "chainalysis"),
    "sayari_rss": ("sayari_rss", "SAYARI", "sayari"),
    "ft_rss": ("ft_rss", "FT", "ft"),
    "nyt_rss": ("nyt_rss", "NYT", "nyt"),
    "nyt_api": ("nyt_rss", "NYT", "nyt-api"),
    "bloomberg_rss": ("bloomberg_rss", "BLOOMBERG", "bloomberg"),
    "scmp_rss": ("scmp_rss", "SCMP", "scmp"),
}
SOURCE_LABELS: dict[str, str] = {
    "whitehouse_rss": "白宫官网",
    "ofac_recent": "财政部 OFAC 官网",
    "treasury_press": "美国财政部新闻稿",
    "fincen_advisories": "FinCEN 官网提示与警报",
    "fincen_press": "FinCEN 官网新闻稿",
    "fincen_enforcement": "FinCEN 官网执法公告",
    "state_rss": "美国国务院官网",
    "dod_rss": "美国国防部官网",
    "bis_news": "商务部 BIS 官网",
    "occ_rss": "货币监理署 OCC 官网",
    "fed_enforcement_rss": "美联储官网执法公告",
    "doj_news": "美国司法部官网",
    "doj_api": "美国司法部全美检方接口",
    "federal_register": "美国联邦公报",
    "govinfo_bills": "GovInfo 美国国会法案库",
    "govinfo_plaw": "GovInfo 美国国会公法库",
    "congress_api": "Congress.gov 国会立法接口",
    "house_ccp_rss": "众议院涉华特设委官网",
    "uscc_research": "USCC 官网研究报告",
    "wikiran": "WikIran 官网",
    "kharon_rss": "Kharon 官网",
    "iranwatch_rss": "Iran Watch 官网",
    "c4ads_rss": "C4ADS 官网",
    "occrp_rss": "OCCRP 官网",
    "icij_rss": "ICIJ 官网",
    "theinsider_rss": "The Insider 官网",
    "trmlabs_rss": "TRM Labs 官网",
    "chainalysis_rss": "Chainalysis 官网",
    "sayari_rss": "Sayari 官网",
    "ft_rss": "金融时报 FT RSS",
    "nyt_rss": "纽约时报 NYT RSS",
    "nyt_api": "纽约时报检索接口",
    "bloomberg_rss": "彭博 Bloomberg RSS",
    "scmp_rss": "南华早报 SCMP RSS",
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
    ft = host == "ft.com" or host.endswith(".ft.com")
    if ":" in host:
        host = f"[{host}]"
    if parts.port is not None and parts.port != {"http": 80, "https": 443}[parts.scheme]:
        host += f":{parts.port}"
    query = sorted(
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() not in _TRACKING_PARAMS and not key.lower().startswith("utm_")
        and not (ft and key.lower().startswith("syn-"))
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
    related_coverage: list[dict[str, str]] = field(default_factory=list)
    story_parent_id: str = ""
    story_update_note_zh: str = ""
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
            not self.is_congress_bill or not isinstance(self.legislative_stage, str)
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
        if self.story_parent_id:
            self.story_parent_id = self.story_parent_id.strip()
            if not _ARTICLE_ID_RE.fullmatch(self.story_parent_id):
                raise ValueError("Invalid story_parent_id")
        if self.related_coverage:
            self.related_coverage = merge_related_coverage([], self.related_coverage, limit=50)

    @property
    def fr_document_number(self) -> str:
        if self.source != "federal_register":
            return ""
        return str(self.source_metadata.get("document_number") or "").strip()

    @property
    def is_congress_bill(self) -> bool:
        return self.agency_group == "CONGRESS" and self.source not in CONGRESS_INVESTIGATIONS

    @property
    def bill_ids(self) -> tuple[str, ...]:
        """Use an explicit bill ↔ public-law reference only for the signing milestone."""
        if not self.is_congress_bill:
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
        item = {k: v for k, v in self.to_dict().items()
                if k not in {"source_metadata", "attachments", "content_text", "ai_translation_zh",
                             "related_coverage"}}
        item["related_coverage_count"] = len(self.related_coverage)
        return item


_FORWARD = re.compile(r"^(?:(?:(?:treasury|fincen|ofac) )?press release|fincen|ofac|treasury)\s*[:：]\s*")


def normalized_title_key(title: str) -> str:
    text = " ".join(title.casefold().split())
    while match := _FORWARD.match(text):
        text = text[match.end():]
    return text or title.casefold()


def treasury_key(article: Article) -> str | None:
    if article.agency_group in ("OFAC", "FINCEN"):
        return _fingerprint(article.published_at[:10] + "\n" + normalized_title_key(article.title))
    return None


def _same_record(previous: Article, incoming: Article) -> bool:
    return not (previous.fr_document_number and incoming.fr_document_number
                and previous.fr_document_number != incoming.fr_document_number)


def _unique(articles: Iterable[Article], batch: list[Article] | None) -> Iterator[Article]:
    """Congress.gov reuses the same page as a bill advances through Congress."""
    seen: dict[tuple, list[int]] = {}
    items: list[Article] = [] if batch is None else batch
    for item in articles:
        stage = item.legislative_stage
        keys = [("stage", bill, stage) for bill in item.bill_ids if stage]
        if number := item.fr_document_number:
            keys.append(("fr_doc", number))
        keys.extend([("id", item.id), ("url", item.url, stage),
                     ("title", item.published_at[:10], item.agency_group, item.title_hash, stage)])
        if key := treasury_key(item):
            keys.append(("treasury", key))
        if item.source in {"ft_rss", "bloomberg_rss"} and (guid := item.source_metadata.get("guid")):
            keys.append((f"{item.agency_group.lower()}_guid", guid))
        if item.source == "scmp_rss" and (article_id := item.source_metadata.get("article_id")):
            keys.append(("scmp_article_id", article_id))
        index = next((idx for k in keys for idx in seen.get(k, ()) if _same_record(items[idx], item)), None)
        if index is not None:
            previous = items[index]
            # A Congress.gov summary can be longer than the complete GovInfo text
            # simply because it appends an action line. Prefer the official text.
            summary = (previous.source in {"govinfo_bills", "govinfo_plaw"}
                       and previous.content_text and item.source == "congress_api")
            nyt = previous.agency_group == item.agency_group == "NYT" and previous.url == item.url
            replace = (batch is not None and (nyt or previous.content_length < 80)
                       and previous.content_length < item.content_length and not summary)
            if batch is not None and previous.source == item.source == "federal_register":
                was_pi = previous.source_metadata.get("public_inspection") is True
                if was_pi != (item.source_metadata.get("public_inspection") is True):
                    replace = was_pi
            winner, other = (item, previous) if replace else (previous, item)
            if nyt:
                categories = list(dict.fromkeys(
                    tag for row in (previous, item) for tag in row.source_metadata.get("categories", [])))
                winner.source_metadata["categories"] = categories
                winner.raw_category = " · ".join(categories[:5])
            # The first copy may be the law text without a bill citation. Retain
            # an explicit cross-reference from the API when both arrive together.
            if stage == "SIGNED_INTO_LAW" and set(winner.bill_ids).intersection(other.bill_ids):
                alias = "origin_bill_id" if winner.source == "govinfo_plaw" else "public_law_id"
                for bill in other.bill_ids:
                    if bill not in winner.bill_ids:
                        winner.source_metadata.setdefault(alias, bill)
                        seen.setdefault(("stage", bill, stage), []).append(index)
            if replace:
                items[index] = winner
                for k in keys:
                    bucket = seen.setdefault(k, [])
                    if index not in bucket:
                        bucket.append(index)
            continue
        new_index = len(items)
        for k in keys:
            seen.setdefault(k, []).append(new_index)
        items.append(item)
        yield item


def unique_articles(articles: Iterable[Article]) -> Iterator[Article]:
    return _unique(articles, None)


def deduplicate(articles: Iterable[Article]) -> list[Article]:
    batch: list[Article] = []
    for _ in _unique(articles, batch):
        pass
    return batch


@dataclass
class RuleResult:
    match_tracks: list[str]
    matched_rules: list[str]
    high_confidence: bool
    gray_zone: bool

    @property
    def matched(self) -> bool:
        return bool(self.match_tracks)
