"""Shared transport, document cleanup, lookback and source isolation."""

from __future__ import annotations

import inspect
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Iterator
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from html import unescape
from io import BytesIO
from itertools import islice
from typing import Any
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import httpx
from bs4 import BeautifulSoup, Tag
from pypdf import PdfReader

from ..config import Settings, load_config
from ..models import Article, SOURCE_CONFIG, canonical_url, deduplicate, iso_utc, parse_date, unique_articles

logger = logging.getLogger(__name__)
Fetch = Callable[..., httpx.Response | str | bytes | dict | list]


def default_client() -> httpx.Client:
    return httpx.Client(timeout=25.0, headers={
        "User-Agent": "Mozilla/5.0 (compatible; SanctionsWatch/2.0; public notices reader)",
        "Accept": "text/html,application/xhtml+xml,application/json,application/xml;q=0.9,*/*;q=0.8",
    })


def empty_or_social(text: str) -> bool:
    return not text.strip() or (len(text) <= 200 and re.fullmatch(
        r"(?:twitter|facebook|linkedin|share|email|print|\bx\b|[\s,|:/·-])+", text, re.I
    ) is not None)


def soup(html: str | bytes) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def clean_text(value: Tag | bytes | str) -> str:
    """Retain prose, paragraphs and preformatted bill lines, excluding site controls."""
    if isinstance(value, str) and "<" not in value:
        text = unescape(value)
    else:
        root = value if isinstance(value, Tag) else soup(value)
        for noise in root.select("script, style, noscript, template, nav, footer, form, svg, [hidden], "
                                 "[role=navigation], .breadcrumb, .breadcrumbs, .share-buttons, "
                                 ".dropdown-menu, .tooltip, [role=tooltip], .fr-tooltip, "
                                 "#document-headings-tooltip, .printed-page-details, "
                                 ".unprinted-element-details, .social-share, .addtoany_share_save_container"):
            noise.decompose()
        for block in root.find_all(("p", "br", "div", "section", "article", "li", "tr", "blockquote",
                                    "pre", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd")):
            block.insert_before("\n")
            block.insert_after("\n")
        for cell in root.find_all(("td", "th")):
            cell.insert_after(" ")
        # Inline attachment labels can otherwise turn "consent order" into "consent orderPDF".
        for anchor in root.select("a[href]"):
            if re.search(r"\.pdf(?:[?#]|$)", anchor["href"], re.I) or anchor.get("type") == "application/pdf":
                anchor.insert_before(" ")
        text = root.get_text()
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def absolute_url(base: str, href: str) -> str:
    if not isinstance(href, str) or not href.strip() or href.strip().startswith("#"):
        return ""
    try:
        url = urljoin(base, href.strip())
        parts = urlsplit(url)
        if parts.hostname and parts.scheme in {"http", "https"} and parts.username is None:
            return url
    except ValueError:
        pass
    return ""


def _strip_noise(body: Tag, selectors: tuple[str, ...]) -> None:
    if selectors:
        for node in body.select(", ".join(selectors)):
            if node.parent is not None:
                node.decompose()


def pdf_links(root: Tag, base: str) -> list[dict[str, str]]:
    links = {}
    for anchor in root.select("a[href]"):
        url = absolute_url(base, anchor["href"])
        if url and (urlsplit(url).path.lower().endswith(".pdf")
                    or anchor.get("type") == "application/pdf"):
            label = anchor.get_text(" ", strip=True) or "PDF"
            links.setdefault(url, {"label": label, "url": url})
    return list(links.values())


def extract_pdf_text(data: bytes, *, max_bytes: int = 25_000_000, max_pages: int = 120,
                     max_chars: int = 200_000) -> str:
    """Bound parsing separately from the final article size, including page separators."""
    if len(data) > max_bytes:
        raise ValueError("PDF exceeds byte limit")
    if max_pages <= 0 or max_chars <= 0:
        return ""
    parts = []
    remaining = max_chars
    for page in islice(PdfReader(BytesIO(data)).pages, max_pages):
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        if parts:
            remaining -= 2
        parts.append(text[:remaining])
        remaining -= len(text)
        if remaining <= 2:
            break
    return "\n\n".join(parts)


ROW_DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2},? \d{4})\b",
    re.I,
)


