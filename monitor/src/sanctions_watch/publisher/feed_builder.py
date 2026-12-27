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

from ..models import Article, canonical_url, iso_utc, parse_date
from ..notifiers.base import TRACK_LABELS as TRACK_NAMES, article_labels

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


_STYLE = """
*{box-sizing:border-box}
body{margin:0;background:#edf4f8;color:#102e48;font:17px/1.75 system-ui,sans-serif;overflow-wrap:anywhere}
main,header div{max-width:810px;margin:auto;padding:0 clamp(16px,5vw,42px)}
header{background:#082f4f;border-bottom:4px solid #12aba6;padding:16px 0;font-weight:700}
header a{color:white;text-decoration:none;letter-spacing:.08em}
main{padding-block:26px 60px}
h1,h2{line-height:1.35;margin:12px 0}h1{font-size:clamp(24px,4.5vw,34px)}h2{font-size:20px}
a{color:#075f91;text-underline-offset:.2em}
small,time{color:#476577;font-size:14px}
article,li{background:white;border:1px solid #dae5eb;border-radius:12px;padding:clamp(15px,4vw,32px)}
span{display:inline-block;background:#dcf2f3;color:#075f62;padding:2px 9px;border-radius:5px;
font-size:14px;margin:2px 6px 2px 0;font-weight:600}
.china{background:#ffebe5;color:#962c21}
.stage{background:#f0eafa;color:#50357d}
.focus{background:#fff1ef;color:#962c21;border-color:#b02a20}
.button{display:block;text-align:center;color:white;background:#075985;border-radius:8px;
font-weight:700;text-decoration:none;padding:12px;margin:20px 0}
aside{background:#eff7fc;border-left:4px solid #147c96;padding:5px 16px;margin:20px 0}
aside p,.body,.translation{white-space:pre-wrap}
.translation{font-size:18px;line-height:1.85}
.original{color:#476577;margin:0 0 16px;line-height:1.5}
.body{font:18px/1.8 Georgia,serif;color:#162f43}
ul{padding:0;list-style:none}li{margin:12px 0}li a{display:block;font-size:19px;font-weight:650;
line-height:1.5;text-decoration:none;margin-top:8px}li a:hover{text-decoration:underline}
"""


def _page(title: str, content: str, home: str) -> str:
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(title)} · 美国制裁动态</title><style>{_STYLE}</style></head>
<body><header><div><a href="{home}">美国制裁动态</a></div></header>
<main>{content}</main></body></html>
"""


def _meta(item: dict, stage: str) -> str:
    badges = f'<span>{escape(item["agency_label"])}</span>'
    if stage:
        badges += f'<span class="stage">{escape(stage)}</span>'
    for track in item["match_tracks"]:
        css = "china" if track == "CHINA_SANCTIONS" else "global"
        badges += f'<span class="{css}">{escape(TRACK_NAMES.get(track, track))}</span>'
    date = parse_date(item["published_at"]).strftime("%Y-%m-%d %H:%M UTC")
    return f"{badges} <time>{date}</time>"


def _focus(text: str) -> str:
    return f'<aside class="focus"><h2>涉华专项标注</h2><p>{escape(text)}</p></aside>' if text else ""


def _article_html(item: dict) -> str:
    labels = article_labels(item)
    title_zh = (item.get("ai_title_zh") or "").strip()
    title = f'{labels.prefix} {title_zh or item["title"]}'
    if title_zh:
        heading = f'<h1>{escape(title)}</h1><p class="original" lang="en">{escape(item["title"])}</p>'
    else:
        heading = f'<h1 lang="en">{escape(title)}</h1>'
    guide = "".join(
        f"<h2>{label}</h2><p>{escape(item[key])}</p>"
        for key, label in (("ai_summary_zh", "中文导读"), ("ai_reason_zh", "研判依据"))
        if item[key]
    )
    translation = item.get("ai_translation_zh") or ""
    translated = (f'<h2>中文译文</h2><div class="translation">{escape(translation)}</div>'
                  if translation.strip() else "")
    files = ""
    for attachment in item["attachments"]:
        url = attachment["url"]
        try:
            canonical_url(url)  # Validate the scheme but preserve signed query strings.
        except ValueError:
            continue
        files += f'<p><a href="{escape(url)}">{escape(attachment["label"] or url)}</a></p>'
    link = f'<a class="button" href="{escape(item["url"])}">打开官方原文 ↗</a>'
    notice = "<p>此处收录节选，全文请查看官方原文。</p>" if item["content_truncated"] else ""
    body = escape(item["content_text"]) or "未获取到正文，请查看官方原文或附件。"
    return _page(title, f"""<p><a href="../index.html">← 最新动态</a></p>
