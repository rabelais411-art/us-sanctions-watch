"""按来源筛选管制行动与合规提示，并独立标出全文中的涉华证据。"""

from __future__ import annotations

import re

from ..config import Settings, load_config
from ..models import (
    BANK_REGULATOR_AGENCIES, EXTERNAL_AGENCIES, LEGISLATIVE_STAGES, SOURCE_CONFIG, Article, RuleResult,
)


def _compile(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(pattern, re.IGNORECASE) for pattern in patterns]


def _hits(patterns: list[re.Pattern[str]], text: str) -> list[str]:
    """每条正则取首次命中，同一词面只保留一份。"""
    return list(dict.fromkeys(m[0] for p in patterns if (m := p.search(text))))


def _evidence(kind: str, terms: list[str]) -> list[str]:
    return [f"{kind}:{term}" for term in terms]


class _ChinaSignals:
    def __init__(self, rules: dict):
        self.negative = _compile([
            r"(?<!\w)" + r"[^\S\n]+".join(map(re.escape, phrase.split())) + r"(?!\w)"
            for phrase in rules["negative_china_phrases"]
        ])
        self.precise = _compile(rules["china_signals"]["high_precision"])
        self.standard = _compile(rules["china_signals"]["standard"])

    def mask(self, text: str) -> str:
        # 等长替换，既保留同篇其他涉华信号，又可按命中位置回取未改写的证据。
        for pattern in self.negative:
            text = pattern.sub(lambda m: " " * len(m[0]), text)
        return text


_CHINA_ANCHOR = re.compile(
    r"^(?:people.?s republic of china|hong kong|maca[uo]|china)[ \t]*:?[ \t]*$"
    r"|\b(?:under )?china, *people.?s republic of\b"
    r"|\bunder the destinations? of [^\n.]{0,120}\bchina\b",
    re.I | re.M,
)