def row_date(row: Tag) -> str:
    """Read a dated FinCEN/DOJ listing row, preferring a machine-readable stamp."""
    stamp = row.select_one("time[datetime], [content][property*='date']")
    if stamp:
        return stamp.get("datetime") or stamp.get("content")
    text = " ".join(row.stripped_strings)
    match = ROW_DATE.search(" ".join(text.split()))
    if not match:
        return ""
    return re.sub(r"(\d) (\d{4})$", r"\1, \2", match[0].replace(".", ""))


def clean_title(title: str) -> str:
    return " ".join(unescape(title).split())


def rss_items(xml: bytes) -> Iterator[dict[str, Any]]:
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        # A bare HTML entity outside CDATA is undefined in XML.
        if b"&nbsp;" not in xml:
            raise
        root = ElementTree.fromstring(xml.replace(b"&nbsp;", b"&#160;"))
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] != "item":
            continue
        fields: dict[str, Any] = {"categories": []}
        for node in item:
            tag = node.tag.rsplit("}", 1)[-1]
            value = "".join(node.itertext()).strip()
            if tag == "categories":
                continue
            fields[tag] = clean_title(value) if tag == "title" else value
            if tag == "category" and value:
                fields["categories"].append(clean_title(value))
            elif tag == "enclosure" and node.get("url"):
                fields["enclosure"] = node.get("url")
                fields["enclosure_type"] = node.get("type", "")
        yield fields


def _fetch_response(fetch: Fetch, url: str, options: dict) -> httpx.Response:
    """Accept either fetch(url) with a prepared URL or an HTTPX-style function."""
    request = httpx.Request("GET", url, params=options.get("params"), headers=options.get("headers"))
    try:
        parameters = inspect.signature(fetch).parameters
    except (ValueError, TypeError):
        parameters = {}
    if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        if "params" not in parameters:
            url = str(request.url)
        options = {key: value for key, value in options.items() if key in parameters}
    data = fetch(url, **options)
    if isinstance(data, httpx.Response):
        try:
            data.request
        except RuntimeError:
            data.request = request
        return data
    if isinstance(data, (list, dict)):
        return httpx.Response(200, json=data, request=request)
    return httpx.Response(200, content=data, request=request)


