"""SPEC 2.5–2.6. Only the directory is capped. Individual archives are permanent."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable
from dataclasses import fields
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET

from ..models import (AGENCY_LABELS, EXTERNAL_AGENCIES, MEDIA_AGENCIES, Article, canonical_url,
                      iso_utc, merge_related_coverage, parse_date)
from ..notifiers.base import TRACK_LABELS as TRACK_NAMES, article_labels, source_display, source_domain
from ..text_format import (clean_english_punctuation_in_zh, clean_reason_zh, format_chinese_paragraphs,
                           format_english_paragraphs, strip_invisible)

FEED_TITLE = "US Sanctions & Legislation Watch"
INDEX_LIMIT = 500


def _write_atomic(path: Path, text: str) -> bool:
    data = text.encode("utf-8")
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
            output.close()  # Windows requires the handle to be closed before replace.
            os.replace(temporary, path)
        except BaseException:
            output.close()
            temporary.unlink(missing_ok=True)
            raise
    return True


def write_json_atomic(path: Path, data: dict) -> bool:
    """Return whether any bytes changed. Never truncate an existing file in place."""
    return _write_atomic(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _check_id(article_id: str) -> None:
    if not re.fullmatch(r"[a-z0-9-]+-\d{8}-[a-f0-9]{10}", article_id, re.ASCII):
        raise ValueError("Invalid article ID")


def _check_paths(item: dict) -> None:
    key = item["id"]
    _check_id(key)
    if item["article_path"] != f"articles/{key}.json" or item["web_archive_path"] != f"web/{key}.html":
        raise ValueError("Archive paths must match the article ID")


def _web_root(value: str) -> str:
    if not value.strip():
        return ""
    parts = urlsplit(value)
    if parts.query or parts.fragment:
        raise ValueError("Expected a site root without query or fragment")
    return canonical_url(value) + "/"


_TRACKS = {"CHINA_SANCTIONS": "china", "GLOBAL_SANCTIONS_CONTROL": "control",
           "GLOBAL_SANCTIONS_GUIDANCE": "guidance"}

_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#edf4f8;color:#102e48;
font:17px/1.75 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
word-break:normal;overflow-wrap:break-word;line-break:strict;text-autospace:normal}
main,header div{max-width:810px;margin:auto;padding:0 clamp(16px,5vw,42px)}
header{background:#082f4f;border-bottom:4px solid #12aba6;padding:16px 0;font-weight:700}
header a{color:white;text-decoration:none;letter-spacing:.08em}
main{padding-block:26px 60px}
h1,h2{line-height:1.35;margin:12px 0}h1{font-size:clamp(24px,4.5vw,34px)}h2{font-size:20px}
a{color:#075f91;text-underline-offset:.2em}
article a:not(.button){overflow-wrap:anywhere}
[lang="en"]{word-break:normal;overflow-wrap:break-word;hyphens:none}
small,time{color:#476577;font-size:14px}
article,li{background:white;border:1px solid #dae5eb;border-radius:12px;padding:clamp(15px,4vw,32px)}
span{display:inline-block;background:#dcf2f3;color:#075f62;padding:2px 9px;border-radius:5px;
font-size:14px;margin:2px 6px 2px 0;font-weight:600}
.china{background:#ffebe5;color:#962c21}
.stage{background:#f0eafa;color:#50357d}
.source{background:#e8f0f6;color:#264e69;overflow-wrap:anywhere}
.coverage-badge{background:#e7eef6;color:#274c6b}
.focus{background:#fff1ef;color:#962c21;border-color:#b02a20}
.update{background:#eef7f1;color:#185538;border-color:#2b7a52}
.coverage-list{margin-top:22px;padding-top:14px;border-top:1px solid #dae5eb}
.coverage-item{margin:10px 0;padding:12px 14px;border:1px solid #dae5eb;border-radius:8px;background:#f7fbfd}
.coverage-item a{font-weight:650;text-decoration:none}
.coverage-item a:hover{text-decoration:underline}
.coverage-item p{margin:6px 0 0;font-size:15.5px;line-height:1.65}
.button{display:block;text-align:center;color:white;background:#075985;border-radius:8px;
font-weight:700;text-decoration:none;padding:12px;margin:20px 0}
aside{background:#eff7fc;border-left:4px solid #147c96;border-radius:0 8px 8px 0;padding:14px 18px;margin:20px 0}
aside h2{font-size:17px;margin:14px 0 6px}
aside h2:first-child{margin-top:0}
aside p{margin:0 0 .6em;white-space:pre-line;line-height:1.78}
.translation{font-size:17.5px;line-height:1.85}
.original{color:#476577;margin:0 0 16px;line-height:1.5}
.body{font-size:17px;line-height:1.78;color:#162f43}
.body p,.translation p{margin:0 0 .85em;white-space:pre-line}
.body p:last-child,.translation p:last-child,aside p:last-child{margin-bottom:0}
ul{padding:0;list-style:none}li{margin:12px 0}li a{display:block;font-size:19px;font-weight:650;
text-decoration:none;margin:10px 0 4px;line-height:1.48}li a:hover{text-decoration:underline}
li small{display:block;line-height:1.45;margin:2px 0 8px}
details{margin-top:10px}
details summary{cursor:pointer;font-weight:600;color:#075985}
details p{margin:8px 0 0;white-space:pre-line}
fieldset{border:0;padding:0;margin:12px 0;display:flex;gap:6px;flex-wrap:wrap}
label{cursor:pointer;padding:4px 10px;border:1px solid #7895a8;border-radius:8px;font-size:15px}
label:has(:checked){background:#075985;color:#fff;border-color:#075985}
input{accent-color:#12aba6;margin:0 6px 0 0}
label:focus-within{outline:3px solid #e49025;outline-offset:2px}
.subscribe{float:right;letter-spacing:normal}
article:has(#read-zh:checked) .english,article:has(#read-en:checked) .chinese{display:none}
@media(prefers-color-scheme: dark){
  body{background:#101923;color:#e1ebf2;color-scheme:dark}
  article,li{background:#192936;border-color:#3d5162}
  a{color:#8cd5ff}small,time,.original{color:#b4c9d8}.body{color:#e1ebf2}
  details summary{color:#8cd5ff}
  aside{background:#20394c}.focus,.china{background:#502c32;color:#ffc7bd}
  .update{background:#183829;color:#a8e5c3;border-color:#4aa374}
  .coverage-badge{background:#22384c;color:#b8d7f0}
  .source{background:#263d52;color:#c3e2fa}
  .coverage-list{border-color:#3d5162}
  .coverage-item{background:#162430;border-color:#3d5162}
  span{background:#103f46;color:#9aefeb}.stage{background:#392d58;color:#e4d6ff}
}
"""
_STYLE += "".join(
    f'main:has(#track-{key}:checked) li:not([data-track-{key}="1"]){{display:none}}\n'
    for key in _TRACKS.values()
) + "".join(
    f'main:has(#agency-{key}:checked) li:not([data-agency="{key}"]){{display:none}}\n'
    for key in AGENCY_LABELS
)


