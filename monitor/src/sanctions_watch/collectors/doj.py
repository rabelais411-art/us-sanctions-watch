"""Joint National Security Division and Department of Justice release index."""

import re
from collections.abc import Iterable
from datetime import datetime, timezone

from ..models import Article, canonical_url, parse_date
from .base import BaseCollector, absolute_url, clean_text, pdf_links, row_date, rss_items, soup


_DETAIL = re.compile(
    r"\b(?:sanction|IEEPA\b|ECRA\b|AECA\b|ITAR\b|smuggl|evas|evad|forfeit|seiz|(?:re)?export|(?:micro)?chip|"
    r"semiconductor|drone|iran|russia|north korea|dprk\b|china\b|chinese|prc\b|hong kong|"
    r"fara\b|14117\b|sensitive.*data\b|strike force\b)",
    re.I | re.S,
)
_RELEASE_LINK = 'a[href*="/opa/pr/"]'
_API_CATEGORY = re.compile(r"National Security|Export|Sanctions|Foreign|Counterintelligence", re.I)
_API_SIGNAL = re.compile(
    r"\b(?:IEEPA|international emergency economic powers act|ECRA|export control reform act|"
    r"export controls?|export administration regulations|export enforcement|"
    r"AECA|arms export control act|ITAR|international traffic in arms|"
    r"OFAC|SDN list|specially designated nationals?|entity list|unverified list|"
    r"disruptive technology strike force|FARA|foreign agents registration act|"
    r"14117|bulk (?:U\.?S\.? )?sensitive personal data|"
    r"(?:economic|financial|secondary|trade|u\.?s\.?|united states|international|treasury|ofac) sanctions?|"
    r"sanctions? (?:evasion|violations?|violat(?:e[ds]?|ing)|busting|circumvention|regime|program|enforcement)|"
    r"(?:violat(?:e[ds]?|ing)|evad(?:e[ds]?|ing)|circumvent(?:s|ed|ing)?|conspir(?:e[ds]?|ing|acy) to (?:violate|evade))"
    r"\b[^.\n]{0,80}\bsanctions?|"
    r"sanctioned (?:entit(?:y|ies)|individuals?|persons?|compan(?:y|ies)|banks?|vessels?|tankers?|oil|regime|"
    r"countr(?:y|ies)|russian?|iran(?:ian)?|north korean?|dprk|venezuelan?)|"
    r"(?:smuggl(?:e[ds]?|ing)|(?:unlawful|illegal)(?:ly)? export(?:s|ed|ing|ation)?)\b[^.\n]{0,120}\b"
    r"(?:microchips?|chips?|semiconductors?|processors?|GPUs?|drones?|"
    r"military[ -](?:grade|equipment|components?|technology|items?|aircraft)|defense articles?|missiles?|munitions?)|"
    r"(?:forfeit(?:ure|ed|s|ing)?|seiz(?:ure|ed|es|ing))\b[^.\n]{0,120}\b"
    r"(?:Iranian|IRGC|Russian|North Korean|DPRK|Venezuelan)\b[^.\n]{0,60}\b(?:oil|tankers?|vessels?|assets?))\b",
    re.I,
)


def _api_date(row: dict) -> datetime:
    created = row.get("created")
    stamp = soup(created).select_one("time[datetime]") if isinstance(created, str) else None
    if stamp:
        try:
            return parse_date(stamp["datetime"])
        except ValueError:
            pass
    return datetime.fromtimestamp(float(row.get("date")), timezone.utc)


def _names(values) -> list[str]:
    return [entry["name"] for entry in values or [] if isinstance(entry, dict) and entry.get("name")]


def _attachments(value, url: str) -> Iterable[dict]:
    for entry in value if isinstance(value, list) else [value]:
        if isinstance(entry, str):
            entry = {"url": entry}
        if not isinstance(entry, dict):
            continue
        link = absolute_url(url, entry.get("url") or entry.get("uri") or entry.get("href") or entry.get("file_url"))
        if link:
            label = (entry.get("description") or entry.get("title") or entry.get("filename")
                     or entry.get("name") or "PDF")
            yield {"url": link, "label": label}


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
    sources = ("doj_news", "doj_api")

    def collect(self, since_days: int | None = None, *, sources: Iterable[str] | None = ("doj_news",),
                errors_out: dict[str, str] | None = None) -> list[Article]:
        """Keep standalone news-only callers stable. collect_all passes the enabled source set."""
        return super().collect(since_days, sources=sources, errors_out=errors_out)

    @staticmethod
    def needs_detail(title: str, summary: str) -> bool:
        return bool(_DETAIL.search(title) or _DETAIL.search(summary))

    def detail(self, url: str) -> tuple[str, list[dict]]:
        return self.public_detail(url, (
            ".field--name-field-body", ".field_body", '[property="content:encoded"]', "article", "main",
        ))

    def _api(self, config: dict) -> Iterable[Article]:
        for page in range(config.get("max_pages", 6)):
            response = self.get(
                config["api_url"],
                params={
                    "pagesize": config.get("page_size", 50), "sort": "date",
                    "direction": "DESC", "page": page,
                },
                headers={"Accept": "application/json"},
            )
            rows = response.json()["results"]
            if not isinstance(rows, list):
                raise ValueError("Expected DOJ results list")
            if not rows:
                break
            newest = None
            for row in rows:
                try:
                    date = _api_date(row)
                except (TypeError, ValueError, OverflowError, OSError) as exc:
                    self.warn("doj_api", exc)
                    continue
                newest = max(newest or date, date)
                title = clean_text(row.get("title") or "")
                link = absolute_url(config["api_url"], row.get("url") or row.get("link"))
                if not title or not link or not self.in_window(date):
                    continue
                url = canonical_url(link)
                body = soup(row.get("body") or row.get("teaser") or "")
                text = clean_text(body)
                components, topics = _names(row.get("component")), _names(row.get("topic"))
                categories = list(dict.fromkeys(components + topics))
                if not (_API_SIGNAL.search(title) or _API_SIGNAL.search(text)
                        or any(map(_API_CATEGORY.search, categories))):
                    continue
                files = {file["url"]: file for file in _attachments(row.get("attachment"), url)}
                for file in pdf_links(body, url):
                    files.setdefault(file["url"], file)
                uuid = row.get("uuid") or ""
                yield self.article(
                    "doj_api", title, url, date, content_text=text, raw_category=" · ".join(categories),
                    attachments=list(files.values()), native_id=f"doj-api:{uuid}" if uuid else url,
                    source_metadata={"uuid": uuid, "components": components,
                                     "topics": topics, "categories": categories},
                )
            if newest is not None and newest.date() < self.cutoff.date():
                break

    def collect_source(self, source: str) -> Iterable[Article]:
        config = self.source_config(source)
        if source == "doj_api":
            yield from self._api(config)
            return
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
