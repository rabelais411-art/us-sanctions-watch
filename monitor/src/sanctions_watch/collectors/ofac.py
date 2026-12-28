"""OFAC recent actions and Treasury press releases."""

from collections.abc import Iterator
from html import unescape

from ..models import Article
from .base import BaseCollector, absolute_url, clean_text, empty_or_social, pdf_links, soup

INDEX_URL = "https://ofac.treasury.gov/recent-actions/index.json"
PRESS_URL = "https://home.treasury.gov/news/press-releases"
HEADLINE = "h3.featured-stories__headline"


def _press_rows(page) -> Iterator[dict]:
    headings = page.select(HEADLINE)
    times = page.select("time.datetime")
    for index, heading in enumerate(headings):
        anchor = heading.find("a", href=True)
        if not anchor:
            continue
        # Match inside the same story. A missing date must not shift the list.
        date = None
        for container in heading.parents:
            if len(container.select(HEADLINE, limit=2)) > 1:
                break
            date = container.select_one("time.datetime, time[datetime]")
            if date:
                break
        if not date and len(times) == len(headings):
            date = times[index]
        if date:
            yield {
                "title": anchor.get_text(" ", strip=True),
                "url": anchor["href"],
                "date": date.get("datetime") or date.get_text(strip=True),
                "category_label": "Press Releases",
            }


class OFACCollector(BaseCollector):
    sources = ("ofac_recent", "treasury_press")

    def collect_source(self, source: str) -> Iterator[Article]:
        if source == "ofac_recent":
            base = INDEX_URL
            rows = self.get(base).json()
            if isinstance(rows, dict):
                rows = next((rows[key] for key in ("data", "items", "results", "recent_actions")
                             if key in rows), rows.values())
        else:
            base = PRESS_URL
            rows = _press_rows(soup(self.get(base).text))

        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                date = row.get("date")
                if not self.in_window(date):
                    continue
                url = absolute_url(base, row.get("url") or "")
                title = unescape(row.get("title") or "").strip()
                if not title or not row.get("url") or not url:
                    continue
                metadata = {k: row[k] for k in ("id", "category", "category_label") if k in row}
                content, attachments = self._detail(source, url)
                yield self.article(
                    source, title, url, date, content_text=content,
                    native_id=str(row["id"]) if row.get("id") is not None else None,
                    raw_category=row.get("category_label") or row.get("category") or "",
                    source_metadata=metadata, attachments=attachments,
                )
            except Exception as exc:
                self.warn(source, exc)

    def _detail(self, source: str, url: str) -> tuple[str, list[dict]]:
        try:
            page = soup(self.get(url).text)
            if source == "treasury_press":
                best = "", []
                # Include fields outside the usual article/main/region wrappers.
                for node in reversed(page.select(".field--name-body")):
                    text = clean_text(node)
                    if empty_or_social(text):
                        node.decompose()
                    elif len(text) >= len(best[0]):
                        best = text, pdf_links(node, url)
                if best[0]:
                    return best
                body = page.select_one("article") or page.select_one("div.region-content") or page.select_one("main")
            else:
                body = page.select_one("div.region-content")
            body = body or page.select_one("div.region-content, article, main") or page
            attachments = pdf_links(body, url)
            return clean_text(body), attachments
        except Exception as exc:
            self.warn(source, exc)
            return "", []
