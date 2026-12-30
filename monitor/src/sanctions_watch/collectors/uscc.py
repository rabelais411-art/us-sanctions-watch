"""US-China Economic and Security Review Commission research and timelines."""

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from bs4 import Tag

from ..models import Article, canonical_url
from .base import BaseCollector, absolute_url, clean_text, row_date, soup


_REPORT = re.compile(r"^/(?:research|trade-bulletins|annual-report)/[^/]+", re.I)


def _card_date(card: Tag) -> str:
    for node in card.select("time, [class*=date i], [class*=time i]"):
        if stamp := row_date(node) or node.get("datetime"):
            return stamp
    return ""


def _report_link(card: Tag, listing: str) -> tuple[str, str]:
    host = (urlsplit(listing).hostname or "").removeprefix("www.")
    for selector in ("h2 a, h3 a, h4 a, [class*=title] a", "a[href]"):
        for anchor in card.select(selector):
            url = absolute_url(listing, anchor.get("href", ""))
            parts = urlsplit(url)
            if ((parts.hostname or "").removeprefix("www.") != host or not _REPORT.match(parts.path)
                    or parts.path.lower().endswith(".pdf")):
                continue
            title = anchor.get_text(" ", strip=True)
            if title:
                return title, url
    return "", ""


class USCCCollector(BaseCollector):
    sources = ("uscc_research",)
    detail_selectors = ("article", "main")

    def detail(self, url: str) -> tuple[str, list[dict]]:
        return self.public_detail(url, self.detail_selectors)

    def collect_source(self, source: str) -> Iterable[Article]:
        listing = self.source_config(source)["listing_url"]
        _, data = self.get_public(listing, **self.source_timeouts(source))
        seen = set()
        for card in soup(data).select(".views-row, article"):
            date = _card_date(card)
            if not date or not self.in_window(date):
                continue
            try:
                title, url = _report_link(card, listing)
                if not url or (key := canonical_url(url)) in seen:
                    continue
            except ValueError as exc:
                self.warn(source, exc)
                continue
            seen.add(key)
            teaser = card.select_one("[class*=summary], [class*=teaser], [class*=body], [class*=description], p")
            summary = clean_text(teaser) if teaser else ""
            try:
                body, links = self.detail(url)
            except Exception as exc:
                self.warn(source, exc)
                body, links = "", []
            yield self.article(
                source, title, url, date, content_text=body or summary, attachments=links,
                native_id=f"uscc:{key}", source_metadata={
                    "congress_investigation": True, "congress_report": True, "summary": summary,
                },
            )
