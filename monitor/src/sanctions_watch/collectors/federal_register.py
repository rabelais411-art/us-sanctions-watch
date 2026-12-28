"""Federal Register documents for agencies in the monitor's fixed taxonomy."""

import re
from collections.abc import Iterable

from ..models import FR_AGENCIES, Article
from .base import BaseCollector, absolute_url, clean_text


API_URL = "https://www.federalregister.gov/api/v1/documents.json"
COMMERCE = "commerce-department"
NOAA = "national-oceanic-and-atmospheric-administration"
CORE = set(FR_AGENCIES) - {COMMERCE}
FIELDS = (
    "document_number", "title", "publication_date", "type", "abstract",
    "html_url", "body_html_url", "agencies", "pdf_url",
)


def strip_fr_boilerplate(text: str) -> str:
    return re.sub(
        r"^\s*Document\s+Headings\b.*?See\s+the\s+Document\s+Drafting\s+Handbook\s+for\s+more\s+details\.\s*",
        "", text, count=1, flags=re.I | re.S,
    )


def primary_agency(slugs: list[str], enabled: list[str]) -> str | None:
    primary = next((s for s in slugs if s in enabled and s in CORE), None)
    if primary is None and COMMERCE in slugs and COMMERCE in enabled:
        return COMMERCE
    return primary


class FederalRegisterCollector(BaseCollector):
    sources = ("federal_register",)

    def collect_source(self, source: str) -> Iterable[Article]:
        config = self.source_config(source)
        enabled = config["agencies"]
        params = {
            "fields[]": list(FIELDS),
            "conditions[publication_date][gte]": self.cutoff.date().isoformat(),
            "order": "newest",
            "per_page": config["max_items_per_run"],
        }
        # Reserve a full page for core agencies before requesting Commerce.
        # Fetch both indexes before the shared per-run item limit takes effect.
        documents = []
        failures = []
        succeeded = False
        for agencies in ([s for s in enabled if s in CORE], [s for s in enabled if s == COMMERCE]):
            if not agencies:
                continue
            try:
                query = {**params, "conditions[agencies][]": agencies}
                documents.extend(self.get(API_URL, params=query).json()["results"])
                succeeded = True
            except Exception as exc:
                failures.append(exc)
        if failures and not succeeded:
            raise failures[-1]
        for exc in failures:
            self.warn(source, exc)

        seen = set()
        for doc in documents:
            try:
                if doc["document_number"] in seen:
                    continue
                article = self._document(source, doc, enabled)
            except Exception as exc:
                self.warn(source, exc)
                continue
            if article is not None:
                seen.add(doc["document_number"])
                yield article

    def _document(self, source: str, doc: dict, enabled: list[str]) -> Article | None:
        date = doc["publication_date"]
        if not self.in_window(date):
            return None
        # Keep all agencies (including ITA) for screening, preferring a core bureau.
        agencies = doc.get("agencies") or []
        slugs = [a.get("slug") if isinstance(a, dict) else a for a in agencies]
        if NOAA in slugs and CORE.isdisjoint(slugs):
            return None
        primary = primary_agency(slugs, enabled)
        if primary is None:
            return None

        url = absolute_url(API_URL, doc["html_url"])
        title = (doc.get("title") or "").strip()
        if not url or not title:
            return None
        abstract = strip_fr_boilerplate(clean_text(doc.get("abstract") or ""))
        body_url = absolute_url(url, doc.get("body_html_url") or "")
        content = abstract
        if body_url:
            try:
                content = strip_fr_boilerplate(clean_text(self.get(body_url).text)) or abstract
            except Exception as exc:
                self.warn(source, exc)

        pdf = absolute_url(url, doc.get("pdf_url") or "")
        fr_type = doc.get("type") or ""
        return self.article(
            source, title, url, date, agency_group=FR_AGENCIES[primary],
            content_text=content, raw_category=fr_type,
            native_id=doc["document_number"],
            attachments=[{"label": "PDF", "url": pdf}] if pdf else [],
            source_metadata={
                "document_number": doc["document_number"],
                "fr_type": fr_type,
                "agencies": agencies,
                "primary_slug": primary,
                "abstract": abstract,
                "body_html_url": body_url,
            },
        )
