"""分源双轨初筛。证据保留命中处的英文大小写和标点。"""

from __future__ import annotations

import re

from ..config import Settings, load_config
from ..models import SOURCE_CONFIG, Article, RuleResult


def _compile(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(pattern, re.IGNORECASE) for pattern in patterns]


def _hits(patterns: list[re.Pattern[str]], text: str) -> list[str]:
    """每条正则取首次命中，同一词面只保留一份。"""
    return list(dict.fromkeys(m[0] for p in patterns if (m := p.search(text))))


def _evidence(kind: str, terms: list[str]) -> list[str]:
    return [f"{kind}:{term}" for term in terms]


# 仅用于判定商务部贸易救济例外，不向其他来源额外注入关键词。
_TRADE_EXCEPTION = re.compile(
    r"\b(?:export controls?|export administration regulations|export enforcement|"
    r"entity list|unverified list|denied persons list|temporary denial order|"
    r"military end[ -]user|foreign direct product rule|fdpr|icts|connected vehicles?|"
    r"national security)\b",
    re.IGNORECASE,
)


def _is_bis_only(article: Article) -> bool:
    """Commerce 父机构可以同时列出 BIS 或 ITA，避免误伤 BIS 本身的复审。"""
    agencies = article.source_metadata.get("agencies") or []
    slugs = {agency.get("slug") if isinstance(agency, dict) else agency for agency in agencies}
    return "industry-and-security-bureau" in slugs and "international-trade-administration" not in slugs


class RulesEngine:
    """规则没有数值权重。强限制或机构固有语境确立高置信命中。

    只有辅助限制词时进入灰区，BIS 新闻和 FinCEN 执法中的高精度涉华
    信号可加强这类命中。双轨只要有一轨达到高置信就保留高置信状态。
    """

    def __init__(self, settings: Settings | None = None):
        rules = (settings or load_config()).rules
        self.general = rules["general"]
        self.sources = rules["sources"]
        self.negative = _compile([
            r"(?<!\w)" + r"[^\S\n]+".join(map(re.escape, phrase.split())) + r"(?!\w)"
            for phrase in rules["negative_china_phrases"]
        ])
        self.trade = _compile(rules["trade_remedy_patterns"])
        self.precise = _compile(rules["china_signals"]["high_precision"])
        self.standard = _compile(rules["china_signals"]["standard"])
        self.strong = _compile(rules["sanctions_restriction_signals"]["strong"])
        self.supporting = _compile(rules["sanctions_restriction_signals"]["supporting"])
        guidance = rules["guidance_alert_signals"]
        self.guidance = _compile(guidance["title_or_category"])
        self.context = _compile(guidance["sanctions_context_for_general_agencies"])

    def _fields(self, article: Article) -> tuple[str, str]:
        """分别返回标题与类别检索区、完整检索区。法案不扫描附件和元数据。"""
        body = article.content_text
        if article.agency_group == "CONGRESS":
            end = self.sources["congress"]["bill_scan_chars"]
            # 先按原始字符截取，再折叠 PDF 和预格式法案的行内换行。
            return article.title, article.title + "\n" + " ".join(body[:end].split())
        headline = article.title + "\n" + article.raw_category
        text = headline + "\n" + " ".join(body.split())
        if article.source == "bis_news":
            text += "\n" + "\n".join(article.source_metadata.get("country_tags") or [])
        if article.source == "federal_register":
            text += "\n" + " ".join((article.source_metadata.get("abstract") or "").split())
        return headline, text

    def classify(self, article: Article) -> RuleResult:
        result = self._evaluate(article)
        article.match_tracks = result.match_tracks.copy()
        article.matched_rules = result.matched_rules.copy()
        return result

    def _evaluate(self, article: Article) -> RuleResult:
        source = article.source
        config = self.sources[SOURCE_CONFIG[source]]
        if not config["enabled"]:
            return RuleResult([], [], False, False)

        headline, text = self._fields(article)
        trade: list[str] = []
        exception = None
        if source == "federal_register" and article.agency_group == "COMMERCE" and not _is_bis_only(article):
            trade = _hits(self.trade, text)
            if trade:
                exception = _TRADE_EXCEPTION.search(text)
                if not exception and not self.general["include_trade_remedies"]:
                    return RuleResult([], [], False, False)

        # 局部屏蔽负向短语，保留同一篇稿件其他位置的有效涉华线索。
        china_text = text
        for pattern in self.negative:
            china_text = pattern.sub(" ", china_text)
        precise = _hits(self.precise, china_text)
        china = precise + _hits(self.standard, china_text)
        ofac = source == "ofac_recent" or (
            source == "federal_register" and article.agency_group == "OFAC"
        )
        tracks: list[str] = []
        evidence: list[str] = []
        high = False
        if china:
            strong = _hits(self.strong, text)
            supporting = _hits(self.supporting, text)
            if strong or ofac or supporting or trade:
                tracks.append("CHINA_SANCTIONS")
                evidence.extend(_evidence("china", china))
                evidence.extend(_evidence("sanctions", strong))
                evidence.extend(_evidence("supporting", supporting))
                evidence.extend(_evidence("trade_remedy", trade))
                if exception:
                    evidence.append(f"trade_exception:{exception[0]}")
                if ofac and not strong:
                    evidence.append("agency:OFAC")
                high = bool(strong or ofac or trade or (
                    precise and source in {"bis_news", "fincen_enforcement"}
                ))

        # 只有提示类词要求出现在标题或栏目，制裁语境允许来自正文。
        markers = _hits(self.guidance, headline)
        if ofac and not china and not self.general["include_non_china_general_license"]:
            markers = [m for m in markers if m.casefold() not in {"general license", "general licenses"}]

        category = article.source_metadata.get("category") or article.raw_category
        auto = source == "ofac_recent" and category in config["auto_guidance_categories"]
        advisory = source == "fincen_advisories"
        if auto or advisory or markers:
            context = _hits(self.context, text)
            if ofac or context:
                tracks.append("GLOBAL_SANCTIONS_GUIDANCE")
                high = True
                if auto:
                    evidence.append(f"category:{category}")
                if advisory:
                    evidence.append("source:fincen_advisories")
                evidence.extend(_evidence("guidance", markers))
                if not ofac:
                    evidence.extend(_evidence("context", context))
                elif not auto:
                    evidence.append("agency:OFAC")

        return RuleResult(tracks, list(dict.fromkeys(evidence)), high, bool(tracks) and not high)