<article>{_meta(item, labels.stage)}{heading}{link}
{_focus(labels.focus)}
{'<aside>' + guide + '</aside>' if guide else ''}
{translated}
<h2>官方原文</h2>{notice}<div class="body" lang="en">{body}</div>
{'<h2>官方附件</h2>' + files if files else ''}{link}</article>""", "../index.html")


def _index_row(item: dict) -> str:
    labels = article_labels(item)
    title_zh = (item.get("ai_title_zh") or "").strip()
    url = item["web_archive_path"]
    title = escape(f'{labels.prefix} {title_zh or item["title"]}')
    if title_zh:
        link = f'<a href="{url}">{title}</a><small lang="en">{escape(item["title"])}</small>'
    else:
        link = f'<a href="{url}" lang="en">{title}</a>'
    summary = item.get("ai_summary_zh")
    guide = f"<details><summary>中文导读</summary><p>{escape(summary)}</p></details>" if summary else ""
    return f'<li>{_meta(item, labels.stage)}{link}{_focus(labels.focus)}{guide}</li>\n'


def _index_html(index: dict) -> str:
    rows = "".join(_index_row(item) for item in index["items"])
    update = parse_date(index["generated_at"]).strftime("%Y-%m-%d %H:%M UTC")
    return _page("最新动态", f"""<h1>最新动态</h1>
<small>更新于 {update} · 收录 {index["total_count"]} 条</small>
<ul>{rows}</ul>""" if rows else "<h1>最新动态</h1><p>暂无符合规则的动态。</p>", "index.html")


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
        data.setdefault("ai_title_zh", "")
        data.setdefault("ai_translation_zh", "")
        data.setdefault("is_china_related", "CHINA_SANCTIONS" in data["match_tracks"])
        data.setdefault("china_focus_zh", "")
        data.setdefault("legislative_stage", "")
        data.setdefault("legislative_stage_label", "")
        data.setdefault("is_stage_update", False)
        article = Article(**{f.name: data[f.name] for f in fields(Article) if f.init and f.name != "native_id"})
        # Native IDs are hashed, never serialized. Use the archived identity for retries.
        article.id = article_id
        article.article_path = data["article_path"]
        article.web_archive_path = data["web_archive_path"]
        return article

    def publish(self, articles: Iterable[Article], *, now: datetime | None = None) -> dict:
        path = self.feed_dir / "index.json"
        old = {}
        by_id = {}
        if path.exists():
            old = json.loads(path.read_text(encoding="utf-8"))
            if old["schema_version"] != 1 or not isinstance(old["items"], list):
                raise ValueError("Unsupported feed index")
            for item in old["items"]:
                _check_paths(item)
                by_id[item["id"]] = item

        changed = False
        for article in articles:
            data = article.to_dict()
            _check_paths(data)
            canonical_url(data["url"])
            changed |= write_json_atomic(self.feed_dir / data["article_path"], data)
            changed |= _write_atomic(self.feed_dir / data["web_archive_path"], _article_html(data))
            by_id[article.id] = article.to_index_item()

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
        if index != old:
            write_json_atomic(path, index)
        return index
