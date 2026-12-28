"""DoD releases. The RSS description remains usable when war.gov blocks HTML."""

import re
from collections.abc import Iterable
from io import BytesIO
from urllib.parse import urlsplit

import httpx
from pypdf import PdfReader

from ..models import Article
from .base import BaseCollector, absolute_url, clean_text, pdf_links, rss_items, soup


class DoDCollector(BaseCollector):
    sources = ("dod_rss",)

    def __init__(self, *args, fetch_details: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fetch_details = fetch_details
        self._consecutive_403 = 0

    def _feed(self, url: str) -> tuple[str, bytes]:
        try:
            feed = self.get(url)
        except httpx.ConnectError as original:
            # Only the public RSS connection can use the optional second TLS stack.
            # Never bypass an injected transport or retry HTTP denials.
            if self.custom_transport:
                raise
            try:
                from curl_cffi import requests
            except ImportError:
                raise original from None

            feed = requests.get(url, allow_redirects=True, timeout=25, verify=True)
            feed.raise_for_status()
        return str(feed.url), feed.content

    def collect_source(self, source: str) -> Iterable[Article]:
        self._consecutive_403 = 0
        feed_url, content = self._feed(self.source_config(source)["rss_url"])
        for item in rss_items(content):
            try:
                article = self._release(source, feed_url, item)
            except Exception as exc:
                self.warn(source, exc)
                continue
            if article is not None:
                yield article

    def _release(self, source: str, feed_url: str, item: dict) -> Article | None:
        date = item.get("pubDate")
        title = item.get("title", "").strip()
        url = absolute_url(feed_url, item.get("link", ""))
        if not title or not url or not self.in_window(date):
            return None

        fragment = soup(item.get("description", ""))
        links = pdf_links(fragment, url)
        enclosure = absolute_url(feed_url, item.get("enclosure", ""))
        if enclosure and (urlsplit(enclosure).path.lower().endswith(".pdf")
                          or item.get("enclosure_type", "").lower() == "application/pdf"):
            links.append({"url": enclosure, "label": "PDF"})
        description = clean_text(fragment)
        for href in re.findall(r"https?://[^\s<>\"']+?\.pdf(?:\?[^\s<>\"']*)?(?=[\s,;.)]|$)",
                               description, re.I):
            if pdf_url := absolute_url(url, href):
                links.append({"label": "PDF", "url": pdf_url})
        content, attachments = self.detail(source, title, url, description, links)
        return self.article(
            source, title, url, date, content_text=content, attachments=attachments,
            source_metadata={"description": description, "link": url},
        )

    def detail(self, source: str, title: str, url: str, description: str,
               links: list[dict]) -> tuple[str, list[dict]]:
        content = description
        if self.fetch_details and self._consecutive_403 < 2:
            try:
                response = self.get(url)
                self._consecutive_403 = 0
                page = soup(response.content)
                body = page.select_one(
                    '[itemprop="articleBody"], .article-body, .article-view__body, '
                    '.article-content, .art-body, #article-body, [id$="lblContent"]'
                ) or page.select_one("article, main")
                if body:
                    links.extend(pdf_links(body, str(response.url)))
                    detail = clean_text(body)
                    if len(detail) > len(description):
                        content = detail
            except Exception as exc:
                # HTML access is optional. Never discard or shorten the RSS release.
                forbidden = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403
                self._consecutive_403 = self._consecutive_403 + 1 if forbidden else 0
                self.warn(source, exc)

        files = {}
        for link in links:
            files.setdefault(link["url"], link)
        context = " ".join([title, description, *files, *(link["label"] for link in links)])
        if self.fetch_details and re.search(r"1260h|chinese military compan|military-industrial", context, re.I):
            parts = [content]
            for pdf_url in files:
                try:
                    reader = PdfReader(BytesIO(self.get(pdf_url).content))
                    parts.extend((page.extract_text() or "").strip() for page in reader.pages)
                except Exception as exc:
                    self.warn(source, exc)
            content = "\n\n".join(filter(None, parts))
        return content, list(files.values())
