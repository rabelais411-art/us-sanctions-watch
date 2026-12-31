"""Collect legislative milestones from GovInfo bills, public laws and Congress.gov."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timezone
from urllib.parse import unquote

from ..models import Article, iso_utc
from .base import BaseCollector, clean_text, clean_title, rss_items, soup

BILL_API = "https://api.congress.gov/v3/bill"
GOVINFO = "https://www.govinfo.gov/content/pkg"
PACKAGE = re.compile(
    r"\bBILLS-(?P<congress>\d+)(?P<kind>[a-z]+)(?P<number>\d+)(?P<version>[a-z][a-z0-9-]*)\b",
    re.IGNORECASE,
)
LAW_PACKAGE = re.compile(r"\bPLAW-(?P<congress>\d+)publ(?P<number>\d+)\b", re.IGNORECASE)
LAW_BILL = re.compile(r"\[\s*(H\.\s*R\.|S\.|[HS]\.\s*J\.\s*Res\.)\s*(\d+)\s*\]", re.IGNORECASE)
LAW_NUMBER = re.compile(r"\bbecame (?:a )?public law(?: no\.?)?[:\s]+(\d+)[-–](\d+)\b", re.IGNORECASE)
_LAW_DATE = r"([a-z]+)\.?\s+(\d{1,2})\s*,\s*(\d{4})\b"
_MONTHS = {
    key: number
    for number, month in enumerate((
        "january", "february", "march", "april", "may", "june",
        "july", "august", "september", "october", "november", "december",
    ), 1)
    for key in (month, month[:3])
}
BILL_TYPES = {
    "hr": "house-bill", "s": "senate-bill",
    "hjres": "house-joint-resolution", "sjres": "senate-joint-resolution",
    "hconres": "house-concurrent-resolution", "sconres": "senate-concurrent-resolution",
    "hres": "house-resolution", "sres": "senate-resolution",
}
VERSION_STAGES = {
    **dict.fromkeys(("rh", "rs", "rch", "rcs", "rcp"), "COMMITTEE_REPORTED"),
    **dict.fromkeys(("eh", "cph", "eah", "rfs", "ath"), "PASSED_HOUSE"),
    **dict.fromkeys(("es", "cps", "eas", "rfh", "ats"), "PASSED_SENATE"),
    "enr": "ENROLLED",
}
INTRODUCED_VERSIONS = {"ih", "is", "hih", "pcs", "pap"}
ACTION_STAGES = (
    ("SIGNED_INTO_LAW", r"\b(?:became (?:a )?public law|signed by (?:the )?president)\b"),
    ("ENROLLED", r"\b(?:presented to (?:the )?president|cleared for (?:the )?white house)\b"),
    ("PASSED_SENATE", r"\b(?:passed|agreed to in) (?:the )?senate\b"),
    ("PASSED_HOUSE", r"\b(?:passed|agreed to in) (?:the )?house\b"),
    ("COMMITTEE_REPORTED", r"\breported\b"),
)


def extract_plaw_enacted_date(content: str) -> datetime | None:
    """Use the GPO signing note before the enacting clause, then the approval line."""
    header = re.split(r"\bbe\s+it\s+enacted\b", content[:4000], maxsplit=1, flags=re.I)[0]
    for pattern, text in (
        (rf"<<\s*NOTE\s*:\s*{_LAW_DATE}\s*-\s*\[[^\]]+\]\s*>>", header),
        (rf"\bApproved\s+{_LAW_DATE}", content[-3000:]),
    ):
        for match in re.finditer(pattern, text, re.I):
            month, day, year = match.groups()
            month = month.lower()
            if month == "sept":
                month = "sep"
            if month in _MONTHS:
                try:
                    return datetime(int(year), _MONTHS[month], int(day), tzinfo=timezone.utc)
                except ValueError:
                    continue
    return None


def action_stage(text: str) -> str:
    line = " ".join(text.split())
    return next((stage for stage, pattern in ACTION_STAGES
                 if re.search(r"(?<!\bnot )" + pattern, line, re.I)), "")


def _ordinal(number: int) -> str:
    suffix = "th" if 11 <= number % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


class CongressCollector(BaseCollector):
    sources = ("govinfo_bills", "govinfo_plaw", "congress_api")

    def govinfo_text(self, url: str) -> str:
        html = self.get(url).text
        if "/PLAW-" in url:
            # A literal <<NOTE: ...>> in a pre block otherwise looks like an HTML tag.
            html = re.sub(r"<<(?=\s*NOTE\s*:)", "&lt;&lt;", html, flags=re.I)
        page = soup(html)
        blocks = page.select("pre") or [page.select_one("main, body") or page]
        return "\n\n".join(filter(None, map(clean_text, blocks)))

    def collect_source(self, source: str) -> Iterator[Article]:
        config = self.source_config(source)
        if source in ("govinfo_bills", "govinfo_plaw"):
            key = "govinfo_plaw_rss_url" if source == "govinfo_plaw" else "govinfo_rss_url"
            feed = self.get(config[key])
            for row in rss_items(feed.content):
                try:
                    bill = self._govinfo(row, source)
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

    def _govinfo(self, row: dict[str, str], source: str = "govinfo_bills") -> Article | None:
        date = row.get("pubDate") or row.get("date")
        title = row.get("title", "")  # rss_items already decoded HTML entities and whitespace.
        if not title or not self.in_window(date):
            return None
        config = self.source_config(source)
        is_law = source == "govinfo_plaw"
        package = (LAW_PACKAGE if is_law else PACKAGE).search(unquote(" ".join(
            row.get(k, "") for k in ("packageId", "link", "guid", "description", "title")
        )))
        if not package:
            return None
        congress = int(package["congress"])
        if congress < config["min_congress"]:
            return None
        number = package["number"]
        if is_law:
            kind, version, stage = "plaw", "publ", "SIGNED_INTO_LAW"
        else:
            kind = package["kind"].lower()
            version = package["version"].lower()
            stage = VERSION_STAGES.get(version, "")
            if kind not in BILL_TYPES:
                return None
            if not stage and not (config["include_introduced_stage"] and version in INTRODUCED_VERSIONS):
                return None
        bill_id = f"{congress}-{kind}-{number}"
        pkg = package[0]
        root = f"{GOVINFO}/{pkg}"
        url = f"{root}/html/{pkg}.htm"
        content = ""
        try:
            content = self.govinfo_text(url)
        except Exception as exc:
            self.warn(source, exc)

        metadata = {
            "packageId": pkg, "congress": congress, "bill_id": bill_id,
            "bill_type": kind, "bill_number": number, "version": version,
        }
        if is_law and content and (enacted_dt := extract_plaw_enacted_date(content)):
            if not self.in_window(enacted_dt):
                return None
            metadata["govinfo_pub_date"] = iso_utc(date)
            metadata["enacted_date"] = enacted_dt.date().isoformat()
            date = enacted_dt
        content = content or clean_text(row.get("description", ""))
        if is_law:
            # Only a bracketed bill citation in the enacting header identifies the
            # originating bill. References in the operative text can be unrelated.
            header = re.split(r"\bbe it enacted\b", content[:2000], maxsplit=1, flags=re.IGNORECASE)[0]
            origin = LAW_BILL.search(header)
            if origin:
                bill_type = re.sub(r"[\s.]", "", origin[1]).lower()
                metadata["origin_bill_id"] = f"{congress}-{bill_type}-{origin[2]}"
        return self.article(
            source, title, url, date, content_text=content, native_id=f"{bill_id}:{stage}",
            legislative_stage=stage, raw_category=version, source_metadata=metadata,
            attachments=[
                {"label": "PDF", "url": f"{root}/pdf/{pkg}.pdf"},
                {"label": "XML", "url": f"{root}/xml/{pkg}.xml"},
            ],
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
        config = self.source_config("congress_api")
        if not title or kind not in BILL_TYPES or not number.isdigit() or congress < config["min_congress"]:
            return None
        action_text = clean_text(action.get("text") or "")
        action_line = " ".join(action_text.split())
        stage = action_stage(action_line)
        if not stage:
            introduced = re.search(r"\b(?:introduced|referred to)\b", action_line, re.I)
            if not config["include_introduced_stage"] or not introduced:
                return None
        web = f"https://www.congress.gov/bill/{_ordinal(congress)}-congress/{BILL_TYPES[kind]}/{number}"
        bill_id = f"{congress}-{kind}-{number}"
        try:
            summary = self._summary(row, f"{congress}/{kind}/{number}")
        except Exception as exc:
            self.warn("congress_api", exc)
            summary = ""
        content = "\n\n".join(filter(None, (summary, action_text)))
        metadata = {
            "bill_id": bill_id, "congress": congress, "bill_type": kind,
            "bill_number": number, "latest_action": action, "update_date": date,
        }
        law = LAW_NUMBER.search(action_line)
        if law and int(law[1]) == congress:
            metadata["public_law_id"] = f"{congress}-plaw-{law[2]}"
        return self.article(
            "congress_api", title, web, date, content_text=content, native_id=f"{bill_id}:{stage}",
            legislative_stage=stage, raw_category=row["type"], source_metadata=metadata,
            attachments=[{"label": "Bill text", "url": web + "/text"}],
        )
