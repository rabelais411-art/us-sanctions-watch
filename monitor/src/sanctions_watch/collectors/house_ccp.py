"""House Select Committee investigations and recommendations."""

from ..models import Article
from .base import FullTextRSSCollector


class HouseCCPCollector(FullTextRSSCollector):
    sources = ("house_ccp_rss",)
    native_prefix = "house-ccp"
    inline_content = False
    detail_selectors = (".field--name-body", ".evo-body", "article", "main")

    def _release(self, source: str, feed_url: str, item: dict) -> Article | None:
        article = super()._release(source, feed_url, item)
        if article is not None:
            article.source_metadata["congress_investigation"] = True
        return article
