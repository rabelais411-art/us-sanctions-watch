"""Public investigation feeds with inline articles and occasional short leads."""

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from ..models import Article, canonical_url
from .base import FullTextRSSCollector, absolute_url, rss_items


class _InvestigationCollector(FullTextRSSCollector):
    detail_selectors = (".field--name-body", ".entry-content", ".post-content", "article", "main")
    use_guid = True

    def include(self, url: str) -> bool:
        return True

    def collect_source(self, source: str) -> Iterable[Article]:
        config = self.source_config(source)
        feeds = config.get("feed_urls") or [config["rss_url"]]
        failures = []
        seen = set()
        for feed in feeds:
            try:
                base, data = self.get_public(feed, **self.source_timeouts(source))
                rows = list(rss_items(data))
            except Exception as exc:
                self.warn(source, exc)
                failures.append(exc)
                continue
            for row in rows:
                try:
                    link = absolute_url(base, row.get("link", ""))
                    if not link or not self.include(link):
                        continue
                    # Resolve duplicates before requesting any missing detail.
                    key = (self.use_guid and row.get("guid")) or canonical_url(link)
                    if key in seen:
                        continue
                    article = self._release(source, base, dict(row, guid=key))
                except Exception as exc:
                    self.warn(source, exc)
                    continue
                if article is not None:
                    seen.add(key)
                    article.source_metadata["guid"] = row.get("guid", "")
                    yield article
        if len(failures) == len(feeds):
            raise failures[-1]


class IranWatchCollector(_InvestigationCollector):
    sources = ("iranwatch_rss",)
    native_prefix = "iranwatch"

    def include(self, url: str) -> bool:
        return "/interviews-podcasts/" not in urlsplit(url).path


class C4ADSCollector(_InvestigationCollector):
    sources = ("c4ads_rss",)
    native_prefix = "c4ads"


class OCCRPCollector(_InvestigationCollector):
    sources = ("occrp_rss",)
    native_prefix = "occrp"
    use_guid = False


class ICIJCollector(_InvestigationCollector):
    sources = ("icij_rss",)
    native_prefix = "icij"
    inline_content = False
    detail_selectors = (".post-content", "article", "main")
    noise_selectors = (
        ".inline-shortcode-wrap", ".newsrelated-widget", ".signup-newsletter-widget",
        ".banner-donation-default", "aside",
    )

    def include(self, url: str) -> bool:
        return not urlsplit(url).path.casefold().startswith(("/donate", "/inside-icij"))


class TheInsiderCollector(_InvestigationCollector):
    sources = ("theinsider_rss",)
    native_prefix = "theinsider"
    inline_content = True
    detail_selectors = ("article", "main")
    noise_selectors = ("aside.related-posts", "aside")


class TRMLabsCollector(_InvestigationCollector):
    sources = ("trmlabs_rss",)
    native_prefix = "trmlabs"
    inline_content = False
    detail_selectors = ("article", ".w-richtext", "main")
    noise_selectors = ("aside", "[class*=related]", "[class*=newsletter]")


class ChainalysisCollector(_InvestigationCollector):
    sources = ("chainalysis_rss",)
    native_prefix = "chainalysis"
    inline_content = False
    # On this site article elements are recommendations, not the post.
    detail_selectors = (".single-post__content", ".post-content", ".entry-content")
    noise_selectors = (".related-posts", ".related-posts__card", "aside", "[class*=newsletter]", "[class*=cta]")


class SayariCollector(_InvestigationCollector):
    sources = ("sayari_rss",)
    native_prefix = "sayari"
    inline_content = True
    detail_selectors = (".entry-content", ".post-content", "article", "main")

    def normalize_content(self, text: str) -> str:
        return re.sub(r"\bThe post\s+.{1,240}?\s+appeared first on Sayari\s*\.\s*\Z", "", text, flags=re.I | re.S).rstrip()

    def detail(self, url: str) -> tuple[str, list[dict]]:
        text, links = super().detail(url)
        return self.normalize_content(text), links