class BaseCollector(ABC):
    sources: tuple[str, ...]

    def __init__(
        self, settings: Settings | None = None, *, fetch: Fetch | None = None,
        client: httpx.Client | None = None, now: datetime | None = None,
    ):
        if client is not None and fetch is not None:
            raise ValueError("Specify either fetch or client")
        self.settings = settings or load_config()
        self.fetch = fetch
        self.client = client
        self.custom_transport = client is not None or fetch is not None
        self._clock = now
        self.now = parse_date(now or datetime.now(timezone.utc))
        self.cutoff = self.now

    def source_config(self, source: str) -> dict:
        return self.settings.rules["sources"][SOURCE_CONFIG[source]]

    def source_timeouts(self, source: str) -> dict[str, float]:
        config = self.source_config(source)
        return {key: config[key + "_seconds"] for key in ("first_timeout", "fallback_timeout")
                if key + "_seconds" in config}

    def warn(self, source: str, exc: Exception) -> None:
        # URLs and response bodies can contain credentials.
        logger.warning("%s: %s", source, type(exc).__name__)

    def get(self, url: str, **options: Any) -> httpx.Response:
        if self.fetch is not None:
            response = _fetch_response(self.fetch, url, options)
        else:
            options.setdefault("follow_redirects", True)
            response = self.client.get(url, **options)
        response.raise_for_status()
        return response

    def get_public(self, url: str, *, first_timeout: float = 12.0,
                   fallback_timeout: float = 20.0) -> tuple[str, bytes]:
        """Try a second TLS stack only for public URLs on the default transport."""
        try:
            response = self.get(url, timeout=first_timeout)
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as original:
            if self.custom_transport:
                raise
            try:
                from curl_cffi import requests
            except ImportError:
                raise original from None
            response = requests.get(url, impersonate="chrome", allow_redirects=True,
                                    timeout=fallback_timeout, verify=True)
            response.raise_for_status()
        return str(response.url), response.content

    def get_prefix(self, url: str, byte_limit: int, *, marker: bytes = b"",
                   content_limit: int | None = None) -> bytes:
        """Start at the opening tag containing marker, even if split across chunks."""
        take = min(byte_limit, content_limit) if content_limit is not None else byte_limit
        stream = (nullcontext(self.get(url)) if self.fetch is not None
                  else self.client.stream("GET", url, follow_redirects=True))
        with stream as response:
            response.raise_for_status()
            buffer = bytearray()
            tail = b""
            scan_remaining = max(4 * byte_limit, 1_048_576)
            # Use the incoming chunk boundaries. Rechunking may request data past the limit.
            for chunk in response.iter_bytes():
                if marker:
                    size = len(chunk)
                    chunk = tail + chunk
                    pos = chunk.find(marker, 0, len(tail) + scan_remaining)
                    if pos < 0:
                        scan_remaining -= size
                        if scan_remaining <= 0:
                            break
                        # Retain only a partial marker and room for its opening tag.
                        tail = chunk[-(len(marker) + 1024):]
                        continue
                    start = chunk.rfind(b"<", max(0, pos - 1024), pos)
                    chunk = chunk[start if start >= 0 else pos:]
                    marker = b""
                buffer.extend(chunk[:take - len(buffer)])
                if len(buffer) == take:
                    break
            return bytes(buffer)

    def public_detail(
        self, url: str, selectors: tuple[str, ...], *, fallback_page: bool = False,
        noise_selectors: tuple[str, ...] = (),
    ) -> tuple[str, list[dict]]:
        final_url, content = self.get_public(url, **self.source_timeouts(self.sources[0]))
        page = soup(content)
        for selector in selectors:
            if body := page.select_one(selector):
                break
        else:
            if not fallback_page:
                return "", []
            body = page
        _strip_noise(body, noise_selectors)
        links = pdf_links(body, final_url)
        return clean_text(body), links

    def in_window(self, value: Any) -> bool:
        try:
            day = parse_date(value).date()
        except (ValueError, TypeError, OSError, OverflowError):
            return False
        return self.cutoff.date() <= day <= self.now.date()

    def article_in_window(self, article: Article) -> bool:
        return self.in_window(article.published_at)

    def article(
        self, source: str, title: str, url: str, published_at: Any, *,
        content_text: str = "", raw_category: str = "", source_metadata: dict | None = None,
        attachments: list[dict[str, str]] | None = None, native_id: str | None = None,
        agency_group: str | None = None, legislative_stage: str = "",
    ) -> Article:
        limit = self.settings.rules["general"]["max_content_chars"]
        truncated = len(content_text) > limit
        if truncated:
            note = f"\n\n[官方全文] {url}"
            # Very small test/custom caps cannot fit a URL. The Article URL is always available.
            if len(note) < limit:
                content_text = content_text[:limit - len(note)].rstrip() + note
            else:
                content_text = content_text[:limit]
        return Article(
            source, title, url, iso_utc(published_at), agency_group=agency_group,
            content_text=content_text, raw_category=raw_category, source_metadata=source_metadata or {},
            attachments=attachments or [], native_id=native_id, fetched_at=iso_utc(self.now),
            content_truncated=truncated, legislative_stage=legislative_stage,
        )

    @abstractmethod
    def collect_source(self, source: str) -> Iterable[Article]:
        """Yield eligible articles from one of this collector's named sources."""

    def collect(
        self, since_days: int | None = None, *, sources: Iterable[str] | None = None,
        errors_out: dict[str, str] | None = None,
    ) -> list[Article]:
        """Use inclusive UTC calendar dates, as many upstream feeds only provide a date."""
        if since_days is None:
            since_days = self.settings.rules["general"]["default_lookback_days"]
        if type(since_days) is not int or since_days < 0:
            raise ValueError("since_days must be a nonnegative integer")
        self.now = parse_date(self._clock or datetime.now(timezone.utc))
        self.cutoff = self.now - timedelta(days=since_days)
        selected = set(self.sources if sources is None else sources)
        active = [s for s in self.sources if s in selected and self.source_config(s)["enabled"]]
        if not active:
            return []
        articles = []
        original = self.client
        transport = (default_client() if original is None and self.fetch is None
                     else nullcontext(original))
        try:
            with transport as self.client:
                for source in active:
                    try:
                        limit = self.source_config(source)["max_items_per_run"]
                        recent = (a for a in self.collect_source(source) if self.article_in_window(a))
                        articles.extend(islice(unique_articles(recent), limit))
                    except Exception as exc:
                        if errors_out is not None:
                            errors_out[source] = type(exc).__name__
                        self.warn(source, exc)
        finally:
            self.client = original
        return deduplicate(articles)


