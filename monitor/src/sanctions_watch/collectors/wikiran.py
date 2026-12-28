"""WikIran public investigation pages. Listing dates have month precision."""

from __future__ import annotations

import re
from calendar import monthrange
from datetime import date
from urllib.parse import urlsplit

from ..models import canonical_url
from .base import BaseCollector, absolute_url, clean_text, clean_title, pdf_links, soup

_PATH = re.compile(r"/(?:document/articles|leak)/[^/]+/?$")
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MONTH = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\.?\s+(\d{4})\b"
    r"|(?<!\d)(\d{4})-(0[1-9]|1[0-2])(?:-\d{2}(?:T[\d:.]+Z?)?)?\b", re.I)
_BRAND = re.compile(r"^WikIran\s*[-–—]\s*", re.I)
_NAV = re.compile(r"^\s*Leaks\s*Archives\s*Articles\s*Search\s*", re.I | re.M)


def _month(value: str) -> tuple[int, int] | None:
    match = _MONTH.search(value)
    if not match:
        return None
    if match[1]:
        return int(match[2]), _MONTHS.index(match[1][:3].lower()) + 1
    return int(match[3]), int(match[4])


def _card(anchor):
    """Include adjacent date/summary siblings, stopping before a different story."""
    node = anchor
    while node:
        if node is not anchor and any(
            link["href"] != anchor["href"] and _PATH.search(link["href"].split("?")[0])
            for link in node.select("a[href]")
        ):
            break
        stamp = node.select_one("[datetime], [data-date], [data-published-at]")
        month = _month(str(stamp.attrs)) if stamp else None
        month = month or _month(node.get_text(" ", strip=True))
        if not month:
            month = _month(" ".join(str(v) for k, v in node.attrs.items()
                                    if k.startswith("data-") or k in {"datetime", "title"}))
        if not month:
            month = _month(" ".join(tag["title"] for tag in node.select("[title]")))
        if not month:
            month = _month(" ".join(script.get_text() for script in node.select("script")))
        if month:
            return node, month
        node = node.parent
    return None, None


class WikIranCollector(BaseCollector):
    sources = ("wikiran",)

    def _published(self, month: tuple[int, int]) -> date | None:
        today = self.now.date()
        if not (self.cutoff.year, self.cutoff.month) <= month <= (today.year, today.month):
            return None
        year, number = month
        return min(today, date(year, number, monthrange(year, number)[1]))

    def _listing(self, url: str):
        page = soup(self.get(url).text)
        for anchor in page.select("a[href]"):
            target = absolute_url(url, anchor["href"])
            if not target:
                continue
            parts = urlsplit(target)
            if (parts.hostname != urlsplit(url).hostname or not _PATH.fullmatch(parts.path)
                    or parts.path.rstrip("/").split("/")[-1] in {".", ".."}):
                continue
            card, month = _card(anchor)
            if not month or not (published := self._published(month)):
                continue
            path = parts.path.rstrip("/")
            link = canonical_url(absolute_url(url, path))
            heading = card.select_one("h1, h2, h3, h4, h5, h6, .title, [data-title]")
            title = heading.get_text(" ", strip=True) if heading else ""
            title = title or anchor.get("aria-label") or anchor.get_text(" ", strip=True) or anchor.get("title", "")
            summary = card.select_one(".summary, .description, p")
            summary = summary.get_text(" ", strip=True) if summary else ""
            title = clean_title(_MONTH.sub("", title))
            if title != summary:
                title = title.removesuffix(summary).strip()
            yield link, _BRAND.sub("", title), summary, published

    def detail(self, url: str) -> tuple[str, str, list[dict]]:
        page = soup(self.get(url).text)
        heading = page.select_one("h1") or page.title
        title = _BRAND.sub("", clean_title(heading.get_text(" ", strip=True))) if heading else ""
        meta = page.select_one('meta[name="description"]') or page.select_one('meta[property="og:description"]')
        description = clean_text(meta.get("content", "")) if meta else ""
        root = page.find("article") or page.find("main") or page.body or page
        files = pdf_links(page, url)
        body = _NAV.sub("", clean_text(root))
        body = _BRAND.sub("", body)
        if description and description not in body:
            body = f"{description}\n\n{body}".strip()
        return title, body, files

    def collect_source(self, source: str):
        config = self.source_config(source)
        candidates = {}
        failures = []
        for listing in config["listing_urls"]:
            try:
                for link, title, summary, published in self._listing(listing):
                    if link not in candidates or (title and not candidates[link][0]):
                        candidates[link] = (title, summary, published)
            except Exception as exc:
                failures.append(exc)
                self.warn(source, exc)
        if len(failures) == len(config["listing_urls"]):
            raise failures[-1]
        ordered = sorted(candidates, key=lambda link: candidates[link][2], reverse=True)
        for link in ordered[:2 * config["max_items_per_run"]]:
            title, summary, published = candidates[link]
            try:
                heading, body, files = self.detail(link)
            except Exception as exc:
                self.warn(source, exc)
                heading, body, files = "", "", []
            if not (heading or title):
                continue
            yield self.article(
                source, heading or title, link, published, content_text=body or summary, attachments=files,
                native_id="wikiran:" + urlsplit(link).path,
                source_metadata={"published_month": published.strftime("%Y-%m"), "description": summary},
            )