def _radios(name: str, label: str, options: dict[str, str]) -> str:
    fields = "".join(
        f'<label><input type="radio" name="{name}" id="{name}-{key}" value="{key}"'
        f'{" checked" if i == 0 else ""}>{escape(text)}</label>'
        for i, (key, text) in enumerate(options.items())
    )
    return f'<fieldset aria-label="{label}">{fields}</fieldset>'


def _page(title: str, content: str, home: str) -> str:
    subscribe = ('<a class="subscribe" href="feed.xml" type="application/atom+xml">订阅 Atom</a>'
                 if home == "index.html" else "")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · 美国制裁动态</title><style>{_STYLE}</style></head>
<body><header><div>{subscribe}<a href="{home}">美国制裁动态</a></div></header>
<main>{content}</main></body></html>
"""


def _meta(item: dict, stage: str) -> str:
    badges = f'<span>{escape(item["agency_label"])}</span>'
    badges += f'<span class="source">来源：{escape(source_display(item))}</span>'
    if stage:
        badges += f'<span class="stage">{escape(stage)}</span>'
    for track in item["match_tracks"]:
        css = "china" if track == "CHINA_SANCTIONS" else "global"
        badges += f'<span class="{css}">{escape(TRACK_NAMES.get(track, track))}</span>'
    coverage_count = item.get("related_coverage_count")
    if coverage_count is None:
        coverage_count = len(item.get("related_coverage") or ())
    if coverage_count > 0:
        badges += f'<span class="coverage-badge">+{int(coverage_count)} 家同期报道</span>'
    stamp = item["published_at"]
    date = stamp[:10] if stamp.endswith("T00:00:00Z") else parse_date(stamp).strftime("%Y-%m-%d %H:%M UTC")
    return f"{badges} <time>{date}</time>"


def _focus(text: str) -> str:
    text = clean_english_punctuation_in_zh(strip_invisible(text))
    return f'<aside class="focus"><h2>涉华专项标注</h2><p>{escape(text)}</p></aside>' if text else ""


def _story_update(item: dict) -> str:
    note = clean_english_punctuation_in_zh(strip_invisible(item.get("story_update_note_zh") or "")).strip()
    if not note:
        return ""
    parent_link = ""
    parent_id = (item.get("story_parent_id") or "").strip()
    if parent_id:
        try:
            _check_id(parent_id)
            parent_link = f'<p><a href="{escape(parent_id)}.html">查看前情主报道 →</a></p>'
        except ValueError:
            pass
    return f'<aside class="update"><h2>进展更新</h2><p>{escape(note)}</p>{parent_link}</aside>'


def _related_coverage_html(item: dict) -> str:
    rows = item.get("related_coverage") or []
    if not rows:
        return ""
    blocks = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = row.get("url") or ""
        try:
            url = canonical_url(url)
        except ValueError:
            continue
        agency = escape(str(row.get("agency_label") or row.get("agency_group") or ""))
        stamp = str(row.get("published_at") or "")
        date = stamp[:10] if stamp.endswith("T00:00:00Z") else (
            parse_date(stamp).strftime("%Y-%m-%d %H:%M UTC") if stamp else "")
        tag = '<span class="coverage-badge">此前报道</span>' if row.get("relation") == "prior_report" else ""
        title_zh = clean_english_punctuation_in_zh(strip_invisible(str(row.get("ai_title_zh") or ""))).strip()
        title_en = str(row.get("title") or "").strip()
        headline = title_zh or title_en
        if not headline:
            continue
        sub = f'<small lang="en">{escape(title_en)}</small>' if title_zh and title_en else ""
        brief = clean_english_punctuation_in_zh(strip_invisible(str(row.get("ai_summary_zh") or ""))).strip()
        summary_html = f"<p>{escape(brief)}</p>" if brief else ""
        blocks.append(
            f'<div class="coverage-item"><div><span>{agency}</span>{tag}<time>{escape(date)}</time></div>'
            f'<div><a href="{escape(url)}">{escape(headline)} ↗</a>{sub}</div>{summary_html}</div>'
        )
    if not blocks:
        return ""
    return f'<section class="coverage-list"><h2>同期与其他信源报道（{len(blocks)}）</h2>' + "".join(blocks) + "</section>"


def _paragraphs(paragraphs: list[str]) -> str:
    # Keep both newlines in get_text(): html.parser collapses a whitespace-only text node.
    return "\n<!---->\n".join(f"<p>{escape(p)}</p>" for p in paragraphs)


def _article_html(item: dict) -> str:
    labels = article_labels(item)
    title_zh = (item.get("ai_title_zh") or "").strip()
    title = f'{labels.prefix} {title_zh or item["title"]}'
    if title_zh:
        heading = f'<h1>{escape(title)}</h1><p class="original" lang="en">{escape(item["title"])}</p>'
    else:
        heading = f'<h1 lang="en">{escape(title)}</h1>'
    metadata = item.get("source_metadata", {})
    if metadata.get("public_inspection") is True and (date := metadata.get("scheduled_publication_date")):
        heading += f"<p>联邦公报提前公示，预计正式刊登日期 {escape(date)}</p>"
    elif metadata.get("previously_public_inspection") and (date := metadata.get("formal_publication_date")):
        heading += f"<p>联邦公报正式刊登日期 {escape(date)}</p>"
    summary = clean_english_punctuation_in_zh(strip_invisible(item["ai_summary_zh"]))
    reason = clean_reason_zh(item["ai_reason_zh"])
    guide = "".join(f"<h2>{label}</h2><p>{escape(value)}</p>"
                    for label, value in (("中文导读", summary), ("研判依据", reason)) if value)
    translation = item.get("ai_translation_zh") or ""
    paragraphs = _paragraphs(format_chinese_paragraphs(translation))
    translated = ""
    if paragraphs:
        switch = _radios("read", "阅读模式", {"both": "中英对照", "zh": "仅看中文", "en": "仅看英文"})
        translated = (switch + '<section class="chinese"><h2>中文译文</h2>'
                      f'<div class="translation">{paragraphs}</div></section>')
    files = ""
    for attachment in item["attachments"]:
        url = attachment["url"]
        try:
            canonical_url(url)  # Validate the scheme but preserve signed query strings.
        except ValueError:
            continue
        files += f'<p><a href="{escape(url)}">{escape(attachment["label"] or url)}</a></p>'
    external = item["agency_group"] in EXTERNAL_AGENCIES
    original = {"WIKIRAN": "WikIran 调查原文", "KHARON": "Kharon 调查原文",
                "IRANWATCH": "Iran Watch 调查原文", "C4ADS": "C4ADS 调查原文", "OCCRP": "OCCRP 调查原文",
                "ICIJ": "ICIJ 调查原文", "THEINSIDER": "The Insider 调查原文",
                "TRMLABS": "TRM Labs 调查原文", "CHAINALYSIS": "Chainalysis 调查原文",
                "SAYARI": "Sayari 调查原文"}.get(
        item["agency_group"], "外媒原文" if external else "官方原文")
    domain = source_domain(item["url"])
    suffix = f"（{escape(domain)}）" if domain else ""
    link = f'<a class="button" href="{escape(item["url"])}">打开{original}{suffix} ↗</a>'
    heading_en = original
    notice = f"<p>此处收录节选，全文请查看{original}。</p>" if item["content_truncated"] else ""
    if item["agency_group"] in MEDIA_AGENCIES and metadata.get("paywalled") is True:
        heading_en = "外媒公开导语"
        notice = "<p>此处收录外媒官方RSS公开导语摘要，完整报道请打开原文链接。</p>"
    body = _paragraphs(format_english_paragraphs(item["content_text"]))
    if not body:
        body = f"<p>未获取到正文，请查看{original}或附件。</p>"
    attachments = "<h2>原文附件</h2>" if external else "<h2>官方附件</h2>"
    coverage_html = _related_coverage_html(item)
    return _page(title, f"""<p><a href="../index.html">← 最新动态</a></p>
