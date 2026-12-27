"""DoD releases. The RSS description remains usable when war.gov blocks HTML."""

from collections.abc import Iterable

import httpx

from ..models import Article
from .base import BaseCollector, absolute_url, clean_text, rss_items, soup


class DoDCollector(BaseCollector):
    sources = ("dod_rss",)

    def __init__(self, *args, fetch_details: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fetch_details = fetch_details

    def _feed(self, url: str) -> tuple[str, bytes]:
        try:
            feed = self.get(url)
        except httpx.ConnectError:
            # Only the public RSS connection can use the optional second TLS stack.
            # Never bypass an injected transport or retry HTTP denials.
            if self.custom_transport:
                raise
            from curl_cffi import requests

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

        description = clean_text(item.get("description", ""))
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
                    detail = clean_text(body)
                    if len(detail) > len(description):
                        content = detail
            except Exception as exc:
                # HTML access is optional. Never discard or shorten the RSS release.
                forbidden = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403
                self._consecutive_403 = self._consecutive_403 + 1 if forbidden else 0
                self.warn(source, exc)

        return self.article(
            source, title, url, date, content_text=content,
            source_metadata={"description": description, "link": url},
        )
