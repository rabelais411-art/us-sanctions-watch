"""Federal Register documents for agencies in the monitor's fixed taxonomy."""

import re
from collections.abc import Iterable
from datetime import datetime, timedelta

from ..models import FR_AGENCIES, Article, parse_date
from .base import BaseCollector, absolute_url, clean_text, extract_pdf_text


API_URL = "https://www.federalregister.gov/api/v1/documents.json"
PI_API_URL = "https://www.federalregister.gov/api/v1/public-inspection-documents.json"
COMMERCE = "commerce-department"
NOAA = "national-oceanic-and-atmospheric-administration"
CBP = "u-s-customs-and-border-protection"
DOJ = "justice-department"
DHS = "homeland-security-department"
FCC = "federal-communications-commission"
SECURITY_GROUP = (DOJ, CBP, DHS, FCC)
CORE = set(FR_AGENCIES) - {COMMERCE, *SECURITY_GROUP}
DHS_ROUTINE = {
    "federal-emergency-management-agency", "coast-guard", "transportation-security-administration",
    "u-s-citizenship-and-immigration-services", "secret-service",
}
DOJ_ROUTINE = {
    "drug-enforcement-administration", "alcohol-tobacco-firearms-and-explosives-bureau",
    "prisons-bureau", "justice-programs-office", "juvenile-justice-and-delinquency-prevention-office",
    "parole-commission", "violence-against-women-office",
}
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
    return primary or next((s for s in (CBP, DOJ, DHS, FCC, COMMERCE) if s in slugs and s in enabled), None)


def _primary(doc: dict, enabled: list[str]) -> str | None:
    slugs = [a.get("slug") if isinstance(a, dict) else a for a in doc.get("agencies") or []]
    if CORE.isdisjoint(slugs):
        if NOAA in slugs or not DOJ_ROUTINE.isdisjoint(slugs):
            return None
        if not DHS_ROUTINE.isdisjoint(slugs) and CBP not in slugs:
            return None
    return primary_agency(slugs, enabled)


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
        # Reserve priority for core filings before security and routine Commerce notices.
        groups = ([s for s in enabled if s in group] for group in (CORE, SECURITY_GROUP, (COMMERCE,)))
        indexes = [(API_URL, params, self._document)]
        if config.get("include_public_inspection", True):
            indexes.append((PI_API_URL, {"per_page": params["per_page"]}, self._pi_document))
        pages = []
        failures = []
        for agencies in groups:
            if not agencies:
                continue
            for url, options, parse in indexes:
                try:
                    query = {**options, "conditions[agencies][]": agencies}
                    payload = self.get(url, params=query).json()
                    if not isinstance(payload, dict):
                        raise ValueError("Invalid Federal Register response")
                    results = payload.get("results")
                    if results is None and payload.get("count") == 0:
                        results = []
                    if not isinstance(results, list):
                        raise ValueError("Invalid Federal Register results")
                    pages.append((parse, results))
                except Exception as exc:
                    failures.append(exc)
        if failures and not pages:
            raise failures[-1]
        for exc in failures:
            self.warn(source, exc)

        seen = set()
        for parse, results in pages:
            for doc in results:
                try:
                    number = doc["document_number"]
                    if not number or number in seen:
                        continue
                    article = parse(source, doc, enabled)
                except Exception as exc:
                    self.warn(source, exc)
                    continue
                if article is not None:
                    seen.add(number)
                    yield article

    def _document(self, source: str, doc: dict, enabled: list[str]) -> Article | None:
        date = doc["publication_date"]
        if not self.in_window(date):
            return None
        # Keep all agencies (including ITA) for screening, preferring a core bureau.
        agencies = doc.get("agencies") or []
        primary = _primary(doc, enabled)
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

    def pi_text(self, raw_url: str, pdf_url: str) -> str:
        """Use the same fallback order for the initial fetch and archive repair."""
        if raw_url:
            try:
                response = self.get(raw_url)
                text = response.text.lstrip("\ufeff \t\r\n")
                if (response.url.host == "unblock.federalregister.gov"
                        or re.match(r"<(?:!doctype|html)", text, re.I)):
                    raise ValueError("Blocked Federal Register text")
                if body := strip_fr_boilerplate(clean_text(text)):
                    return body
            except Exception as exc:
                self.warn("federal_register", exc)
        if pdf_url:
            try:
                limit = self.settings.rules["general"]["max_content_chars"]
                text = extract_pdf_text(self.get(pdf_url).content, max_chars=limit)
                return strip_fr_boilerplate(clean_text(text))
            except Exception as exc:
                self.warn("federal_register", exc)
        return ""

    def _pi_in_window(self, date: datetime, scheduled: str | None) -> bool:
        if self.in_window(date):
            return True
        if not (self.cutoff - timedelta(days=14)).date() <= date.date() <= self.now.date():
            return False
        try:
            return parse_date(scheduled).date() >= self.cutoff.date()
        except (ValueError, TypeError, OSError, OverflowError):
            return False

    def article_in_window(self, article: Article) -> bool:
        meta = article.source_metadata
        if meta.get("public_inspection") is True:
            return self._pi_in_window(parse_date(article.published_at), meta.get("scheduled_publication_date"))
        return super().article_in_window(article)

    def _pi_document(self, source: str, doc: dict, enabled: list[str]) -> Article | None:
        date = parse_date(doc.get("filed_at") or doc.get("publication_date"))
        date = min(date, self.now)
        if not self._pi_in_window(date, doc.get("publication_date")):
            return None
        primary = _primary(doc, enabled)
        if primary is None:
            return None
        title = (doc.get("title") or doc.get("toc_doc") or doc.get("toc_subject")
                 or doc.get("subject_1") or "").strip()
        pdf = absolute_url(PI_API_URL, doc.get("pdf_url") or "")
        raw = absolute_url(PI_API_URL, doc.get("raw_text_url") or "")
        url = absolute_url(PI_API_URL, doc.get("html_url") or "") or pdf or raw
        if not url or not title:
            return None
        fields = ("toc_subject", "toc_doc", "subject_1", "subject_2", "subject_3", "excerpts")
        abstract = clean_text("\n".join(str(doc[k]) for k in fields if doc.get(k)))
        fr_type = doc.get("type") or ""
        return self.article(
            source, title, url, date, agency_group=FR_AGENCIES[primary],
            content_text=self.pi_text(raw, pdf) or abstract,
            raw_category=f"{fr_type} · 提前公示" if fr_type else "提前公示",
            native_id=doc["document_number"],
            attachments=[{"label": "提前公示 PDF", "url": pdf}] if pdf else [],
            source_metadata={
                "document_number": doc["document_number"], "fr_type": fr_type,
                "agencies": doc.get("agencies") or [], "primary_slug": primary,
                "abstract": abstract, "public_inspection": True, "filed_at": doc.get("filed_at"),
                "filing_type": doc.get("filing_type"),
                "scheduled_publication_date": doc.get("publication_date"), "raw_text_url": raw,
            },
        )
