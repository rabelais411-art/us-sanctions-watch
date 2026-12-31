"""DingTalk card renderers. The wire budget includes the entire JSON envelope."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from ..classifier.rules_engine import extract_china_excerpts
from ..config import Settings, load_config
from ..models import (AGENCY_LABELS, AGENCY_SHORT_LABELS, EXTERNAL_AGENCIES, MEDIA_AGENCIES,
                      OFFICIAL_AGENCIES, OSINT_AGENCIES, Article, parse_date)
from ..text_format import clean_english_punctuation_in_zh, format_english_paragraphs, strip_invisible
from .base import (article_labels, inspection_notice, is_congress_investigation, original_label,
                   related_coverage_summary, source_display, story_update_notice, web_url)

_LIMIT = 16_000
_LIST_ITEM = re.compile(r"^[ \t]*(?:[-•]|\d+\.)[ \t]+")
_BLOCK_MARKER = re.compile(r"^([ \t]*)(#+|={2,}|-{3,})")
_LINK_DESTINATION = re.compile(r"(?<=\])\((https?://[^()\n]*)\)", re.I)


def _markdown(value: str, *, multiline: bool = False) -> str:
    text = value.replace("\r\n", "\n").replace("\r", "\n") if multiline else " ".join(value.split())
    text = re.sub(r"([\\*_{}\[\]<>#!|~`])", r"\\\1", text)
    # Preserve legacy escaping of link destinations without escaping ordinary parentheses.
    text = _LINK_DESTINATION.sub(r"\\(\1\\)", text)
    # Neutralize list and heading markers at the start of individual lines.
    text = re.sub(r"(?m)^([ \t]*)([+=-])", r"\1\\\2", text)
    return re.sub(r"(?m)^([ \t]*[0-9]+)\.(?=\s)", r"\1\\.", text)


def _size(value: dict | str) -> int:
    # Include the envelope, title and JSON escapes in the webhook byte budget.
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _shorten(text: str, excess: int, suffix: str, minimum: int = 0) -> str:
    # Search the escaped text by character, never cutting a UTF-8 sequence.
    budget = _size(text) - excess
    low, high = min(minimum, len(text)), min(len(text), _LIMIT)
    while low < high:
        mid = (low + high + 1) // 2
        if _size(text[:mid] + suffix) <= budget:
            low = mid
        else:
            high = mid - 1
    return text if low == len(text) else text[:low].rstrip("\\ \n") + suffix


def format_beijing_time(iso_str: str | datetime, *, include_midnight: bool = False) -> str:
    utc = parse_date(iso_str)
    if not include_midnight and not (utc.hour or utc.minute or utc.second or utc.microsecond):
        return utc.strftime("%Y-%m-%d")
    return (utc + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M (北京时间)")


def safe_structured_markdown(text: str) -> str:
    text = clean_english_punctuation_in_zh(strip_invisible(text))
    text = re.sub(r"([\\*_{}\[\]<>!|~`])", r"\\\1", text)
    lines = []
    previous_text = previous_plain = False
    for line in text.split("\n"):
        listed = bool(_LIST_ITEM.match(line))
        prose = bool(line.strip()) and not listed
        plain = prose and not _BLOCK_MARKER.match(line)
        if previous_text and listed:
            lines.append("")
        elif previous_plain and plain:
            lines[-1] = lines[-1].rstrip() + "  "
        lines.append(_BLOCK_MARKER.sub(r"\1\\\2", line))
        previous_text, previous_plain = prose, plain
    return "\n".join(lines)


def _root(base_web_url: str | None) -> str:
    base = web_url((base_web_url or "").strip().rstrip("/"))
    return base if base and not any(c in base for c in "?#\r\n ") else ""


def article_action_links(article: Article, base_web_url: str) -> list[tuple[str, str]]:
    links = []
    if base := _root(base_web_url):
        links.append(("📖 查看云端中英全文", f"{base}/{article.web_archive_path}"))
    if url := web_url(article.url):
        icon = ("🕵️" if article.agency_group in OSINT_AGENCIES else
                "📰" if article.agency_group in MEDIA_AGENCIES else "🏛️")
        links.append((f"{icon} {original_label(article)}", url))
    count = 0
    for attachment in article.attachments:
        url = web_url(attachment.get("url") or "")
        if not url or any(c in url for c in "\r\n"):
            continue
        label = " ".join((attachment.get("label") or "").split())[:32] or "文件"
        prefix = "📄 原文附件：" if article.agency_group in EXTERNAL_AGENCIES else "📄 官方附件："
        links.append((prefix + label, url))
        count += 1
        if count == 2:
            break
    return links


def _link(label: str, url: str) -> str:
    target = quote(url, safe=":/?&=%+#@!$'*,;")
    return f"[{_markdown(label)}]({target})"


def _card(title, text, links, action=True, mobiles=(), at_all=False):
    content = {"title": title[:240], "text": text}
    if action and links:
        content.update(btnOrientation="0", btns=[
            {"title": label, "actionURL": url} for label, url in links
        ])
        return {"msgtype": "actionCard", "actionCard": content}
    if links:
        content["text"] += "\n\n---\n\n" + " · ".join(_link(*link) for link in links)
    payload = {"msgtype": "markdown", "markdown": content}
    if mobiles:
        payload["at"] = {"atMobiles": list(mobiles), "isAtAll": False}
        content["text"] += "\n\n" + " ".join("@" + mobile for mobile in mobiles)
    elif at_all:
        payload["at"] = {"isAtAll": True}
    return payload


def build_article_payload(article: Article, base_web_url: str = "", *, card_mode="compact",
                          use_action_card=True, at_mobiles=(), at_all=False, inline_translation_max_chars=0,
                          settings: Settings | None = None) -> dict:
    labels = article_labels(article, settings)
    zh = " ".join(article.ai_title_zh.split())
    title = f"{labels.prefix} {AGENCY_SHORT_LABELS[article.agency_group]} · {zh or article.title}"
    parts = {"title": "### " + _markdown(f"{labels.prefix} {zh or article.title}")}
    if zh:
        parts["original"] = "> 原标题：" + _markdown(article.title)
    meta = f"**{article.agency_label}** · {format_beijing_time(article.published_at)}"
    if labels.stage:
        meta += f" · **{labels.stage}**"
    parts["meta"] = f"{meta}\n\n来源：{_markdown(source_display(article))}\n\n---"
    if notice := inspection_notice(article):
        parts["inspection"] = "> " + _markdown(notice)
    if update := story_update_notice(article):
        parts["update"] = "**进展更新**\n\n> " + safe_structured_markdown(update)
    if labels.focus:
        parts["focus"] = "**涉华专项标注**\n\n" + safe_structured_markdown(labels.focus)
    guide = article.ai_summary_zh.strip()
    if guide:
        parts["guide"] = "**核心导读**\n\n" + safe_structured_markdown(guide)
    translation = article.ai_translation_zh.strip()
    if translation and (card_mode == "full" or len(translation) <= inline_translation_max_chars):
        parts["body"] = "**中文译文**\n\n" + safe_structured_markdown(translation)
    elif (not guide or card_mode == "full") and article.content_excerpt:
        excerpt = article.content_excerpt
        if not guide and article.is_china_related:
            excerpt = extract_china_excerpts(article, settings or load_config())[:500] or excerpt
        excerpt = "\n\n".join(format_english_paragraphs(excerpt)) or excerpt
        parts["body"] = "**英文原文摘录**\n\n" + _markdown(excerpt, multiline=True)
    if coverage := related_coverage_summary(article):
        parts["coverage"] = "> " + _markdown(coverage)
    if article.agency_group in MEDIA_AGENCIES and article.source_metadata.get("paywalled") is True:
        parts["notice"] = "> 注：外媒报道仅收录官方RSS公开导语，完整正文请打开原文链接。"

    links = article_action_links(article, base_web_url)

    def render():
        return _card(title, "\n\n".join(parts.values()), links, use_action_card, at_mobiles, at_all)

    # Preserve headings, links and mentions. Never cut a signed URL in half.
    payload = render()
    for key in ("body", "guide", "coverage", "original", "title", "update", "focus"):
        excess = _size(payload) - _LIMIT
        if excess <= 0:
            return payload
        if key in parts and len(parts[key]) > 100:
            parts[key] = _shorten(parts[key], excess, "…", minimum=96)
            payload = render()
    while links and _size(payload) > _LIMIT:
        links.remove(max(links, key=lambda pair: _size(pair[1])))
        payload = render()
    if _size(payload) > _LIMIT:
        raise ValueError("DingTalk mention list exceeds message budget")
    return payload


def _home(base_web_url):
    base = _root(base_web_url)
    return [("📖 查看云端归档首页", base + "/")] if base and _size(base) < 3000 else []


def _entry(i, article, base, *, summary=False):
    title = _markdown((article.ai_title_zh.strip() or article.title)[:160])
    if is_congress_investigation(article):
        title = "【国会调查函】" + title
    line = f"{i}. **{title}**\n\n{article.agency_label} · {article.published_at[:10]}"
    if article.legislative_stage_label:
        line += " · " + article.legislative_stage_label
    line += f" · 来源：{_markdown(source_display(article))}"
    if summary:
        brief = article.ai_summary_zh.strip() or article.content_excerpt
        if brief:
            line += "\n\n" + _markdown(brief[:120])
    for label, url in article_action_links(article, base):
        if label.startswith("📄"):
            break
        original = "原文" if article.agency_group in EXTERNAL_AGENCIES else "官方原文"
        link = _link("云端全文" if label.startswith("📖") else original, url)
        if _size(line + link) < 9500:
            line += " · " + link
    return line


def build_burst_digest_payload(articles, base_web_url="", *, use_action_card=True,
                               at_mobiles=(), at_all=False, id_groups=None) -> list[dict]:
    """Record each slice alongside its payload without adding metadata to the wire."""
    title = f"🌐 全球制裁与管制常规动态合集（本轮共 {len(articles)} 条）"
    links = _home(base_web_url)
    payloads, rows, ids = [], [], []

    def render():
        return _card(title, "### " + title + "\n\n" + "\n\n".join(rows), links,
                     use_action_card, at_mobiles, at_all)

    def flush():
        payload = render()
        if _size(payload) > _LIMIT:
            raise ValueError("DingTalk digest entry exceeds message budget")
        payloads.append(payload)
        if id_groups is not None:
            id_groups.append(ids.copy())
        rows.clear()
        ids.clear()

    for i, article in enumerate(articles, 1):
        rows.append(_entry(i, article, base_web_url, summary=True))
        if ids and _size(render()) > _LIMIT:
            last = rows.pop()
            flush()
            rows.append(last)
        ids.append(article.id)
    if ids:
        flush()
    return payloads


def build_weekly_digest_payload(articles, *, start_dt, end_dt, base_web_url, health_failures,
                                heartbeat_when_empty, use_action_card=True) -> dict | None:
    if not articles and not heartbeat_when_empty:
        return None
    title = ("📊 美国制裁与立法态势周报" if articles else "💓 美国制裁监测 · 每周巡检存活心跳")
    title += f"（{start_dt:%m.%d} - {end_dt:%m.%d}）"
    china = [a for a in articles if article_labels(a).focus]
    official = [a for a in china if a.agency_group in OFFICIAL_AGENCIES]
    external = [a for a in china if a.agency_group in EXTERNAL_AGENCIES]
    congress = [a for a in articles if a.is_congress_bill]
    other = [a for a in articles if not article_labels(a).focus and not a.is_congress_bill]
    counts = Counter(a.agency_group for a in articles)
    distribution = " · ".join(f"{label} {counts[key]}" for key, label in AGENCY_LABELS.items())
    failures = [key for key, row in health_failures.items() if row.get("consecutive_failures", 0)]
    health = "正常" if not failures else f"{len(failures)} 项异常，" + _markdown("、".join(failures)[:300])
    parts = [f"### {title}", "**本周概览**",
             f"共 {len(articles)} 条 · 涉华 {len(china)} 条 · 国会立法 {len(congress)} 条",
             distribution, "信源健康状态：" + health]
    links = _home(base_web_url)
    notice = "篇幅有限，更多动态请查看云端归档首页。" if links else "篇幅有限，更多动态请查看完整归档。"

    def render(extra=""):
        return _card(title, "\n\n".join(parts) + extra, links, use_action_card)

    truncated = False
    if articles:
        for label, group in (("🔴本周官方涉华重点动态", official), ("🕵️/📰开源调查与外媒涉华报道", external),
                             ("🏛️国会实质立法推进", congress),
                             ("🌐全球其他管制与提示", other)):
            parts.append("#### " + label)
            if not group:
                parts.append("无")
            if truncated and group:
                parts.append(f"共 {len(group)} 条")
                continue
            for i, article in enumerate(group, 1):
                parts.append(_entry(i, article, base_web_url))
                if _size(render("\n\n" + notice)) > _LIMIT - 512:
                    parts.pop()
                    truncated = True
                    break
    if truncated:
        parts.append(notice)
    return render()


_SOURCE_NAMES = {
    "whitehouse_rss": "白宫总统行动",
    "ofac_recent": "财政部 OFAC 最新行动",
    "treasury_press": "财政部新闻通稿",
    "fincen_advisories": "财政部 FinCEN 提示与警报",
    "fincen_press": "财政部 FinCEN 新闻通稿",
    "fincen_enforcement": "财政部 FinCEN 执法公告",
    "state_rss": "美国国务院新闻通稿",
    "dod_rss": "美国国防部新闻通稿",
    "bis_news": "商务部 BIS 新闻",
    "doj_news": "美国司法部与国家安全司新闻",
    "doj_api": "美国司法部全美检方接口",
    "house_ccp_rss": "众议院涉华特设委员会",
    "occ_rss": "货币监理署 OCC",
    "fed_enforcement_rss": "美联储 FRB",
    "uscc_research": "美中经济与安全审查委员会研究报告",
    "federal_register": "美国联邦公报",
    "govinfo_bills": "美国国会法案（GovInfo）",
    "govinfo_plaw": "美国国会公法（GovInfo）",
    "congress_api": "美国国会立法接口",
    "wikiran": "WikIran 调查",
    "kharon_rss": "Kharon 制裁情报",
    "iranwatch_rss": "Iran Watch 调查",
    "c4ads_rss": "C4ADS 开源调查",
    "occrp_rss": "OCCRP 跨国调查",
    "icij_rss": "ICIJ 跨国调查",
    "theinsider_rss": "The Insider 调查",
    "trmlabs_rss": "TRM Labs 调查",
    "chainalysis_rss": "Chainalysis 调查",
    "sayari_rss": "Sayari 调查",
    "bloomberg_rss": "彭博 Bloomberg",
    "scmp_rss": "南华早报 SCMP",
    "ft_rss": "金融时报 FT",
    "nyt_rss": "纽约时报 NYT",
    "nyt_api": "纽约时报检索接口",
    "_llm_review": "LLM 复核",
}
_FR_BACKED = {
    "whitehouse_rss", "ofac_recent", "treasury_press", "fincen_advisories", "fincen_press",
    "fincen_enforcement", "state_rss", "dod_rss", "bis_news", "doj_news",
}


def build_ops_test_payload(base_web_url="", *, health_failures=None, archive_count=0, now=None,
                           use_action_card=True) -> dict:
    title = "🔧【运维测试】美制裁动态 · 运维与测试群已连通"
    stamp = format_beijing_time(now or datetime.now(timezone.utc), include_midnight=True)
    header = f"### {title}\n\n测试时间：{stamp}\n\n当前云端归档条目数：{archive_count}\n\n**信源健康状态**"
    failures = []
    for source, row in (health_failures or {}).items():
        count = row.get("consecutive_failures", 0)
        if count > 0:
            name = _markdown(_SOURCE_NAMES.get(source, source[:100]))
            error = _markdown(row.get("last_error", "")[:96])
            failures.append(f"**{name}** 连续失败 {count} 次 · {error}")
    text = header + "\n\n" + ("\n\n".join(failures) or "当前全部启用信源正常")
    links = _home(base_web_url)
    payload = _card(title, text, links, use_action_card)
    excess = _size(payload) - _LIMIT
    if excess > 0:
        payload = _card(title, _shorten(text, excess, "…"), links, use_action_card)
    return payload


def build_ops_alert_payload(alerts, base_web_url="", *, use_action_card=True, federal_register_down=False) -> dict:
    alerts = list(alerts)
    federal_register_down = federal_register_down or any(
        a.source == "federal_register" and a.kind.endswith("_down") for a in alerts
    )
    recovered = all(a.kind.endswith("_recovered") for a in alerts)
    title = "✅【系统巡检恢复】" if recovered else "⚠️【系统巡检告警】"
    parts = ["### " + title]
    links = _home(base_web_url)
    for alert in alerts:
        name = _markdown(_SOURCE_NAMES.get(alert.source, alert.source[:100]))
        status = ("已恢复" if alert.kind.endswith("_recovered") else
                  f"连续失败 {alert.consecutive_failures} 次 · {_markdown(alert.last_error[:64])}")
        if alert.kind.endswith("_down") and alert.source in _FR_BACKED and not federal_register_down:
            status += "（联邦公报对应通道正常兜底）"
        parts.append(f"**{name}** {status}")
        if _size(_card(title, "\n\n".join(parts), links, use_action_card)) > _LIMIT:
            parts.pop()
            break
    return _card(title, "\n\n".join(parts), links, use_action_card)
