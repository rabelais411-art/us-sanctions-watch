"""Joint National Security Division and Department of Justice release index."""

import re
from collections.abc import Iterable

from ..models import Article, canonical_url
from .base import BaseCollector, absolute_url, clean_text, pdf_links, row_date, rss_items, soup


_DETAIL = re.compile(
    r"\b(?:sanction|IEEPA\b|ECRA\b|AECA\b|ITAR\b|smuggl|evas|evad|forfeit|seiz|(?:re)?export|(?:micro)?chip|"
    r"semiconductor|drone|iran|russia|north korea|dprk\b|china\b|chinese|prc\b|hong kong|"
    r"fara\b|14117\b|sensitive.*data\b|strike force\b)",
    re.I | re.S,
)
_RELEASE_LINK = 'a[href*="/opa/pr/"]'


def _nsd_items(html: bytes) -> Iterable[dict]:
    for link in soup(html).select(_RELEASE_LINK):
        # Walk past nested title wrappers, without borrowing another release's date.
        for row in link.parents:
            if row.name in {"body", "html", "[document]"}:
                break
            if any(other["href"] != link["href"] for other in row.select(_RELEASE_LINK)):
                break
            if stamp := row_date(row):
                description = row.select_one(".field--name-field-teaser, .views-field-body, .summary, p")
                yield {
                    "title": link.get_text(" ", strip=True), "link": link["href"], "date": stamp,
                    "description": description.get_text(" ", strip=True) if description else "",
                }
                break


class DOJCollector(BaseCollector):
    sources = ("doj_news",)

    @staticmethod
    def needs_detail(title: str, summary: str) -> bool:
        return bool(_DETAIL.search(title) or _DETAIL.search(summary))

    def detail(self, url: str) -> tuple[str, list[dict]]:
        return self.public_detail(url, (
            ".field--name-field-body", ".field_body", '[property="content:encoded"]', "article", "main",
        ))

    def collect_source(self, source: str) -> Iterable[Article]:
        config = self.source_config(source)
        releases = {}
        failures = []
        for key, parse in (("nsd_url", _nsd_items), ("rss_url", rss_items)):
            try:
                base, data = self.get_public(config[key], **self.source_timeouts(source))
                rows = list(parse(data))
            except Exception as exc:
                failures.append(exc)
                continue
            for row in rows:
                date = row.get("pubDate") or row.get("date")
                title = row.get("title")
                link = absolute_url(base, row.get("link", ""))
                if not title or not link or not self.in_window(date):
                    continue
                try:
                    url = canonical_url(link)
                except ValueError as exc:
                    self.warn(source, exc)
                    continue
                # NSD is listed first. Enrich the same release with the RSS lead
                # before deciding whether to make a single detail request.
                previous = releases.get(url, {})
                releases[url] = {
                    "title": previous.get("title", title), "date": date,
                    "summary": row.get("description") or previous.get("summary", ""),
                    "rss_title": title,
                }
        if len(failures) == 2:
            raise failures[-1]
        for exc in failures:
            self.warn(source, exc)

        for url, row in releases.items():
            body = soup(row["summary"])
            files = {link["url"]: link for link in pdf_links(body, url)}
            text = clean_text(body)
            if self.needs_detail(row["title"] + " " + row["rss_title"], text):
                try:
                    detail, links = self.detail(url)
                    files.update((link["url"], link) for link in links)
                    text = detail or text
                except Exception as exc:
                    self.warn(source, exc)
            yield self.article(source, row["title"], url, row["date"], content_text=text,
                               attachments=list(files.values()))
