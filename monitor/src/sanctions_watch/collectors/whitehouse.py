"""White House presidential actions, usually published in full in the feed."""

from .base import FullTextRSSCollector


class WhiteHouseCollector(FullTextRSSCollector):
    sources = ("whitehouse_rss",)
    native_prefix = "whitehouse"
    detail_selectors = (".entry-content", ".wp-block-post-content", "article", "main")
