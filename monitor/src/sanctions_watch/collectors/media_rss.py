"""Public media feeds and optional NYT Article Search summaries."""

from __future__ import annotations

import re
from collections.abc import Iterator
from urllib.parse import urlsplit
from xml.etree import ElementTree

from ..models import Article, canonical_url, deduplicate
from .base import BaseCollector, clean_text, clean_title

NYT_SEARCH_URL = "https://api.nytimes.com/svc/search/v2/articlesearch.json"
_NYT_FILTER = (
    '(body:("China" OR "Chinese" OR "Hong Kong" OR "Macau" OR "Macao" OR "PRC" OR "ICBC" '
    'OR "BoCom" OR "CIPS" OR "Huawei" OR "SMIC") OR glocations:("China" OR "Hong Kong" OR "Macau")) AND '
    '(body:("sanctions" OR "sanctioned" OR "sanctions evasion" OR "entity list" OR "blacklist" '
    'OR "shadow fleet" OR "front company" OR "OFAC" OR "SDN" OR "1260H" OR "UFLPA") '
    'OR subject:("Embargoes and Sanctions")) AND '
    'body:("Russia" OR "Russian" OR "Iran" OR "Iranian" OR "North Korea" OR "DPRK" OR "bank" '
    'OR "banks" OR "banking" OR "lender" OR "payments" OR "ICBC" OR "BoCom" OR "CIPS" '
    'OR "company" OR "companies" OR "firm" OR "entities" OR "refinery" OR "shipping" OR "tanker" '
    'OR "supplier" OR "manufacturer" OR "Huawei" OR "SMIC")'
)


def rich_rss_items(xml: bytes) -> Iterator[dict]:
    """Use direct RSS children only. Atom and Media RSS reuse several local names."""
    root = ElementTree.fromstring(xml.replace(b"&nbsp;", b"&#160;"))
    if root.tag not in {"rss", "channel", "item"} and root.find(".//item") is None:
        raise ValueError("Expected RSS document")
    for item in root.iter("item"):
        fields = {"categories": []}
        for node in item:
            tag = node.tag
            value = "".join(node.itertext()).strip()
            if tag == "category" and value:
                fields["categories"].append(clean_title(value))
            elif tag == "{http://purl.org/dc/elements/1.1/}creator":
                fields["creator"] = clean_title(value)
            elif tag in {"title", "link", "description", "pubDate", "guid"}:
                fields[tag] = value
        fields["title"] = clean_title(fields.get("title", ""))
        fields["description"] = clean_text(fields.get("description", ""))
        yield fields


class MediaCollector(BaseCollector):
    sources = ("ft_rss", "nyt_rss", "nyt_api", "bloomberg_rss", "scmp_rss")

    def _rss(self, source: str) -> list[Article]:
        articles = []
        urls = self.source_config(source)["feed_urls"]
        failures = []
        for url in urls:
            try:
                rows = list(rich_rss_items(self.get(url).content))
            except Exception as exc:
                self.warn(source, exc)
                failures.append(exc)
                continue
            for row in rows:
                if not row["title"] or not self.in_window(row.get("pubDate")):
                    continue
                try:
                    link = canonical_url(row.get("link", ""))
                except ValueError:
                    continue
                metadata = {"paywalled": True, "content_scope": "rss_summary"}
                native_id = None
                if source in {"ft_rss", "bloomberg_rss"}:
                    guid = row.get("guid", "")
                    metadata["guid"] = guid
                    native_id = f"{source.removesuffix('_rss')}:{guid}" if guid else link
                elif source == "scmp_rss":
                    match = re.search(r"/article/(\d+)(?:/|$)", urlsplit(link).path)
                    metadata["article_id"] = match[1] if match else ""
                    native_id = f"scmp:{match[1]}" if match else link
                else:
                    metadata["categories"] = row["categories"]
                articles.append(self.article(
                    source, row["title"], link, row["pubDate"], content_text=row["description"],
                    raw_category=" · ".join(row["categories"][:5]), native_id=native_id,
                    source_metadata=metadata,
                ))
        if len(failures) == len(urls):
            raise failures[-1]
        # Merge channel copies before BaseCollector applies the per-source cap.
        return deduplicate(articles)

    def _nyt_search(self) -> list[Article]:
        if not self.settings.nyt_api_key:
            return []
        response = self.get(NYT_SEARCH_URL, params={
            "api-key": self.settings.nyt_api_key,
            "begin_date": self.cutoff.strftime("%Y%m%d"),
            "sort": "newest", "fq": _NYT_FILTER,
        }, follow_redirects=False)
        articles = []
        for doc in response.json()["response"]["docs"]:
            title = clean_title((doc.get("headline") or {}).get("main") or "")
            if not title or not self.in_window(doc.get("pub_date")):
                continue
            try:
                link = canonical_url(doc.get("web_url") or "")
            except ValueError:
                continue
            summaries = [clean_text(doc.get(key) or "") for key in ("abstract", "lead_paragraph", "snippet")]
            categories = list(dict.fromkeys(
                clean_title(k["value"]) for k in doc.get("keywords") or [] if k.get("value")))
            articles.append(self.article(
                "nyt_api", title, link, doc["pub_date"],
                content_text="\n\n".join(dict.fromkeys(filter(None, summaries))),
                raw_category=" · ".join(categories[:5]),
                source_metadata={"paywalled": True, "content_scope": "api_summary", "categories": categories},
            ))
        return deduplicate(articles)

    def collect_source(self, source: str) -> list[Article]:
        return self._nyt_search() if source == "nyt_api" else self._rss(source)
