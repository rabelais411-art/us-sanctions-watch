"""Bank enforcement releases. OCC mixes monthly enforcement lists with routine news."""

import re

from .base import FullTextRSSCollector


_OCC_DETAIL = re.compile(
    r"\b(?:enforcement|sanctions?|OFAC|BSA|AML|penalt(?:y|ies)|fines?|cease[ -]and[ -]desist|"
    r"consent orders?|(?:formal|written) agreements?|terminat(?:ions?|es?|ed|ing)|money[ -]laundering|Bank Secrecy Act|"
    r"China|Chinese|PRC|Hong Kong|Bank of Communications|BoComm?|ICBC|BOCHK|CCB|Agricultural Bank|"
    r"Chouzhou|Zheshang|Guangfa|Huaxia|Harbin|Dandong|Bank of (?:Shanghai|Beijing|Ningbo|Jiangsu))\b", re.I,
)


class OCCCollector(FullTextRSSCollector):
    sources = ("occ_rss",)
    native_prefix = "occ"
    inline_content = False
    detail_selectors = ("main", ".usa-layout-docs__main", "article")

    def needs_detail(self, title: str, text: str) -> bool:
        return bool(_OCC_DETAIL.search(title) or _OCC_DETAIL.search(text))


class FedEnforcementCollector(FullTextRSSCollector):
    sources = ("fed_enforcement_rss",)
    native_prefix = "fed"
    inline_content = False
    detail_selectors = ("#article", "main", "article")