<article>{_meta(item, labels.stage)}{heading}{link}
{_story_update(item)}
{_focus(labels.focus)}
{'<aside>' + guide + '</aside>' if guide else ''}
{translated}
<section class="english"><h2>{heading_en}</h2>{notice}<div class="body" lang="en">{body}</div></section>
{coverage_html}
{attachments + files if files else ''}{link}</article>""", "../index.html")


def _index_row(item: dict) -> str:
    labels = article_labels(item)
    title_zh = (item.get("ai_title_zh") or "").strip()
    url = item["web_archive_path"]
    title = escape(f'{labels.prefix} {title_zh or item["title"]}')
    if title_zh:
        link = f'<a href="{url}">{title}</a><small lang="en">{escape(item["title"])}</small>'
    else:
        link = f'<a href="{url}" lang="en">{title}</a>'
    summary = clean_english_punctuation_in_zh(strip_invisible(item.get("ai_summary_zh") or ""))
    guide = f"<details><summary>中文导读</summary><p>{escape(summary)}</p></details>" if summary else ""
    attrs = " ".join(f'data-track-{key}="{int(track in item["match_tracks"])}"'
                     for track, key in _TRACKS.items())
    return (f'<li data-agency="{escape(item["agency_group"])}" {attrs}>'
            f'{_meta(item, labels.stage)}{link}{_focus(labels.focus)}{guide}</li>\n')


def _index_html(index: dict) -> str:
    rows = "".join(_index_row(item) for item in index["items"])
    update = parse_date(index["generated_at"]).strftime("%Y-%m-%d %H:%M UTC")
    tracks = {"all": "全部分类", **{key: TRACK_NAMES[t] for t, key in _TRACKS.items()}}
    filters = _radios("track", "分类筛选", tracks) + _radios("agency", "机构筛选", {"all": "全部机构", **AGENCY_LABELS})
    listing = f"<ul>{rows}</ul>" if rows else "<p>暂无符合规则的动态。</p>"
    return _page("最新动态", f"""<h1>最新动态</h1>
