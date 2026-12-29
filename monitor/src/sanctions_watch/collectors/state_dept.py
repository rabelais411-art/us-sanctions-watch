"""State Department press releases, normally available in full in the RSS feed."""

from collections.abc import Iterable

from ..models import Article, canonical_url
from .base import BaseCollector, absolute_url, clean_text, pdf_links, rss_items, soup


class StateDepartmentCollector(BaseCollector):
    sources = ("state_rss",)

    def detail(self, url: str) -> tuple[str, list[dict]]:
        final_url, content = self.get_public(url)
        page = soup(content)
        body = (page.select_one(".entry-content, .article-body, .wp-block-post-content, [itemprop=articleBody]")
                or page.select_one("article, main") or page)
        links = pdf_links(body, final_url)
        return clean_text(body), links

    def collect_source(self, source: str) -> Iterable[Article]:
        feed_url, xml = self.get_public(self.source_config(source)["rss_url"])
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
        # rss_items strips XML namespace prefixes, including content: and dc:.
        body = soup(item.get("encoded") or item.get("description", ""))
        files = {link["url"]: link for link in pdf_links(body, url)}
        text = clean_text(body)
        if 0 < len(text) < 240:
            try:
                detail, links = self.detail(url)
                files.update((link["url"], link) for link in links)
                if len(detail) > len(text):
                    text = detail
            except Exception as exc:
                self.warn(source, exc)
        guid = item.get("guid", "")
        return self.article(
            source, title, url, date, content_text=text, attachments=list(files.values()),
            native_id=f"state:{guid}" if guid else canonical_url(url),
            raw_category=item.get("category", ""),
            source_metadata={"guid": guid, "creator": item.get("creator", "")},
        )
