"""FinCEN advisories, enforcement actions and newsroom."""

from collections.abc import Iterator
from io import BytesIO
import re
from urllib.parse import urlsplit

from bs4 import Tag
from pypdf import PdfReader

from ..models import Article
from .base import BaseCollector, absolute_url, clean_text, pdf_links, soup

URLS = {
    "fincen_advisories": "https://www.fincen.gov/resources/advisoriesbulletinsfact-sheets",
    "fincen_enforcement": "https://www.fincen.gov/news/enforcement-actions",
    "fincen_press": "https://www.fincen.gov/news",
}
NEWS_BYTES = 300 * 1024
GENERIC_LINK = re.compile(r"(?:(?:view|download) )?(?:\[?pdf\]?|document)", re.I)
LANGUAGE = (
    r"Spanish|Español|French|Français|Portuguese|Português|Arabic|Russian|"
    r"Vietnamese|Korean|Japanese|German|Italian|Haitian Creole|Mandarin|"
    r"(?:Simplified |Traditional )?Chinese"
)
# "Russian sanctions" and "Chinese military companies" can be English titles.
TRANSLATION = re.compile(
    rf"\b(?:Spanish|Español|Français|Português)\b|"
    rf"(?:^|[\(\[:-]\s*|\bin\s+)(?:{LANGUAGE})(?:\s*[\]\)]|$)|"
    rf"\b(?:{LANGUAGE}) (?:Version|Translation|Language)\b", re.I,
)
DATE = re.compile(
    r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2},? \d{4})\b",
    re.I,
)


def _date(row: Tag) -> str:
    stamp = row.select_one("time[datetime], [content][property*='date']")
    if stamp:
        return stamp.get("datetime") or stamp.get("content")
    text = " ".join(row.stripped_strings)
    match = DATE.search(" ".join(text.split()))
    if not match:
        return ""
    return re.sub(r"(\d) (\d{4})$", r"\1, \2", match[0].replace(".", ""))


def _advisory_title(row: Tag, link: Tag, title: str) -> str:
    """Some tables put only the notice number inside the primary link."""
    label = link.get_text(" ", strip=True)
    if not label or GENERIC_LINK.fullmatch(label):
        return title
    if len(label) >= 24 and not re.match(r"FIN-\d{4}-", label, re.I):
        return title
    own_cell = link.find_parent("td")
    descriptions = []
    for cell in row.select("td"):
        if cell is own_cell or cell.select_one("time"):
            continue
        text = cell.get_text(" ", strip=True)
        if (text and not DATE.fullmatch(text) and not GENERIC_LINK.fullmatch(text)
                and not TRANSLATION.search(text)):
            descriptions.append(text)
    description = max(descriptions, key=len, default="")
    if not description or description in title:
        return title if label in title else f"{label} — {title}"
    return description if label in description else f"{label} — {description}"


def _title_link(row: Tag, base: str) -> tuple[str, str]:
    field = row.select_one(".fincen-news-article__title") or row.select_one(
        ".views-field-title, .fincen-news-title, .fincen-news-article-title, "
        "td[headers*='title'], h2, h3, h4"
    )
    field_links = field.select("a[href]") if field else []
    if field and field.name == "a" and field.has_attr("href"):
        field_links = [field]
    link = next((a for a in field_links or row.select("a[href]")
                 if not TRANSLATION.search(a.get_text(" ", strip=True))), None)
    if not link:
        return "", ""
    title_node = link if len(field_links) > 1 else (field or link)
    title = title_node.get_text(" ", strip=True)
    if not title or GENERIC_LINK.fullmatch(title):
        cells = [cell.get_text(" ", strip=True) for cell in row.select("td")]
        title = max((s for s in cells if not DATE.fullmatch(s)), key=len, default=title)
    if base == URLS["fincen_advisories"]:
        title = _advisory_title(row, link, title)
    return title, absolute_url(base, link["href"])


class FinCENCollector(BaseCollector):
    sources = tuple(URLS)

    def collect_source(self, source: str) -> Iterator[Article]:
        base = URLS[source]
        if source == "fincen_press":
            prefix = self.get_prefix(base, NEWS_BYTES, marker=b"fincen-news-article")
            rows = soup(prefix.decode("utf-8", "ignore")).select(".fincen-news-article")
        else:
            rows = soup(self.get(base).text).select("tbody tr")

        for row in rows:
            try:
                date = _date(row)
                if not self.in_window(date):
                    continue
                title, url = _title_link(row, base)
                if not title or not url or TRANSLATION.search(title):
                    continue
                category = row.select_one(
                    ".views-field-type, .views-field-field-category, .fincen-news-category"
                )
                text, files = self._read(source, url, title, row, base)
                yield self.article(
                    source, title, url, date, content_text=text, attachments=files,
                    raw_category=category.get_text(" ", strip=True) if category else "",
                )
            except Exception as exc:
                self.warn(source, exc)

    def _read(self, source: str, url: str, title: str, row: Tag, base: str) -> tuple[str, list[dict]]:
        links = pdf_links(row, base)
        parts = []
        downloaded = {}
        if urlsplit(url).path.lower().endswith(".pdf"):
            links.append({"label": title, "url": url})
        else:
            try:
                response = self.get(url)
                if response.content.startswith(b"%PDF-") or "application/pdf" in response.headers.get("content-type", ""):
                    downloaded[url] = response.content
                    links.append({"label": title, "url": url})
                else:
                    page = soup(response.text)
                    area = page.select_one("article") or page.select_one("div.region-content, main") or page
                    links.extend(pdf_links(area, url))
                    parts.append(clean_text(area.select_one(".field--name-body") or area))
            except Exception as exc:
                self.warn(source, exc)

        # The same PDF may occur in the index and on the landing page.
        files = {item["url"]: item for item in links if not TRANSLATION.search(item["label"])}
        for pdf_url in files:
            try:
                data = downloaded[pdf_url] if pdf_url in downloaded else self.get(pdf_url).content
                pdf = PdfReader(BytesIO(data))
                parts.extend(page.extract_text().strip() for page in pdf.pages)
            except Exception as exc:
                # Retain the official link even for inaccessible or scanned documents.
                self.warn(source, exc)
        return "\n\n".join(part for part in parts if part), list(files.values())
