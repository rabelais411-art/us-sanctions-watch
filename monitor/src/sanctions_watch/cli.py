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
from .pipeline import (MissingOpsWebhook, notify_pending, repair_feed, run_ops_test, run_pipeline,
                       run_weekly_digest, select_sources)
from .publisher.state_store import SourceHealthStore, StateStore


def _nonnegative(value: str) -> int:
    try:
        number = int(value)
        if number >= 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("请提供非负整数")


def _positive(value: str) -> int:
    number = _nonnegative(value)
    if not number:
        raise argparse.ArgumentTypeError("请提供正整数")
    return number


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
    parser.add_argument("--merge-state-from", type=Path, metavar="DIR",
                        help="仅合并另一目录的去重状态、通道回执和健康记录")
    parser.add_argument("--feed-dir", type=Path, default=Path("feed"), help="静态站点输出目录")
    parser.add_argument("--base-web-url", default=os.getenv("FEED_BASE_WEB_URL", ""),
                        help="云端阅读页所在的站点根地址")
    parser.add_argument("--sources", type=_sources, help="采集源或分组，以英文逗号分隔")
    parser.add_argument("--force-poll", action="store_true", help="本轮忽略信源巡检间隔")
    parser.add_argument("--since-days", type=_nonnegative, help="回溯天数，0 表示仅今天（UTC）")
    parser.add_argument("--max-notify-per-run", type=_nonnegative, help="本轮最多推送的文章数")
    parser.add_argument("--dry-run", action="store_true", help="仅采集和筛选，不写入、不通知")
    parser.add_argument("--repair-feed", action="store_true", help="清洗归档、恢复立法阶段并补译，不发送通知")
    parser.add_argument("--no-notify", action="store_true", help="正常归档，本轮不发送通知")
    parser.add_argument("--notify-only", action="store_true", help="仅派发待推文章和运维告警")
    parser.add_argument("--weekly-digest", action="store_true", help="仅生成钉钉周报或存活心跳")
    parser.add_argument("--digest-days", type=_positive, help="周报回溯天数")
    parser.add_argument("--github-output", type=Path, help="追加 GitHub Actions 待推状态")
    parser.add_argument("--test-notify", action="store_true", help="只向已配置的通道发连通性测试消息")
    parser.add_argument("--test-ops", action="store_true", help="只向独立钉钉运维群发送自检卡")
    parser.add_argument("--ops-preview", type=_nonnegative, default=0, help="运维群静默预览最新归档条数")
    parser.add_argument("--output-preview", action="store_true", help="在控制台列出新增命中的标题和轨道")
    return parser


def _preview(text: str) -> str:
    # Preview titles may contain arbitrary remote text. Keep them on one line.
    text = " ".join(text.split())
    for name in ("SMTP_PASS", "CONGRESS_API_KEY", "NYT_API_KEY", "LLM_API_KEY", "FEISHU_WEBHOOK_URL",
                 "FEISHU_WEBHOOK_SECRET", "DINGTALK_WEBHOOK_URL", "DINGTALK_WEBHOOK_SECRET",
                 "DINGTALK_OPS_WEBHOOK_URL", "DINGTALK_OPS_WEBHOOK_SECRET", "DINGTALK_AT_MOBILES"):
        if value := os.getenv(name, "").strip():
            text = text.replace(value, "***")
            if name == "DINGTALK_AT_MOBILES":
                for phone in value.split(","):
                    if phone.strip():
                        text = text.replace(phone.strip(), "***")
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
    if args.ops_preview > 0 and not args.test_ops:
        parser.error("--ops-preview 大于 0 时必须配合 --test-ops")
    if args.test_ops and any((args.merge_state_from is not None, args.notify_only, args.weekly_digest,
                              args.test_notify, args.no_notify, args.dry_run, args.repair_feed)):
        parser.error("--test-ops 不能和其他运行模式同时使用")
    if args.merge_state_from is not None:
        if any((args.notify_only, args.no_notify, args.dry_run, args.repair_feed,
                args.weekly_digest, args.test_notify)):
            parser.error("--merge-state-from 不能和其他运行模式同时使用")
        if not args.merge_state_from.is_dir():
            parser.error("--merge-state-from 需要一个已存在的状态目录")
    if args.notify_only and (args.dry_run or args.no_notify or args.repair_feed or args.test_notify
                             or args.weekly_digest):
        parser.error("--notify-only 不能和其他运行模式同时使用")
    if args.weekly_digest and (args.no_notify or args.repair_feed or args.test_notify):
        parser.error("--weekly-digest 不能和禁止通知、修复归档或连通性测试同时使用")
    if args.test_notify and (args.no_notify or args.dry_run or args.repair_feed):
        parser.error("连通性测试需要发送消息，不能和禁止发送的选项同时使用")
    try:
        if args.merge_state_from is not None:
            state = StateStore(args.state_dir)
            health = SourceHealthStore(args.state_dir)
            changed_state = state.merge_from(args.merge_state_from)
            changed_health = health.merge_from(args.merge_state_from)
            if changed_state:
                state.save()
            if changed_health:
                health.save()
            print("状态合并完成")
            return 0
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

        paths = dict(state_dir=args.state_dir, feed_dir=args.feed_dir, base_web_url=args.base_web_url)
        if args.test_ops:
            outcomes = run_ops_test(settings, **paths, preview_count=args.ops_preview)
            print(f"钉钉运维群自检　归档预览 {len(outcomes) - 1} 条")
            return 1 if _deliveries(outcomes) else 0
        if args.weekly_digest:
            outcome = run_weekly_digest(settings, **paths, days=args.digest_days, dry_run=args.dry_run)
            print("周报试运行，未推送" if args.dry_run else "钉钉周报")
            return 1 if _deliveries([outcome]) else 0
        options = dict(**paths, sources=args.sources, max_notify_per_run=args.max_notify_per_run)
        if args.notify_only:
            result = notify_pending(settings, **options)
            mode = "待推派发完成"
        else:
            result = run_pipeline(settings, **options, since_days=args.since_days, dry_run=args.dry_run,
                                  no_notify=args.no_notify, force_poll=args.force_poll)
            mode = "试运行，未写入或推送" if args.dry_run else ("仅归档" if args.no_notify else "监测完成")
        if args.github_output:
            with args.github_output.open("a", encoding="utf-8") as output:
                print(f"has_pending_notify={str(result.pending_notifications).lower()}", file=output)
        print(f"美国制裁动态 · {mode}")
        merged_note = f"，跨源挂靠 {result.merged} 条" if result.merged else ""
        print(f"采集 {result.collected} 条，重复 {result.duplicates} 条{merged_note}，"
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
    except MissingOpsWebhook as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"监测未完成（{type(exc).__name__}），请核对配置、归档和运行环境。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
