"""GovInfo publishes versioned bill texts. Congress.gov adds legislative updates."""

from __future__ import annotations

import re
from collections.abc import Iterator
from urllib.parse import unquote

from ..models import Article, iso_utc
from .base import BaseCollector, clean_text, clean_title, rss_items, soup

BILL_API = "https://api.congress.gov/v3/bill"
GOVINFO = "https://www.govinfo.gov/content/pkg"
PACKAGE = re.compile(
    r"\bBILLS-(?P<congress>\d+)(?P<kind>[a-z]+)(?P<number>\d+)(?P<version>[a-z][a-z0-9-]*)\b",
    re.IGNORECASE,
)
BILL_TYPES = {
    "hr": "house-bill", "s": "senate-bill",
    "hjres": "house-joint-resolution", "sjres": "senate-joint-resolution",
    "hconres": "house-concurrent-resolution", "sconres": "senate-concurrent-resolution",
    "hres": "house-resolution", "sres": "senate-resolution",
}


def _ordinal(number: int) -> str:
    suffix = "th" if 11 <= number % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


class CongressCollector(BaseCollector):
    sources = ("govinfo_bills", "congress_api")

    def collect_source(self, source: str) -> Iterator[Article]:
        config = self.source_config(source)
        if source == "govinfo_bills":
            feed = self.get(config["govinfo_rss_url"])
            for row in rss_items(feed.content):
                try:
                    bill = self._govinfo(row)
                    if bill:
                        yield bill
                except Exception as exc:
                    self.warn(source, exc)
        elif self.settings.congress_api_key:
            payload = self._api(
                BILL_API, fromDateTime=iso_utc(self.cutoff.replace(hour=0, minute=0, second=0)),
                sort="updateDate desc", limit=config["max_items_per_run"],
            )
            for row in payload["bills"]:
                try:
                    bill = self._congress(row)
                    if bill:
                        yield bill
                except Exception as exc:
                    self.warn(source, exc)

    def _govinfo(self, row: dict[str, str]) -> Article | None:
        date = row.get("pubDate") or row.get("date")
        title = row.get("title", "")  # rss_items already decoded HTML entities and whitespace.
        if not title or not self.in_window(date):
            return None
        package = PACKAGE.search(unquote(" ".join(
            row.get(k, "") for k in ("packageId", "link", "guid", "description")
        )))
        if not package:
            return None
        pkg = package[0]
        root = f"{GOVINFO}/{pkg}"
        url = f"{root}/html/{pkg}.htm"
        content = clean_text(row.get("description", ""))
        try:
            page = soup(self.get(url).text)
            blocks = page.select("pre") or [page.select_one("main, body") or page]
            content = "\n\n".join(filter(None, map(clean_text, blocks))) or content
        except Exception as exc:
            self.warn("govinfo_bills", exc)

        congress = int(package["congress"])
        kind = package["kind"].lower()
        number = package["number"]
        return self.article(
            "govinfo_bills", title, url, date, content_text=content, native_id=pkg,
            raw_category=package["version"],
            attachments=[
                {"label": "PDF", "url": f"{root}/pdf/{pkg}.pdf"},
                {"label": "XML", "url": f"{root}/xml/{pkg}.xml"},
            ],
            source_metadata={
                "packageId": pkg, "congress": congress, "bill_id": f"{congress}-{kind}-{number}",
                "bill_type": kind, "bill_number": number, "version": package["version"],
            },
        )

    def _api(self, url: str, **params) -> dict:
        # Keep credentials out of query strings and never forward them on redirects.
        return self.get(
            url, headers={"X-API-Key": self.settings.congress_api_key},
            params={"format": "json", **params}, follow_redirects=False,
        ).json()

    def _summary(self, row: dict, path: str) -> str:
        summaries = row.get("summaries")
        if not isinstance(summaries, list) or not summaries:
            summaries = self._api(f"{BILL_API}/{path}/summaries").get("summaries", [])
        records = [s for s in summaries if isinstance(s, dict) and s.get("text")]
        latest = max(records, key=lambda s: s.get("updateDate") or s.get("actionDate") or "",
                     default={})
        return clean_text(latest.get("text", ""))

    def _congress(self, row: dict) -> Article | None:
        action = row.get("latestAction") or {}
        date = row.get("updateDate") or row.get("updateDateIncludingText") or action.get("actionDate")
        if not self.in_window(date):
            return None
        title = clean_title(row.get("title") or "")
        kind = row["type"].lower().replace(".", "")
        congress = int(row["congress"])
        number = str(row["number"])
        if not title or kind not in BILL_TYPES or not number.isdigit():
            return None
        web = f"https://www.congress.gov/bill/{_ordinal(congress)}-congress/{BILL_TYPES[kind]}/{number}"
        bill_id = f"{congress}-{kind}-{number}"
        try:
            summary = self._summary(row, f"{congress}/{kind}/{number}")
        except Exception as exc:
            self.warn("congress_api", exc)
            summary = ""
        content = "\n\n".join(filter(None, (summary, clean_text(action.get("text") or ""))))
        return self.article(
            "congress_api", title, web, date, content_text=content, native_id=bill_id,
            raw_category=row["type"],
            attachments=[{"label": "Bill text", "url": web + "/text"}],
            source_metadata={
                "bill_id": bill_id, "congress": congress, "bill_type": kind,
                "bill_number": number, "latest_action": action,
                "update_date": date,
            },
        )
