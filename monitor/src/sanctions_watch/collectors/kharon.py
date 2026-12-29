"""Kharon Brief publishes leads in RSS and full investigations on article pages."""

from .base import FullTextRSSCollector


class KharonCollector(FullTextRSSCollector):
    sources = ("kharon_rss",)
    native_prefix = "kharon"
    detail_selectors = ("article", "main")
    inline_content = False
