"""State Department press releases, normally available in full in the RSS feed."""

from .base import FullTextRSSCollector


class StateDepartmentCollector(FullTextRSSCollector):
    sources = ("state_rss",)
    native_prefix = "state"
    detail_selectors = (".entry-content, .article-body, .wp-block-post-content, [itemprop=articleBody]",
                        "article", "main")
    fallback_page = True
