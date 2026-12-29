"""Reader-facing typography for bilingual reviews and published excerpts."""

import re


_INVISIBLE = str.maketrans("", "", "\u200b\u200c\u200d\ufeff\u00ad")
_PARENS = re.compile(r"\([^()]*\)|（[^（）]*）")
_INNER_COMMA = re.compile(r"(?<=[A-Za-z0-9.])，(?=[A-Za-z0-9.])")
_COMPANY_COMMA = re.compile(r"(?<![A-Za-z])((?:Inc|Ltd|Corp|Co)\.|LLC|L\.P\.|S\.A\.)，(?=[A-Za-z])")


def strip_invisible(text: str) -> str:
    return text.translate(_INVISIBLE).replace("\r\n", "\n").replace("\r", "\n")


def clean_english_punctuation_in_zh(text: str) -> str:
    text = _PARENS.sub(lambda m: _INNER_COMMA.sub(", ", m[0]), text)
    return _COMPANY_COMMA.sub(r"\1, ", text)


_SYSTEM_REASONS = ("未取得有效复核结果", "未命中筛选规则", "保留受保护来源的高置信度规则命中")
_ENUM = r"(?:CHINA_SANCTIONS|GLOBAL_SANCTIONS_CONTROL|GLOBAL_SANCTIONS_GUIDANCE)"
_COUNT = r"(?:[一二三两123][条个](?:候选)?轨道|[一二三两]轨)"
_TRACK = rf"(?:{_ENUM}(?:\s*轨道)?|{_COUNT}|涉华(?:候选)?轨道|全球制裁[^，。；]*?轨道)"
_PREFIX = r"[，、；]?\s*(?:故|因此|所以|应|遂|并)?"
_NO_CHINA = re.compile(rf"{_PREFIX}不保留\s*(?:涉华|CHINA_SANCTIONS)\s*(?:候选)?(?:轨道)?")
_TRACK_CLAUSE = re.compile(
    rf"{_PREFIX}(?:"
    rf"(?:予以?)?(?:保留|符合|匹配|归入|纳入|适用)\s*(?:(?:候选轨道\s*)?{_TRACK}|候选轨道)"
    rf"(?:\s*(?:与|及|和|、|，|或|以及)\s*{_TRACK})*(?:\s*(?:{_COUNT}|轨道|匹配))?"
    rf"|属于\s*{_ENUM}(?:\s*轨道)?"
    rf"|与(?:候选)?轨道\s*(?:{_ENUM})?\s*匹配"
    rf"|{_COUNT}均适用)"
)


def clean_reason_zh(text: str) -> str:
    text = text.strip()
    if not text or any(phrase in text for phrase in _SYSTEM_REASONS):
        return text
    base = clean_english_punctuation_in_zh(strip_invisible(text))
    had_terminal = base.endswith(("。", "！", "？", ".", "!", "?"))

    def china_conclusion(match: re.Match) -> str:
        if "不涉华" in match.string[:match.start()]:
            return ""
        return "；不涉华" if match[0].startswith("；") else "，不涉华"

    cleaned = _NO_CHINA.sub(china_conclusion, base)
    cleaned = _TRACK_CLAUSE.sub("", cleaned)
    cleaned = re.sub(r"(属于[^，。；]*?)轨道", r"\1范畴", cleaned)
    cleaned = re.sub(rf"{_ENUM}|{_COUNT}|候选轨道|(?<![\u4e00-\u9fff])轨道(?![\u4e00-\u9fff])", "", cleaned)
    track_modified = cleaned != base
    cleaned = re.sub(r"[，、；](?:\s*[，、；])+", lambda m: "；" if "；" in m[0] else "，", cleaned)
    cleaned = re.sub(r"[，、；]\s*(?=[。！？])|(?<=[。！？])\s*[，、；。]+", "", cleaned)
    cleaned = cleaned.strip().lstrip("，、；。 \n\t").rstrip("，、； \n\t")
    if not cleaned:
        return "符合制裁与出口管制监测收录范围。"
    if (track_modified or had_terminal) and not cleaned.endswith(("。", "！", "？", ".", "!", "?")):
        return cleaned + "。"
    return cleaned


_LABEL = re.compile(r"(?:AGENCY|ACTION|SUMMARY|DATES|ADDRESSES|FOR FURTHER INFORMATION CONTACT)\s*:")
_URL_LEAD = re.compile(r"\b(?:or|at|on|to|via|see|website:)$", re.I)
_STANDALONE = re.compile(
    r"^[_=*#-]{3,}$|^<DOC>$|^\[.*\]$|^\(\s*printed page\b|^BILLING CODE\b|^RIN\s+|^\d+\s+CFR\b"
    r"|^(?:[•●▪]|\d{1,3})$"
)
_NEW_BLOCK = re.compile(
    r"^[A-Z][A-Z /&-]{2,}:|^(?:Authority|Dated|Signed|List of Subjects)\s*:"
    r"|^(?:[•●▪*-]|\d+\.|[A-Z]\.|\((?:\d{1,3}|[a-z]{1,3}|[A-Z])\)|SEC(?:TION)?\.?\s+\d+\.?)\s+"
)
_CONTINUATION = re.compile(
    r"[,;(]$|\b(?:of|in|to|for|and|or|the|a|an|by|on|at|with|from|under|into|that|which|who|whose|"
    r"as|is|are|was|were|be|been|has|have|had|not|less|more|section|pursuant|v\.)$", re.I
)
_SENTENCE_END = (".", "?", "!", ":", "]", '."', ".”", ".'", ".)")


def _english_lines(block: str) -> list[str]:
    lines = []
    for raw in block.split("\n"):
        line = raw.strip()
        if not line:
            continue
        if lines and (_LABEL.fullmatch(lines[-1]) or (
            _URL_LEAD.search(lines[-1]) and line.startswith(("http://", "https://", "www."))
        )):
            lines[-1] += " " + line
        else:
            lines.append(line)
    return lines


def format_english_paragraphs(text: str) -> list[str]:
    paragraphs = []
    for block in re.split(r"\n[ \t]*\n+", strip_invisible(text)):
        if not block.strip():
            continue
        if "\n" not in block:
            paragraphs.append(block)
            continue
        prev = ""
        for curr in _english_lines(block):
            if curr.isupper() or _STANDALONE.match(curr):
                paragraphs.append(curr)
                prev = ""
                continue
            if _NEW_BLOCK.match(curr):
                paragraphs.append(curr)
                prev = curr
                continue
            if prev and ("a" <= curr[0] <= "z" or _CONTINUATION.search(prev)
                         or (len(prev) >= 52 and not prev.endswith(_SENTENCE_END))):
                paragraphs[-1] += " " + curr
            else:
                paragraphs.append(curr)
            prev = curr
    return paragraphs


def format_chinese_paragraphs(text: str) -> list[str]:
    paragraphs = []
    for block in clean_english_punctuation_in_zh(strip_invisible(text)).split("\n\n"):
        if not block.strip():
            continue
        lines = block.split("\n")
        if len(lines) > 1 and not any(line.startswith("</") for line in lines):
            paragraphs.extend(line for line in lines if line.strip())
        else:
            paragraphs.append(block)
    return paragraphs