class FullTextRSSCollector(BaseCollector):
    """Public articles with either inline WordPress content or a linked full text."""

    native_prefix: str
    detail_selectors: tuple[str, ...]
    noise_selectors: tuple[str, ...] = ()
    inline_content = True
    fallback_page = False

    def needs_detail(self, title: str, text: str) -> bool:
        return not self.inline_content or 0 < len(text) < 240

    def normalize_content(self, text: str) -> str:
        return text

    def detail(self, url: str) -> tuple[str, list[dict]]:
        return self.public_detail(url, self.detail_selectors, fallback_page=self.fallback_page,
                                  noise_selectors=self.noise_selectors)

    def collect_source(self, source: str) -> Iterable[Article]:
        feed_url, xml = self.get_public(self.source_config(source)["rss_url"], **self.source_timeouts(source))
        for item in rss_items(xml):
            try:
                article = self._release(source, feed_url, item)
            except Exception as exc:
                self.warn(source, exc)
                continue
            if article is not None:
                yield article

    def _release(self, source: str, feed_url: str, item: dict) -> Article | None:
        title = item.get("title")
        date = item.get("pubDate") or item.get("date")
        url = absolute_url(feed_url, item.get("link", ""))
        if not title or not url or not self.in_window(date):
            return None
        embedded = item.get("encoded") if self.inline_content else None
        body = soup(embedded or item.get("description", ""))
        _strip_noise(body, self.noise_selectors)
        files = {link["url"]: link for link in pdf_links(body, url)}
        enclosure = absolute_url(feed_url, item.get("enclosure", ""))
        if enclosure and (urlsplit(enclosure).path.lower().endswith(".pdf")
                          or item.get("enclosure_type", "").lower() == "application/pdf"):
            files.setdefault(enclosure, {"url": enclosure, "label": "PDF"})
        text = clean_text(body)
        if self.needs_detail(title, text):
            try:
                detail, links = self.detail(url)
                files.update((link["url"], link) for link in links)
                if detail and (not self.inline_content or len(detail) > len(text)):
                    text = detail
            except Exception as exc:
                self.warn(source, exc)
        guid = item.get("guid", "")
        metadata = {"guid": guid}
        if self.inline_content:
            metadata["creator"] = item.get("creator", "")
        if item.get("categories") or not self.inline_content:
            metadata["categories"] = item.get("categories", [])
        return self.article(
            source, title, url, date, content_text=self.normalize_content(text), attachments=list(files.values()),
            native_id=f"{self.native_prefix}:{guid}" if guid else canonical_url(url),
            raw_category=item.get("category", ""), source_metadata=metadata,
        )
