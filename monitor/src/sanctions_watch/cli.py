"""Console entry point for scheduled and manual monitoring."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from .config import load_config
from .models import SOURCE_CONFIG
from .notifiers import NotificationOutcome, build_notifiers
from .notifiers.base import TRACK_LABELS, article_labels
from .pipeline import repair_feed, run_pipeline, select_sources


def _nonnegative(value: str) -> int:
    try:
        number = int(value)
        if number >= 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("请提供非负整数")


def _sources(value: str) -> set[str]:
    try:
        return select_sources(part.strip() for part in value.split(","))
    except ValueError:
        names = sorted(set(SOURCE_CONFIG) | set(SOURCE_CONFIG.values()))
        raise argparse.ArgumentTypeError("可选采集源为 " + "、".join(names)) from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sanctions-watch", description="美国制裁与立法动态监测")
    parser.add_argument("--config", type=Path, help="规则 YAML 文件，默认 config/rules.yaml")
    parser.add_argument("--state-dir", type=Path, default=Path("data"), help="去重及通道记录目录")
    parser.add_argument("--feed-dir", type=Path, default=Path("feed"), help="静态站点输出目录")
    parser.add_argument("--base-web-url", default=os.getenv("FEED_BASE_WEB_URL", ""),
                        help="云端阅读页所在的站点根地址")
    parser.add_argument("--sources", type=_sources, help="采集源或分组，以英文逗号分隔")
    parser.add_argument("--since-days", type=_nonnegative, help="回溯天数，0 表示仅今天（UTC）")
    parser.add_argument("--max-notify-per-run", type=_nonnegative, help="本轮最多推送的文章数")
    parser.add_argument("--dry-run", action="store_true", help="仅采集和筛选，不写入、不通知")
    parser.add_argument("--repair-feed", action="store_true", help="清洗归档、恢复立法阶段并补译，不发送通知")
    parser.add_argument("--no-notify", action="store_true", help="正常归档，本轮不发送通知")
    parser.add_argument("--test-notify", action="store_true", help="只向已配置的通道发连通性测试消息")
    parser.add_argument("--output-preview", action="store_true", help="在控制台列出新增命中的标题和轨道")
    return parser


def _preview(text: str) -> str:
    # Preview titles may contain arbitrary remote text. Keep them on one line.
    text = " ".join(text.split())
    for name in ("SMTP_PASS", "CONGRESS_API_KEY", "LLM_API_KEY", "FEISHU_WEBHOOK_URL",
                 "FEISHU_WEBHOOK_SECRET", "DINGTALK_WEBHOOK_URL", "DINGTALK_WEBHOOK_SECRET"):
        if value := os.getenv(name, "").strip():
            text = text.replace(value, "***")
    return text


def _deliveries(outcomes: list[NotificationOutcome]) -> int:
    failures = 0
    for name in dict.fromkeys(o.channel for o in outcomes):
        receipts = [o for o in outcomes if o.channel == name]
        sent = sum(o.sent for o in receipts)
        failed = sum(o.failed for o in receipts)
        warnings = sum(len(o.errors) for o in receipts)
        failures += failed
        print(f"  {name}　成功 {sent}，失败 {failed}，异常提示 {warnings}")
    return failures


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.test_notify and (args.no_notify or args.dry_run or args.repair_feed):
        parser.error("连通性测试需要发送消息，不能和禁止发送的选项同时使用")
    try:
        path = args.config
        if path is None and Path("config/rules.yaml").is_file():
            path = Path("config/rules.yaml")
        settings = load_config(path)
        if args.repair_feed:
            repair = repair_feed(settings, state_dir=args.state_dir, feed_dir=args.feed_dir,
                                 base_web_url=args.base_web_url, dry_run=args.dry_run)
            mode = "试运行，未写入或联网" if args.dry_run else "归档修复完成"
            print(f"{mode}　清洗移除 {repair.removed} 条，正文修复 {repair.repaired} 条，"
                  f"LLM 补译 {repair.translated} 条")
            return 0
        if args.test_notify:
            channels = build_notifiers(settings, base_web_url=args.base_web_url)
            outcomes = [n.send_test() for n in channels if n.enabled]
            print(f"通知连通性测试　已配置 {len(outcomes)} 个通道")
            return 1 if _deliveries(outcomes) else 0

        result = run_pipeline(
            settings, state_dir=args.state_dir, feed_dir=args.feed_dir, base_web_url=args.base_web_url,
            sources=args.sources, since_days=args.since_days, max_notify_per_run=args.max_notify_per_run,
            dry_run=args.dry_run, no_notify=args.no_notify,
        )
        mode = "试运行，未写入或推送" if args.dry_run else ("仅归档" if args.no_notify else "监测完成")
        print(f"美国制裁动态 · {mode}")
        print(f"采集 {result.collected} 条，重复 {result.duplicates} 条，"
              f"规则候选 {result.candidates} 条，新增命中 {len(result.hits)} 条")
        if not args.dry_run and not args.no_notify:
            print(f"尝试推送 {result.attempted} 条，限额顺延 {result.deferred} 条，"
                  f"补推归档读取失败 {result.retry_load_errors} 条")
            _deliveries(result.outcomes)
        if args.output_preview:
            for article in result.hits:
                labels = [TRACK_LABELS[t] for t in article.match_tracks]
                print(f"  {article.published_at[:10]}　{article.agency_label}　"
                      f"[{' / '.join(labels)}] {article_labels(article).prefix} {_preview(article.title)}")
        # Transient delivery errors must not prevent CI from committing successful receipts.
        return 0
    except Exception as exc:
        print(f"监测未完成（{type(exc).__name__}），请核对配置、归档和运行环境。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
