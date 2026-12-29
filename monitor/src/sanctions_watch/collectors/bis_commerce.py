"""Bureau of Industry and Security press releases embedded in Next.js pages."""

import json
from collections.abc import Iterable

from ..models import Article
from .base import BaseCollector, absolute_url, clean_text, pdf_links, soup


NEWS_URL = "https://www.bis.gov/news-updates"
SHORT_BODY_CHARS = 240


def _page_props(page) -> dict:
    script = page.select_one("script#__NEXT_DATA__")
    if script is None:
        return {}
    return json.loads(script.string)["props"]["pageProps"]


def _tag_names(tags) -> list[str]:
    names = []
    for tag in tags if isinstance(tags, list) else [tags]:
        if isinstance(tag, dict):
            tag = tag.get("name") or tag.get("label") or tag.get("title")
        if isinstance(tag, str) and tag.strip():
            names.append(tag.strip())
    return names


def _processed(node: dict) -> str:
    body = node.get("body") or {}
    return (body.get("processed") or "") if isinstance(body, dict) else ""


def _detail_body(page):
    # Some releases expose only a hydrated Drupal node, others render the article.
    body = page.select_one(".field--name-body, .press-release-body, [itemprop=articleBody]")
    if body:
        return body
    props = _page_props(page)
    for key in ("pressRelease", "node", "newsUpdate"):
        node = props.get(key)
        if isinstance(node, dict) and (html := _processed(node)):
            return soup(html)
    return page.select_one("article") or page.select_one("main") or page


class BISCommerceCollector(BaseCollector):
    sources = ("bis_news",)

    def detail(self, url: str) -> tuple[str, list[dict]]:
        final_url, content = self.get_public(url, **self.source_timeouts("bis_news"))
        body = _detail_body(soup(content))
        links = pdf_links(body, final_url)
        return clean_text(body), links

    def collect_source(self, source: str) -> Iterable[Article]:
        _, content = self.get_public(NEWS_URL, **self.source_timeouts(source))
        page = soup(content)
        for teaser in _page_props(page)["pressReleaseTeasers"]:
            try:
                article = self._release(source, teaser)
            except Exception as exc:
                self.warn(source, exc)
                continue
            if article is not None:
                yield article

    def _release(self, source: str, teaser: dict) -> Article | None:
        date = next((stamp["time"] for key in ("publishedOn", "created", "changed")
                     if isinstance(stamp := teaser.get(key), dict) and stamp.get("time")), None)
        if date is None or not self.in_window(date):
            return None
        path = teaser["path"]
        if isinstance(path, dict):
            path = path.get("alias")
        url = absolute_url(NEWS_URL, path or "")
        title = (teaser.get("title") or "").strip()
        if not title or not url:
            return None

        body = soup(_processed(teaser))
        attachments = pdf_links(body, url)
        content = clean_text(body)
        if len(content) < SHORT_BODY_CHARS:
            try:
                detail_text, links = self.detail(url)
                known = {link["url"] for link in attachments}
                attachments.extend(link for link in links if link["url"] not in known)
                if len(detail_text) > len(content):
                    content = detail_text
            except Exception as exc:
                self.warn(source, exc)

        countries = teaser.get("countryTag")
        topics = teaser.get("newsUpdatesTopic")
        return self.article(
            source, title, url, date, content_text=content,
            raw_category=", ".join(_tag_names(topics)), attachments=attachments,
            source_metadata={
                "countryTag": countries, "country_tags": _tag_names(countries),
                "newsUpdatesTopic": topics,
            },
        )