<small>更新于 {update} · 收录 {index["total_count"]} 条</small>
{filters}{listing}""", "index.html")


def _atom(index: dict) -> str:
    base = index["base_web_url"]
    root = ET.Element("feed", xmlns="http://www.w3.org/2005/Atom")
    ET.SubElement(root, "title").text = index["feed_title"]
    ET.SubElement(root, "id").text = base + "feed.xml" if base else uuid5(NAMESPACE_URL, FEED_TITLE).urn
    ET.SubElement(root, "updated").text = index["generated_at"]
    ET.SubElement(ET.SubElement(root, "author"), "name").text = "SanctionsWatch"
    ET.SubElement(root, "link", rel="self", href=base + "feed.xml", type="application/atom+xml")
    for item in index["items"]:
        entry = ET.SubElement(root, "entry")
        ET.SubElement(entry, "id").text = uuid5(NAMESPACE_URL, FEED_TITLE + "/" + item["id"]).urn
        ET.SubElement(entry, "title").text = (
            article_labels(item).prefix + " " + (item.get("ai_title_zh") or item["title"]))
        ET.SubElement(entry, "published").text = item["published_at"]
        ET.SubElement(entry, "updated").text = item.get("fetched_at") or item["published_at"]
        ET.SubElement(entry, "link", rel="alternate", href=base + item["web_archive_path"])
        ET.SubElement(entry, "link", rel="related", href=canonical_url(item["url"]))
        ET.SubElement(entry, "summary").text = item.get("ai_summary_zh") or item.get("content_excerpt") or item["title"]
    xml = ET.tostring(root, encoding="unicode", xml_declaration=True)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", xml) + "\n"


class FeedBuilder:
    def __init__(self, feed_dir: str | Path, base_web_url: str = ""):
        self.feed_dir = Path(feed_dir)
        self.base_web_url = _web_root(base_web_url)

    def load_article(self, article_id: str) -> Article:
        """Rehydrate a published notification even after it has left the index."""
        _check_id(article_id)
        path = self.feed_dir / "articles" / f"{article_id}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        _check_paths(data)
        if data["id"] != article_id:
            raise ValueError("Archive ID mismatch")
        # Older schema-1 archives predate bilingual review and legislative stages.
        data["fetched_at"] = data.get("fetched_at") or data["published_at"]
        data.setdefault("ai_title_zh", "")
        data.setdefault("ai_translation_zh", "")
        data.setdefault("is_china_related", "CHINA_SANCTIONS" in data["match_tracks"])
        data.setdefault("china_focus_zh", "")
        data.setdefault("legislative_stage", "")
        data.setdefault("legislative_stage_label", "")
        data.setdefault("is_stage_update", False)
        data.setdefault("related_coverage", [])
        data.setdefault("story_parent_id", "")
        data.setdefault("story_update_note_zh", "")
        article = Article(**{f.name: data[f.name] for f in fields(Article) if f.init and f.name != "native_id"})
        # Native IDs are hashed, never serialized. Use the archived identity for retries.
        article.id = article_id
        article.article_path = data["article_path"]
        article.web_archive_path = data["web_archive_path"]
        return article

    def read_index(self) -> dict:
        path = self.feed_dir / "index.json"
        if not path.exists():
            return {}
        old = json.loads(path.read_text(encoding="utf-8"))
        if old["schema_version"] != 1 or not isinstance(old["items"], list):
            raise ValueError("Unsupported feed index")
        for item in old["items"]:
            _check_paths(item)
        return old

    def publish(self, articles: Iterable[Article], *, now: datetime | None = None,
                replace_index: bool = False, exclude_from_index: Iterable[str] = ()) -> dict:
        path = self.feed_dir / "index.json"
        old = self.read_index()
        by_id = {} if replace_index else {item["id"]: item for item in old.get("items", [])}

        changed = False
        for article in articles:
            data = article.to_dict()
            _check_paths(data)
            canonical_url(data["url"])
            changed |= write_json_atomic(self.feed_dir / data["article_path"], data)
            changed |= _write_atomic(self.feed_dir / data["web_archive_path"], _article_html(data))
            by_id[article.id] = article.to_index_item()

        for key in exclude_from_index:
            by_id.pop(key, None)
        items = sorted(by_id.values(), key=lambda i: parse_date(i["published_at"]), reverse=True)[:INDEX_LIMIT]
        index = {
            "schema_version": 1,
            "generated_at": old.get("generated_at"),
            "feed_title": FEED_TITLE,
            "base_web_url": self.base_web_url or _web_root(old.get("base_web_url", "")),
            "total_count": len(items),
            "items": items,
        }
        # A no-op cron run must not create a commit just to advance a timestamp.
        if changed or index != old:
            index["generated_at"] = iso_utc(now or datetime.now(timezone.utc))
        _write_atomic(self.feed_dir / "index.html", _index_html(index))
        _write_atomic(self.feed_dir / "feed.xml", _atom(index))
        if index != old:
            write_json_atomic(path, index)
        return index

    def merge_archives(self, base_dir: Path, local_dir: Path, changed_ids: Iterable[str]) -> dict:
        """Replay a rejected CI commit onto the remote feed without reviving retired rows."""
        base, local = FeedBuilder(base_dir), FeedBuilder(local_dir)
        remote_index, local_index = self.read_index(), local.read_index()
        before = {row["id"] for row in base.read_index().get("items", [])}
        remote = {row["id"] for row in remote_index.get("items", [])}
        incoming = {row["id"] for row in local_index["items"]}
        removed = before - (remote & incoming)
        if not self.base_web_url and not remote_index:
            self.base_web_url = _web_root(local_index["base_web_url"])

        updates = []
        for key in sorted(set(changed_ids) | (incoming - before)):
            item = local.load_article(key)
            if key not in remote and key not in incoming:
                removed.add(key)  # Permanently archive older hits outside the capped index.
            if (self.feed_dir / item.article_path).is_file():
                current = self.load_article(key)
                old = base.load_article(key) if (base_dir / item.article_path).is_file() else None
                # Prefer the formal text on either side. For other simultaneous edits
                # keep the remote article, then carry over independent Chinese edits.
                promote = (current.source_metadata.get("public_inspection") is True
                           and item.source_metadata.get("previously_public_inspection") is True)
                other = current
                if current != old and not promote:
                    item, other = current, item
                for field in ("ai_title_zh", "ai_translation_zh", "ai_summary_zh",
                              "ai_reason_zh", "china_focus_zh", "story_parent_id", "story_update_note_zh"):
                    text = getattr(other, field)
                    existing = getattr(item, field)
                    if text and (not existing or (old and existing == getattr(old, field))):
                        setattr(item, field, text)
                if item.related_coverage or other.related_coverage:
                    item.related_coverage = merge_related_coverage(
                        item.related_coverage, other.related_coverage, limit=50)
            updates.append(item)
        return self.publish(updates, exclude_from_index=removed)