def extract_china_excerpts(article: Article, settings: Settings) -> str:
    """先取国别清单，再取正文截断点以后的证据，最后补充前段。"""
    config = settings.rules["llm_review"]
    remaining = config["max_china_excerpt_chars"]
    if not article.content_text or remaining <= 0:
        return ""
    signals = _ChinaSignals(settings.rules)
    body = re.sub(r"\s+", lambda m: "\n" * min(2, m[0].count("\n")) or " ", article.content_text)
    text = signals.mask(body.replace("\n", " "))
    # Restore the line boundaries without undoing the equal-length negative mask.
    lines = "".join("\n" if ch == "\n" else masked for ch, masked in zip(body, text))
    intervals: list[tuple[int, int]] = []

    def include(start: int, end: int, *, anchor: bool = False) -> None:
        nonlocal remaining
        if not anchor and any(a <= start and end <= b for a, b in intervals):
            return
        width = remaining - bool(intervals)
        if width <= 0:
            return
        if anchor:
            left = max(0, start - min(80, width // 5))
            right = min(len(body), left + width, end + 1200)
        else:
            width = min(width, 500)
            if end - start > width:
                return
            before = body.rfind("\n\n", max(0, end - width), start)
            paragraph = before + 2 if before >= 0 else 0
            left = max(paragraph, start - (width - (end - start)) // 2)
            right = min(len(body), left + width)
            after = body.find("\n\n", end, right)
            right = after if after >= 0 else right
            left = max(paragraph, right - width)
        while left < right and body[left].isspace():
            left += 1
        while right > left and body[right - 1].isspace():
            right -= 1
        if right <= left:
            return
        # Charge only the union, including exactly one separator per gap.
        merged = []
        for a, b in sorted(intervals + [(left, right)]):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        intervals[:] = merged
        remaining = config["max_china_excerpt_chars"] - sum(b - a for a, b in merged) - len(merged) + 1

    anchors = list(_CHINA_ANCHOR.finditer(lines))
    # Prefer actual headings over amendment instructions in a long preamble.
    for match in sorted(anchors, key=lambda m: m[0].lower().startswith("under ")):
        include(*match.span(), anchor=True)
        if remaining <= 1:
            break
    cutoff = config.get("max_input_chars", 4500)
    precise, standard, early = set(), set(), set()
    for patterns, late in (([*signals.precise, _CHINESE_BANK, _CHINESE_COMPANY, _FINANCE_NETWORK], precise),
                           (signals.standard, standard)):
        for pattern in patterns:
            for match in pattern.finditer(text):
                (late if match.start() >= cutoff else early).add(match.span())
    # Keep a terminal address even when a long series of precise hits precedes it.
    ordered = sorted(precise, reverse=True)
    if standard and (not ordered or max(standard) > ordered[0]):
        ordered.insert(1, max(standard))
    ordered.extend(sorted(standard, reverse=True))
    ordered.extend(sorted(early, reverse=True))
    for start, end in ordered:
        if remaining <= 1 and intervals:
            break
        include(start, end)
    return "\n".join(body[a:b] for a, b in intervals)


# 只遮罩保护令处分的固定搭配，避免按距离误伤同句中的经济制裁。正文空白已折叠，换行分隔字段。
_APO = r"(?:apo|administrative protective orders?(?: \(apo\))?)"
_APO_SANCTION = re.compile(
    rf"\b{_APO} (?:violations? )?"
    r"(?:(?:is a violation |is |are )?subject to |(?:may )?results? in )?sanctions?\b"
    r"|\bsanctions? (?:under |for (?:violations? of |violating |failure to comply with )?)?"
    rf"(?:(?:an|the) )?{_APO}\b",
    re.IGNORECASE,
)

# 仅用于判定商务部贸易救济例外。马来西亚企业名中的 Sdn. Bhd. 不代表 SDN 名单。
_TRADE_EXCEPTION = re.compile(
    r"\b(?:export controls?|export administration regulations|export enforcement|"
    r"entity list|unverified list|denied persons list|temporary denial order|"
    r"military end[ -]user|foreign direct product rule|fdpr|icts|connected vehicles?|"
    r"national security|ofac|sdn\s+list|specially designated nationals?|"
    r"sanctions|outbound investment)\b",
    re.IGNORECASE,
)

# 机关特有的缩写及执法表述。EAR 限大写，避免把普通名词 ear 当成管制信号。
_EAR = re.compile(r"\bEAR\b")
_OFAC_GL = re.compile(r"\bGLs?\b")
_FINCEN_MISSION = re.compile(
    r"\bFinCEN is a bureau of the U\.?S\.? Department of the Treasury\b", re.I,
)
_FINCEN_ACTION = re.compile(
    r"\b(?:(?:customs|tariff|embargo|export) evasion|"
    r"(?:evad(?:e[ds]?|ing)|circumvent(?:s|ed|ing)?) (?:U\.?S\.? |international )?embargo(?:es)?|"
    r"311 actions?)\b|§\s*311\b",
    re.IGNORECASE,
)
# 仅补充官方标题中单独使用的简称和倒装用语。
_FINCEN_SHORT_ROUTINE = re.compile(
    r"\b(?:BOI|FBAR.{0,100}(?:deadline|extension)|(?:deadline|extension).{0,100}FBAR|"
    r"real[ -]estate.{0,100}(?:GTOs?|geographic targeting orders?)|"
    r"GTOs?.{0,100}real[ -]estate|marijuana businesses|BSA.{0,80}marijuana)\b",
    re.IGNORECASE,
)
_DOD_ACTION = re.compile(
    r"\b(?:military(?:-industrial)? compan(?:y|ies)|military-industrial complex|"
    r"procurement (?:prohibitions?|bans?|restrictions?)|"
    r"(?:ban|prohibition|restriction)s? on (?:\w+ ){0,3}procurement|"
    r"prohibit(?:s|ed|ing)? (?:\w+ ){0,3}procurement)\b",
    re.IGNORECASE,
)


_CONGRESS_DEEP_SIGNALS = re.compile(
    r"\b(?:(?:section )?1260h|chinese military compan(?:y|ies)|ns-cmic|uflpa|"
    r"uyghur forced labor prevention act|sdn list|specially designated nationals|entity list|"
    r"e\.o\.\s*14105|executive order 14105|outbound investment|section 311|"
    r"hong kong autonomy act|caatsa)\b", re.I,
)
_STATE_ACTION = re.compile(
    r"\b(?:ITAR|international traffic in arms|defense trade controls|DDTC|arms export control act|"
    r"AECA|CAATSA|nonproliferation measures?|statutory debarment|e\.o\.\s*(?:14024|13846)|"
    r"executive order 14024|department of state sanctions action)\b", re.I,
)
_IEEPA = r"IEEPA|international emergency economic powers act"
_BULK_DATA = r"(?:E\.?\s*O\.?\s*|executive order )14117|bulk (?:U\.?S\.? )?sensitive personal data"
_WHITEHOUSE_ACTION = re.compile(
    rf"\b(?:{_IEEPA}|{_BULK_DATA}|(?:E\.?\s*O\.?\s*|executive order )14105)\b", re.I,
)
_WHITEHOUSE_EMERGENCY = re.compile(r"\bnational emergency\b", re.I)
# 完整命令通常说明威胁来自境外。仅有标题的续期公告则须明确以涉外国别或地区为对象。
_WHITEHOUSE_FOREIGN_THREAT = re.compile(
    r"\b(?:foreign policy|foreign adversar(?:y|ies)|outside (?:of )?the United States|"
    r"blocking (?:the )?property|national emergency (?:with respect to|regarding|concerning) "
    r"(?:the (?:situation in|actions and policies of) )?(?:the )?"
    r"(?:Belarus|Burma|China|Cuba|Democratic Republic of the Congo|Ethiopia|Haiti|Hong Kong|"
    r"Iran|Iraq|Lebanon|Libya|Myanmar|Nicaragua|North Korea|DPRK|Russia(?:n Federation)?|"
    r"Somalia|South Sudan|Sudan|Syria|Ukraine|Venezuela|Western Balkans|Yemen|Zimbabwe))\b", re.I,
)
_DOJ_EXPORT = r"(?:smuggl(?:e[ds]?|ing)|(?:unlawful|illegal)(?:ly)? export(?:s|ed|ing|ation)?)"
_DOJ_ITEMS = (
    r"(?:microchips?|chips?|semiconductors?|processors?|GPUs?|drones?|"
    r"military[ -](?:grade|equipment|components?|technology|items?|aircraft)|defense articles?|"
    r"missiles?|munitions?|ammunition)"
)
_DOJ_FORFEITURE = r"(?:forfeit(?:ure|ed|s|ing)?|seiz(?:ure|ed|es|ing))"
_DOJ_ASSET = r"(?:Iranian|IRGC|Russian|North Korean|DPRK|Venezuelan)\b.{0,60}\b(?:oil|tankers?|assets?)"
_DOJ_ACTION = re.compile(
    rf"\b(?:{_IEEPA}|{_BULK_DATA}|ECRA|export control reform act|AECA|arms export control act|"
    r"ITAR|international traffic in arms regulations|disruptive technology strike force|"
    rf"{_DOJ_EXPORT}\b.{{0,120}}\b{_DOJ_ITEMS}|{_DOJ_ITEMS}\b.{{0,120}}\b{_DOJ_EXPORT}|"
    rf"{_DOJ_FORFEITURE}\b.{{0,120}}\b{_DOJ_ASSET}|{_DOJ_ASSET}\b.{{0,120}}\b{_DOJ_FORFEITURE})\b",
    re.I,
)
_DHS_UFLPA_ACTION = re.compile(
    r"\b(?:uflpa|uyghur forced labor prevention act|forced labor enforcement task force|"
    r"fletf|withhold release orders?|customs withhold release)\b", re.I,
)
_DHS_LABOR_CONTEXT = re.compile(r"\b(?:entity list|xinjiang|uyghur|china|prc)\b", re.I)


# 排除联邦公报纯文书表单备案通知（Paperwork Reduction Act / OMB 表单续期，非实质制裁或规则变更）。
_FR_PAPERWORK = re.compile(
    r"\b(?:agency information collection activit(?:y|ies)|"
    r"proposed information collection\s*;\s*comment request|"
    r"information collections? being (?:reviewed by|submitted)|"
    r"submission to the office of management and budget \(omb\))\b",
    re.IGNORECASE,
)
_DOJ_ANTITRUST_ROUTINE = re.compile(
    r"\bproposed final judgment and competitive impact statement\b",
    re.IGNORECASE,
)
_BARE_SANCTION = re.compile(r"^sanction(?:s|ed|ing)?$", re.IGNORECASE)
_DOJ_SANCTIONS_CONTEXT = re.compile(
    r"\b(?:(?:economic|financial|secondary|trade|u\.?s\.?|united states|international|treasury|ofac) sanctions?|"
    r"sanctions? (?:evasion|violations?|violat(?:e[ds]?|ing)|busting|circumvention|regime|program|enforcement|list)|"
    r"(?:violat(?:e[ds]?|ing)|evad(?:e[ds]?|ing)|circumvent(?:s|ed|ing)?)\b[^.\n]{0,80}\bsanctions?|"
    r"sanctioned (?:entit(?:y|ies)|individuals?|persons?|compan(?:y|ies)|banks?|vessels?|tankers?|oil|regime|"
    r"countr(?:y|ies)|russian?|iran(?:ian)?|north korean?|dprk|venezuelan?)|"
    r"national security division|iran(?:ian)?|irgc|russia(?:n)?|north korea(?:n)?|dprk|venezuela(?:n)?|"
    r"belarus(?:ian)?|cuba(?:n)?|syria(?:n)?|houthi)\b",
    re.IGNORECASE,
)


def _is_ita(article: Article) -> bool:
    agencies = article.source_metadata.get("agencies") or []
    slugs = {agency.get("slug") if isinstance(agency, dict) else agency for agency in agencies}
    return "international-trade-administration" in slugs and "industry-and-security-bureau" not in slugs


def _is_bis(article: Article) -> bool:
    """FR 有时将 Commerce 父机构列在 BIS 之前。"""
    if article.source == "bis_news":
        return True
    if article.source != "federal_register" or article.agency_group != "COMMERCE":
        return False
    if article.source_metadata.get("primary_slug") == "industry-and-security-bureau":
        return True
    agencies = article.source_metadata.get("agencies") or []
    slugs = {agency.get("slug") if isinstance(agency, dict) else agency for agency in agencies}
    return "industry-and-security-bureau" in slugs and "international-trade-administration" not in slugs


_EXTERNAL_CORE = re.compile(
    r"\b(?:sanction(?:s|ed|ing)?|OFAC|SDNs?|specially designated nationals?|entity list|"
    r"unverified list|military end[ -]users?|denied persons|temporary denial|section 311|"
    r"primary money laundering|special measures?|chinese military compan(?:y|ies)|1260H|"
    r"NS-CMIC|UFLPA|blocked property|asset freezes?|secondary sanctions?)\b", re.I,
)
_CHINESE_BANK = re.compile(
    r"\b(?:(?:ICBC|CCB)(?: \(Asia\))?|Industrial and Commercial Bank of China|Bank of China(?: \(Hong Kong\))?|"
    r"BOCHK|China Construction Bank|Agricultural (?:Development )?Bank of China|BoComm?(?: Leasing)?|"
    r"Bank of Communications(?: Financial Leasing)?|China Merchants Bank|"
    r"(?:Zhejiang )?Chouzhou Commercial Bank|(?:China )?(?:Zheshang|Guangfa) Bank|Huaxia Bank|"
    r"Bank of (?:Shanghai|Beijing|Ningbo|Jiangsu|Harbin|Dandong)|(?:Harbin|Dandong) Bank|"
    r"Postal Savings Bank(?: of China)?|PSBC|CITIC Bank|Ping An Bank|SPDB|Shanghai Pudong Development Bank|"
    r"China Minsheng Bank|CMBC|China Everbright Bank|Industrial Bank Co\.?|Kunlun Bank|Bank of Kunlun|"
    r"China Development Bank|Export-Import Bank of China|China Exim Bank)(?!\w)", re.I,
)
# Network names can trigger investigation review, but cannot identify a regulated bank.
_FINANCE_NETWORK = re.compile(
    r"\b(?:UnionPay|CIPS|Huione(?: Group| Guarantee)?|Xinbi|CMLN|Chinese money laundering networks?)\b", re.I,
)
_BANK_UNIT = re.compile(
    r"\b(?:banks?|banking|branch(?:es)?|financial institutions?|leasing|clearing|correspondent)\b", re.I,
)
_BANK_ORDER = re.compile(
    r"\b(?:enforcement actions?|cease[ -]and[ -]desist|consent orders?|(?:formal|written) agreements?|"
    r"civil money penalt(?:y|ies)|terminat(?:ions?|es?|ed|ing))\b", re.I,
)
_BANK_COMPLIANCE = re.compile(
    r"\b(?:BSA|Bank Secrecy Act|AML|(?:anti[ -]?)?money[ -]laundering|OFAC|sanctions?|"
    r"suspicious activit(?:y|ies)|correspondent|dollar clearing|compliance)\b", re.I,
)
_BANK_ROUTINE = re.compile(
    r"\b(?:mortgages?|home loans?|statistics|statistical|(?:final|proposed|interim) rules?|"
    r"rulemaking|public comment|policy statements?|requests? for comment)\b", re.I,
)
_FOREIGN_BANK = re.compile(
    r"\b(?:HSBC|TD Bank|Deutsche Bank|Barclays|Standard Chartered|BNP Paribas|Mizuho|MUFG|"
    r"Sumitomo Mitsui|Wells Fargo|Bank of America|Citibank|JPMorgan Chase)\b", re.I,
)
_CHINESE_COMPANY = re.compile(
    r"\b(?:Huawei|SMIC|YMTC|DJI|Hikvision|COSCO|CATL|Byte\s?Dance|TikTok|CXMT|ChangXin|"
    r"ZTE|SenseTime|BGI|Hesai|Megvii|Dahua|Inspur|Loongson|Cambricon|Quectel|WuXi\s*AppTec|"
    r"CRRC|AVIC|NORINCO|CSSC|CETC|CNOOC|Sinopec|CNPC|Wingtech|BOE|Gotion|Autel|Spacety)\b", re.I,
)


class RulesEngine:
    """强信号和机构固有语境确定全球轨道。仅涉华且只有辅助限制词时可进入复核。"""

    def __init__(self, settings: Settings | None = None):
        rules = (settings or load_config()).rules
        self.general = rules["general"]
        self.sources = rules["sources"]
        self.china = _ChinaSignals(rules)
        self.trade = _compile(rules["trade_remedy_patterns"])
        self.domestic = _compile(rules["fincen_domestic_routine_patterns"])
        self.strong = _compile(rules["sanctions_restriction_signals"]["strong"])
        self.external_sanctions = [_EXTERNAL_CORE, *_compile(rules["external_media_sanctions_signals"])]
        self.external_banks = _compile(rules["external_media_bank_signals"])
        self.external_entities = _compile(rules["external_media_counterparty_or_entity_signals"])
        self.supporting = _compile(rules["sanctions_restriction_signals"]["supporting"])
        guidance = rules["guidance_alert_signals"]
        self.guidance = _compile(guidance["title_or_category"])
        self.context = _compile(guidance["sanctions_context_for_general_agencies"])

    def _fields(self, article: Article) -> tuple[str, str]:
        """分别返回标题与类别检索区、完整检索区。法案不扫描附件和元数据。"""
        body = article.content_text
        if article.is_congress_bill:
            end = self.sources["congress"]["bill_scan_chars"]
            # 先按原始字符截取，再折叠 PDF 和预格式法案的行内换行。
            return article.title, article.title + "\n" + " ".join(body[:end].split())
        headline = article.title + "\n" + article.raw_category
        body = " ".join(body.split())
        if article.agency_group == "FINCEN":
            # 只剥离检索副本中的文末使命说明，原文仍完整保留。
            body = _FINCEN_MISSION.split(body, maxsplit=1)[0]
        text = headline + "\n" + body
        if categories := article.source_metadata.get("categories"):
            text += "\n" + "\n".join(categories)
        if article.source == "bis_news":
            text += "\n" + "\n".join(article.source_metadata.get("country_tags") or [])
        if article.source == "federal_register":
            abstract = " ".join((article.source_metadata.get("abstract") or "").split())
            if article.agency_group == "FINCEN":
                abstract = _FINCEN_MISSION.split(abstract, maxsplit=1)[0]
            text += "\n" + abstract
        return headline, text

    def classify(self, article: Article) -> RuleResult:
        result = self._evaluate(article)
        article.match_tracks = result.match_tracks.copy()
        article.matched_rules = result.matched_rules.copy()
        article.is_china_related = "CHINA_SANCTIONS" in result.match_tracks
        if not article.is_china_related:
            article.china_focus_zh = ""
        return result

    def _external(self, article: Article, text: str) -> RuleResult:
        masked = self.china.mask(text)
        china = _hits(self.china.precise + self.china.standard, masked)
        named = _hits([_CHINESE_COMPANY, _CHINESE_BANK, _FINANCE_NETWORK], masked)
        if not (china or named):
            return RuleResult([], [], False, False)
        strict = _hits(self.external_sanctions, text)
        tags = [tag for tag in article.source_metadata.get("categories", [])
                if article.agency_group == "NYT" and tag.casefold() == "embargoes and sanctions"]
        if not (strict or tags):
            return RuleResult([], [], False, False)
        banks = _hits(self.external_banks, text)
        entities = _hits(self.external_entities, text)
        if not (banks or entities or named):
            return RuleResult([], [], False, False)
        evidence = (_evidence("china", china + named) + _evidence("sanctions", strict)
                    + _evidence("category", tags) + _evidence("bank", banks) + _evidence("entity", entities))
        return RuleResult(["CHINA_SANCTIONS"], list(dict.fromkeys(evidence)),
                          high_confidence=False, gray_zone=True)

    def _bank_regulator(self, article: Article, text: str) -> RuleResult:
        masked = self.china.mask(text)
        named = _hits([_CHINESE_BANK], masked)
        china = _hits(self.china.precise + self.china.standard, masked)
        units = _hits([_BANK_UNIT], text)
        # A foreign bank's Shanghai or Hong Kong branch alone is not a Chinese bank.
        if not named and (not china or not units or _FOREIGN_BANK.search(article.title)):
            return RuleResult([], [], False, False)
        orders = _hits([_BANK_ORDER], text)
        compliance = _hits([_BANK_COMPLIANCE], text)
        if not orders and (not compliance or _BANK_ROUTINE.search(article.title)):
            return RuleResult([], [], False, False)
        evidence = (_evidence("china", china + named) + _evidence("bank", units)
                    + _evidence("enforcement", orders + compliance))
        return RuleResult(["CHINA_SANCTIONS"], list(dict.fromkeys(evidence)),
                          high_confidence=False, gray_zone=True)

    def _evaluate(self, article: Article) -> RuleResult:
        source = article.source
        config = self.sources[SOURCE_CONFIG[source]]
        congress_bill = article.is_congress_bill
        if not config["enabled"] or (congress_bill and article.legislative_stage not in LEGISLATIVE_STAGES):
            return RuleResult([], [], False, False)

        headline, text = self._fields(article)
        if source == "federal_register" and _FR_PAPERWORK.search(headline):
            return RuleResult([], [], False, False)

        ofac = source == "ofac_recent" or (
            source == "federal_register" and article.agency_group == "OFAC"
            and article.source_metadata.get("primary_slug") in (None, "foreign-assets-control-office")
        )
        investment = (source == "federal_register"
                      and article.source_metadata.get("primary_slug") == "investment-security-office")
        bis = _is_bis(article)
        fincen = article.agency_group == "FINCEN"
        signal_text = _APO_SANCTION.sub(lambda m: " " * len(m[0]), text)
        if article.agency_group in BANK_REGULATOR_AGENCIES:
            return self._bank_regulator(article, signal_text)
        if article.agency_group in EXTERNAL_AGENCIES or source == "uscc_research":
            return self._external(article, signal_text)
        strong = _hits(self.strong, signal_text)
        if _EAR.search(text):
            strong.append("EAR")
        if fincen and (match := _FINCEN_ACTION.search(text)):
            strong.append(match[0])
        if article.agency_group == "DOD" and (match := _DOD_ACTION.search(text)):
            strong.append(match[0])
        if article.agency_group == "STATE" and (match := _STATE_ACTION.search(text)):
            strong.append(match[0])
        if article.agency_group == "DHS":
            action = _DHS_UFLPA_ACTION.search(text)
            if not action and _DHS_LABOR_CONTEXT.search(text):
                action = re.search(r"\bforced labor\b", text, re.I)
            if not action:
                return RuleResult([], [], False, False)
            strong.append(action[0])

        # 综合法案的目录可能占满前段。全文仅补查专项法条、名单和制度名。
        full_text = article.title + "\n" + " ".join(article.content_text.split()) if congress_bill else text
        if (congress_bill or source == "house_ccp_rss") and not strong:
            if match := _CONGRESS_DEEP_SIGNALS.search(full_text):
                strong.append(match[0])
            elif source == "house_ccp_rss":
                strong.extend(_hits(self.external_sanctions, signal_text))
            if not strong:
                return RuleResult([], [], False, False)

        trade: list[str] = []
        exception = None
        if source == "federal_register" and article.agency_group == "COMMERCE" and not bis:
            trade = _hits(self.trade, text)
            if trade:
                exception = _TRADE_EXCEPTION.search(signal_text)
                if not exception and not self.general["include_trade_remedies"]:
                    return RuleResult([], [], False, False)

        china_text = self.china.mask(full_text)
        precise = _hits(self.china.precise, china_text)
        china = precise + _hits(self.china.standard, china_text)
        supporting = _hits(self.supporting, text) if china else []
        if article.agency_group == "WHITEHOUSE":
            if match := _WHITEHOUSE_ACTION.search(text):
                strong.append(match[0])
            elif _WHITEHOUSE_EMERGENCY.search(text) and (match := _WHITEHOUSE_FOREIGN_THREAT.search(text)):
                strong.append(match[0])
            if not (strong or supporting):
                return RuleResult([], [], False, False)
        if article.agency_group == "DOJ":
            action = _DOJ_ACTION.search(text)
            if action:
                strong.append(action[0])
            if _DOJ_ANTITRUST_ROUTINE.search(headline) and not (china or action):
                return RuleResult([], [], False, False)
            if strong and all(_BARE_SANCTION.fullmatch(term) for term in strong):
                if not (china or _DOJ_SANCTIONS_CONTEXT.search(text)):
                    strong.clear()
            if not strong:
                return RuleResult([], [], False, False)
        if fincen and not china and (_hits(self.domestic, headline) or _FINCEN_SHORT_ROUTINE.search(headline)):
            lead = _APO_SANCTION.sub(
                lambda m: " " * len(m[0]),
                headline + "\n" + " ".join(article.content_text[:4000].split()),
            )
            if not (_hits(self.strong, lead) or _EAR.search(lead) or _FINCEN_ACTION.search(lead)
                    or re.search(rf"\b(?:{_IEEPA}|trading with the enemy act)\b", lead, re.I)):
                return RuleResult([], [], False, False)
        markers = _hits(self.guidance, headline)
        advisory = source == "fincen_advisories"
        context = _hits(self.context, signal_text) if advisory or markers or fincen else []
        statute = any(c.casefold() in {"ieepa", "international emergency economic powers act",
                                       "trading with the enemy act"} for c in context)
        if fincen and not (strong or china or statute):
            notice = " ".join(text.split())
            if _hits(self.domestic, notice) or _FINCEN_SHORT_ROUTINE.search(notice):
                return RuleResult([], [], False, False)

        if ofac:
            if not china and not self.general["include_non_china_general_license"]:
                markers = [m for m in markers if m.casefold() not in {"general license", "general licenses"}]
            elif match := _OFAC_GL.search(headline):
                markers.append(match[0])

        category = article.source_metadata.get("category") or article.raw_category
        auto = source == "ofac_recent" and category in config["auto_guidance_categories"]
        if fincen and china:
            context.extend(china)
        control = bool(ofac or bis or strong)
        guidance = bool(auto or (markers and (control or context))
                        or (fincen and statute and re.search(r"\bwhistleblower", text, re.I))
                        or (advisory and (context or strong or china)))
        if investment and not (strong or china or statute):
            return RuleResult([], [], False, False)
        if not (control or guidance or (china and (supporting or trade or investment))):
            return RuleResult([], [], False, False)

        tracks = []
        evidence = _evidence("china", china)
        if china:
            tracks.append("CHINA_SANCTIONS")
        if control:
            tracks.append("GLOBAL_SANCTIONS_CONTROL")
        evidence.extend(_evidence("sanctions", strong))
        evidence.extend(_evidence("supporting", supporting))
        evidence.extend(_evidence("trade_remedy", trade))
        if exception:
            evidence.append(f"trade_exception:{exception[0]}")
        if ofac or bis:
            evidence.append("agency:OFAC" if ofac else "agency:BIS")
        if guidance:
            tracks.append("GLOBAL_SANCTIONS_GUIDANCE")
            if auto:
                evidence.append(f"category:{category}")
            if advisory:
                evidence.append("source:fincen_advisories")
            evidence.extend(_evidence("guidance", markers))
            if not ofac:
                evidence.extend(_evidence("context", context))

        high = bool(control or guidance or trade or investment or (precise and source == "fincen_enforcement"))
        return RuleResult(tracks, list(dict.fromkeys(evidence)), high, bool(tracks) and not high)
