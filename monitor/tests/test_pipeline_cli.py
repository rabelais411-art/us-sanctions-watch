"""Offline integration checks for collection, publication, receipts and CLI entry points."""

import json
import runpy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import yaml

from sanctions_watch import cli, pipeline
from sanctions_watch.collectors import collect_all
from sanctions_watch.config import DEFAULT_RULES_PATH, load_config
from sanctions_watch.models import LEGISLATIVE_STAGES, Article
from sanctions_watch.notifiers import NotificationOutcome
from sanctions_watch.publisher import FeedBuilder, StateStore


ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 27, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for key in ("SMTP_USER", "SMTP_PASS", "FEISHU_WEBHOOK_URL", "DINGTALK_WEBHOOK_URL",
                "FEED_BASE_WEB_URL", "FEISHU_WEBHOOK_SECRET", "DINGTALK_WEBHOOK_SECRET"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("smtplib.SMTP_SSL", lambda *a, **kw: pytest.fail("Live SMTP"))


def entry(number=1, title=None, source="ofac_recent"):
    return Article(source, title or f"PRC sanctions guidance {number}", f"https://example.gov/{number}",
                   NOW - timedelta(minutes=number), "First paragraph.\n\nFull release.",
                   native_id=f"native-{number}", fetched_at=NOW,
                   legislative_stage="COMMITTEE_REPORTED" if source == "govinfo_bills" else "")


@pytest.fixture
def run(tmp_path, monkeypatch):
    settings = load_config(environ={})

    def execute(rows, *, hours=0, **options):
        monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: rows)
        return pipeline.run_pipeline(
            settings, state_dir=tmp_path / "data", feed_dir=tmp_path / "feed",
            now=NOW + timedelta(hours=hours), **options,
        )
    return execute


def notifier(name, *, success=True):
    bot = Mock(channel=name, enabled=True)
    bot.send.return_value = bot.send_test.return_value = NotificationOutcome(
        name, sent=int(success), failed=int(not success)
    )
    return bot


def _bill(stage, source="congress_api", *, day=0, title="Export Controls Act", **metadata):
    return Article(
        source, title, f"https://example.gov/{source}/42", NOW + timedelta(days=day),
        "Section 2. Export controls apply to Macau.",
        source_metadata={"bill_id": "119-hr-42", **metadata}, legislative_stage=stage, fetched_at=NOW,
    )


def fr_notice(inspection):
    number = "2026-26493"
    return Article("federal_register", "Chinese military company removal under 1260H" if inspection
                   else "Section 1260H list revision", f"https://example.gov/{'pi' if inspection else 'fr'}",
                   NOW + timedelta(days=1 if inspection else 2), "ChangXin Memory Technologies",
                   native_id=number, agency_group="DOD", source_metadata={
                       "document_number": number, "public_inspection": inspection,
                   })


@pytest.mark.parametrize("legacy", [False, True])
def test_fr_cross_day_delivery_once(run, tmp_path, legacy, monkeypatch):
    bot = notifier("dingtalk")
    pi, official = fr_notice(True), fr_notice(False)
    pi.raw_category = "Notice · 提前公示"
    pi.source_metadata["scheduled_publication_date"] = official.published_at[:10]
    pi.attachments = [{"label": "提前公示 PDF", "url": "https://example.gov/pi.pdf"}]
    official.raw_category = "Notice"
    official.content_text = "Final notice for ChangXin Memory Technologies."
    official.content_truncated = True
    official.attachments = [{"label": "PDF", "url": "https://www.govinfo.gov/formal.pdf"}]
    official.source_metadata["body_html_url"] = "https://example.gov/full"
    assert pi.id != official.id and pi.url != official.url
    assert run([pi], hours=24, notifiers=[bot]).attempted == 1
    feed = FeedBuilder(tmp_path / "feed")
    pi.ai_title_zh, pi.ai_summary_zh, pi.ai_translation_zh = "名单更新", "导读", "译文"
    pi.china_focus_zh = "长鑫存储"
    feed.publish([pi], now=NOW + timedelta(hours=24))
    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda *args: pytest.fail("Repeated review"))
    state = tmp_path / "data" / "state.json"
    data = json.loads(state.read_text("utf-8"))
    assert data["schema_version"] == 1
    record = data["seen_ids"][pi.id]
    assert record["pushed_channels"] == ["dingtalk"] and record["document_number"] == "2026-26493"
    if legacy:
        del record["document_number"]
        state.write_text(json.dumps(data), encoding="utf-8")
    store = StateStore(state.parent)
    assert store.find_id(official) == store.record(official) == pi.id
    run([official], hours=48, dry_run=True, notifiers=[bot])
    assert feed.load_article(pi.id).url == pi.url
    result = run([official], hours=48, notifiers=[bot])
    assert result.duplicates == 1 and not result.hits and result.candidates == result.attempted == 0
    assert not result.pending_notifications
    updated = feed.load_article(pi.id)
    for field in ("id", "article_path", "web_archive_path", "ai_title_zh", "ai_summary_zh",
                  "ai_translation_zh", "china_focus_zh", "is_china_related", "published_at", "fetched_at"):
        assert getattr(updated, field) == getattr(pi, field)
    for field in ("title", "url", "raw_category", "content_text", "content_truncated", "attachments"):
        assert getattr(updated, field) == getattr(official, field)
    assert updated.source_metadata == {**pi.source_metadata, **official.source_metadata,
                                       "formal_publication_date": official.published_at[:10],
                                       "previously_public_inspection": True}
    assert feed.read_index()["items"] == [updated.to_index_item()]
    html = (tmp_path / "feed" / pi.web_archive_path).read_text("utf-8")
    assert official.url in html and official.attachments[0]["url"] in html and "提前公示" not in html
    restored = StateStore(state.parent)
    assert restored.seen_ids[pi.id]["url"] == official.url
    assert restored.seen_urls[official.url] == restored.seen_urls[pi.url] == pi.id
    assert restored.seen_ids[pi.id]["pushed_channels"] == ["dingtalk"]
    assert not run([official], hours=49, no_notify=True, notifiers=[bot]).pending_notifications
    bot.send.assert_called_once()


def test_fr_reconcile_transfers_receipts_by_number(tmp_path):
    pi, official = fr_notice(True), fr_notice(False)
    store = StateStore(tmp_path)
    store.mark_pushed(store.record(pi, now=NOW), "dingtalk")
    store.reconcile([pi, official], [official])
    store.save(now=NOW)
    restored = StateStore(tmp_path)
    assert restored.seen_ids[pi.id]["retired"]
    assert restored.seen_ids[official.id]["document_number"] == "2026-26493"
    assert restored.seen_ids[official.id]["pushed_channels"] == ["dingtalk"]
    assert not list(restored.pending(["dingtalk"], now=NOW))


def test_same_url_and_title_advance_five_times_across_restarts(run, tmp_path):
    bot = notifier("email")
    stages = list(LEGISLATIVE_STAGES)
    for i, stage in enumerate(stages):
        article = _bill(stage)
        result = run([article], hours=i, notifiers=[bot])
        assert result.hits == [article] and result.attempted == 1
        assert article.is_stage_update is (i > 0)
        assert article.is_china_related and "Macau" in article.china_focus_zh
        archived = FeedBuilder(tmp_path / "feed").load_article(article.id)
        assert archived.to_dict() == article.to_dict()
        index = json.loads((tmp_path / "feed/index.json").read_text("utf-8"))
        row = next(item for item in index["items"] if item["id"] == article.id)
        assert row["is_stage_update"] is (i > 0)
        assert row["legislative_stage_label"] == LEGISLATIVE_STAGES[stage]
        assert StateStore(tmp_path / "data").bill_stages == {"119-hr-42": stages[:i + 1]}

    duplicates = [_bill(stage, "govinfo_bills", day=1, title="Reprinted text") for stage in stages[:-1]]
    duplicates.append(_bill("SIGNED_INTO_LAW", "govinfo_plaw", day=1, bill_id="119-plaw-16",
                            origin_bill_id="119-hr-42"))
    again = run(duplicates, hours=24, notifiers=[bot])
    assert again.duplicates == 5 and again.attempted == 0 and not again.hits
    assert bot.send.call_count == 5


def test_same_run_reverse_order_cross_source_dedup_and_partial_retry(run, tmp_path):
    email = notifier("email")
    chat = notifier("feishu", success=False)
    first = _bill("COMMITTEE_REPORTED", "govinfo_bills", day=-1)
    second = _bill("PASSED_HOUSE")
    rows = [second, _bill("PASSED_HOUSE", "govinfo_bills", title="Reprint"), first]
    preview = run(rows, dry_run=True, notifiers=[email, chat])
    assert preview.hits == [second, first] and preview.duplicates == 1
    assert second.is_stage_update and not first.is_stage_update and not list(tmp_path.iterdir())
    run(rows, notifiers=[email, chat])
    assert StateStore(tmp_path / "data").bill_stages == {"119-hr-42": ["COMMITTEE_REPORTED", "PASSED_HOUSE"]}
    chat.send.return_value = NotificationOutcome("feishu", sent=1)
    retry = run([_bill("PASSED_HOUSE")], hours=1, notifiers=[email, chat])
    assert retry.duplicates == 1 and not retry.hits and retry.attempted == 2
    assert email.send.call_count == 2 and chat.send.call_count == 4
    assert [c.args[0].is_stage_update for c in chat.send.call_args_list] == [True, False, True, False]
    assert not run(rows, hours=2, notifiers=[email, chat]).outcomes


def test_public_law_uses_explicit_api_reference_for_stage_update(run, tmp_path):
    bot = notifier("feishu")
    run([_bill("ENROLLED")], notifiers=[bot])
    plaw = _bill("SIGNED_INTO_LAW", "govinfo_plaw", bill_id="119-plaw-16")
    api = _bill("SIGNED_INTO_LAW", public_law_id="119-plaw-16")
    result = run([plaw, api], hours=2, notifiers=[bot])
    assert result.hits == [plaw] and result.duplicates == 1 and plaw.is_stage_update
    assert bot.send.call_count == 2
    store = StateStore(tmp_path / "data")
    assert store.bill_stages == {
        "119-hr-42": ["ENROLLED", "SIGNED_INTO_LAW"], "119-plaw-16": ["SIGNED_INTO_LAW"],
    }
    assert store.find_id(_bill("SIGNED_INTO_LAW", day=1)) == plaw.id
    assert not run([api], hours=3, notifiers=[bot]).outcomes


def test_v1_congress_retries_skip_introductions_referrals_and_old_congresses(run, tmp_path):
    rows = [
        ("govinfo_bills", 119, {"version": "ih"}),
        ("congress_api", 119, {"latest_action": {"text": "Referred to committee."}}),
        ("govinfo_bills", 118, {"version": "es"}),
        ("govinfo_bills", 119, {"version": "rh"}),
        ("congress_api", 119, {"latest_action": {"text": "Passed House."}}),
    ]
    store = StateStore(tmp_path / "data")
    articles = [
        Article(source, f"Sanctions {i}", f"https://example.gov/old/{i}", NOW,
                source_metadata={"congress": congress, **metadata})
        for i, (source, congress, metadata) in enumerate(rows)
    ]
    FeedBuilder(tmp_path / "feed").publish(articles)
    for article in articles:
        store.record(article, now=NOW)
    store.save(now=NOW)
    bot = notifier("email")
    result = run([], hours=1, notifiers=[bot])
    assert result.attempted == 2 and not result.retry_load_errors
    assert [(c.args[0].id, c.args[0].legislative_stage_label) for c in bot.send.call_args_list] == [
        (articles[3].id, "委员会审议报告"), (articles[4].id, "众议院通过"),
    ]
    assert not run([], hours=2, notifiers=[bot]).outcomes


@pytest.mark.parametrize("action,prior", [
    ("Introduced in House.", []), ("Reported by committee.", ["COMMITTEE_REPORTED"]),
    ("Passed House.", ["PASSED_HOUSE"]),
])
def test_v1_api_url_allows_progress_but_does_not_resend_a_known_stage(run, tmp_path, action, prior):
    old = _bill("", latest_action={"text": action})
    feed = FeedBuilder(tmp_path / "feed")
    feed.publish([old])
    original = (tmp_path / "feed" / old.article_path).read_bytes()
    store = StateStore(tmp_path / "data")
    store.mark_pushed(store.record(old, now=NOW), "email")
    store.save(now=NOW)
    bot = notifier("email")
    result = run([_bill("PASSED_HOUSE")], hours=1, notifiers=[bot])
    if "PASSED_HOUSE" in prior:
        assert not result.hits and result.duplicates == 1
        bot.send.assert_not_called()
    else:
        assert result.hits[0].is_stage_update == bool(prior)
        bot.send.assert_called_once()
    history = StateStore(tmp_path / "data")
    assert history.bill_stages["119-hr-42"] == list(dict.fromkeys([*prior, "PASSED_HOUSE"]))
    assert history.seen_ids[old.id]["pushed_channels"] == ["email"]
    assert (tmp_path / "feed" / old.article_path).read_bytes() == original


def test_screen_deduplicate_archive_and_cap_counts_articles(run, tmp_path):
    email, chat = notifier("email"), notifier("feishu")
    other = entry(3, "School budget", "govinfo_bills")
    old = entry(2)
    new = entry(1)
    disabled = notifier("dingtalk")
    disabled.enabled = False
    result = run([old, other, new, entry(4, title=new.title)], max_notify_per_run=1,
                 notifiers=[email, chat, disabled])
    assert (result.collected, result.duplicates, result.candidates) == (4, 1, 2)
    assert result.hits == [new, old] and result.attempted == result.deferred == 1
    index = json.loads((tmp_path / "feed/index.json").read_text("utf-8"))
    assert [i["id"] for i in index["items"]] == [new.id, old.id]
    assert index["items"][0]["match_tracks"] == [
        "CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL", "GLOBAL_SANCTIONS_GUIDANCE",
    ]
    assert (tmp_path / "feed" / old.web_archive_path).exists()
    store = StateStore(tmp_path / "data")
    assert store.seen_ids[new.id]["pushed_channels"] == ["email", "feishu"]
    assert not store.seen_ids[old.id]["notified"] and not store.is_seen(other)
    for bot in (email, chat):
        bot.send.assert_called_once_with(new)
    disabled.send.assert_not_called()

    # The deferred article can leave RSS before the next run. The cap still applies.
    again = run([new], hours=1, notifiers=[email, chat], max_notify_per_run=1)
    assert again.duplicates == 1 and not again.hits and again.attempted == 1
    assert email.send.call_args.args[0].to_dict() == old.to_dict()
    assert chat.send.call_args.args[0].id == old.id
    assert not run([new, old], hours=2, notifiers=[email, chat]).outcomes


def test_retry_only_failed_channels_even_after_collector_drops_item(run, tmp_path, monkeypatch):
    article = entry()
    email, chat, ding = notifier("email"), notifier("feishu", success=False), notifier("dingtalk")
    ding.send.side_effect = OSError("do not print")
    result = run([article], notifiers=[ding, email, chat])
    assert [o.failed for o in result.outcomes] == [1, 0, 1]
    assert "do not print" not in repr(result.outcomes)
    assert StateStore(tmp_path / "data").seen_ids[article.id]["pushed_channels"] == ["email"]
    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda *a: pytest.fail("repeat review"))
    chat.send.return_value = NotificationOutcome("feishu", sent=1)
    result = run([], hours=1, sources=["dod_rss"], notifiers=[ding, email, chat])
    assert not result.outcomes
    result = run([entry(4, article.title)], hours=2, notifiers=[email, chat, ding])
    assert result.duplicates == 1 and not result.hits and result.attempted == 1
    assert chat.send.call_args.args[0].id == article.id
    email.send.assert_called_once()
    result = run([], hours=48, notifiers=[email, chat, ding])
    assert not result.outcomes and ding.send.call_count == 2
    assert StateStore(tmp_path / "data").seen_ids[article.id]["pushed_channels"] == ["email", "feishu"]


def test_dry_run_no_notify_and_no_configured_channel(run, tmp_path):
    article, bot = entry(), notifier("email")
    result = run([article], dry_run=True, notifiers=[bot])
    assert result.hits == [article] and not result.outcomes and not list(tmp_path.iterdir())
    run([article], no_notify=True, notifiers=[bot])
    bot.send.assert_not_called()
    assert FeedBuilder(tmp_path / "feed").load_article(article.id).id == article.id
    assert not StateStore(tmp_path / "data").seen_ids[article.id]["notified"]
    run([entry(2)])
    assert len(StateStore(tmp_path / "data").seen_ids) == 2
    snapshot = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    run([article], hours=1, max_notify_per_run=0, notifiers=[bot])
    bot.send.assert_not_called()
    assert snapshot == {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_feed_failure_never_advances_state_or_sends(run, tmp_path, monkeypatch):
    bot = notifier("feishu")
    monkeypatch.setattr(FeedBuilder, "publish", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        run([entry()], notifiers=[bot])
    bot.send.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_llm_veto_and_guide_are_applied_before_archive(run, tmp_path, monkeypatch):
    settings = load_config(environ={"LLM_API_BASE": "https://llm.test/v1", "LLM_MODEL": "mock",
                                    "LLM_API_KEY": "stub-review"})
    calls = []

    def respond(request):
        material = json.loads(json.loads(request.content)["messages"][1]["content"])
        calls.append(material["source"])
        if material["source"] == "govinfo_bills":
            decision = {"decision": "drop", "match_tracks": [], "reason_zh": "仅背景提及。"}
        else:
            decision = {
                "decision": "keep", "match_tracks": material["match_tracks"], "title_zh": "涉华制裁指引",
                "summary_zh": "列入清单。", "reason_zh": "明确涉及中国主体。",
                "translation_zh": "第一段。\n\n公告全文。",
            }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(decision)}}]})

    keep, drop = entry(), entry(2, source="govinfo_bills")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client, monkeypatch.context() as patch:
        reviewer = pipeline.LLMReviewer(settings, client=client)
        patch.setattr(pipeline, "LLMReviewer", lambda *a, **kw: reviewer)
        result = run([keep, drop], no_notify=True)
    assert sorted(calls) == ["govinfo_bills", "ofac_recent"]
    assert result.candidates == 2 and result.hits == [keep]
    assert not StateStore(tmp_path / "data").bill_stages
    assert not (tmp_path / "feed" / drop.article_path).exists()
    archived = FeedBuilder(tmp_path / "feed").load_article(keep.id)
    assert archived.ai_summary_zh == "列入清单。" and archived.ai_reason_zh == "明确涉及中国主体。"
    assert archived.ai_title_zh == "涉华制裁指引" and archived.ai_translation_zh == "第一段。\n\n公告全文。"
    item, = json.loads((tmp_path / "feed/index.json").read_text("utf-8"))["items"]
    assert item["ai_title_zh"] == keep.ai_title_zh and "ai_translation_zh" not in item

    # Deferred delivery must use the bilingual archive even after the item leaves the source.
    monkeypatch.setattr(pipeline.LLMReviewer, "review", lambda *a: pytest.fail("repeat review"))
    bots = [notifier(name) for name in ("dingtalk", "feishu", "email")]
    again = run([], hours=1, notifiers=bots)
    assert again.attempted == 1 and not again.hits
    for bot in bots:
        bot.send.assert_called_once()
        assert bot.send.call_args.args[0].to_dict() == keep.to_dict()


def test_cli_offline_rss_to_feed_and_redacted_preview(tmp_path, monkeypatch, capsys):
    token = "stub-" + "x" * 20
    monkeypatch.setenv("CONGRESS_API_KEY", token)
    calls = []

    def offline_collect(settings, **kw):
        assert kw["sources"] == {"dod_rss"} and kw["since_days"] == 0
        kw["now"] = NOW

        def fetch(url):
            calls.append(url)
            if url == settings.rules["sources"]["dod_rss"]["rss_url"]:
                return (f"<rss><channel><item><title>China&amp;nbsp;sanctions {token}</title>"
                        "<pubDate>2026-12-27</pubDate><link>https://www.war.gov/news</link>"
                        "<description>RSS body</description></item></channel></rss>")
            return "<article>Full official text.</article>"

        return collect_all(settings, **kw, fetch=fetch)

    monkeypatch.setattr(pipeline, "collect_all", offline_collect)
    args = ["--config", str(DEFAULT_RULES_PATH), "--sources", "dod_rss", "--since-days", "0",
            "--max-notify-per-run", "1", "--base-web-url", "https://pages.test/watch",
            "--state-dir", str(tmp_path / "data"), "--feed-dir", str(tmp_path / "feed"),
            "--output-preview"]
    assert cli.main(args + ["--dry-run"]) == 0 and not list(tmp_path.iterdir())
    assert cli.main(args + ["--no-notify"]) == 0
    captured = capsys.readouterr()
    assert token not in captured.out + captured.err
    assert "China sanctions ***" in captured.out and "新增命中 1 条" in captured.out
    assert "仅归档" in captured.out and "试运行" in captured.out
    assert len(calls) == 4
    index = json.loads((tmp_path / "feed/index.json").read_text("utf-8"))
    assert index["base_web_url"] == "https://pages.test/watch/"
    assert index["items"][0]["content_excerpt"] == "Full official text."
    assert (tmp_path / "data/state.json").is_file()


def test_cli_test_only_group_expansion_and_failure_redaction(monkeypatch, capsys):
    external = {"wikiran", "ft_rss", "nyt_rss", "nyt_api"}
    assert external <= pipeline.select_sources(None)
    assert pipeline.select_sources(["wikiran", "ft_rss", "nyt_rss"]) == external
    assert pipeline.select_sources(["nyt_api"]) == {"nyt_api"}
    monkeypatch.setenv("NYT_API_KEY", "mock-nyt")
    assert cli._preview("NYT mock-nyt") == "NYT ***"
    assert pipeline.select_sources(["fincen", "congress"]) == {
        "fincen_advisories", "fincen_press", "fincen_enforcement", "govinfo_bills", "govinfo_plaw",
        "congress_api",
    }
    monkeypatch.setattr(cli, "run_pipeline", Mock(side_effect=AssertionError("must not run")))
    assert cli.main(["--test-notify"]) == 0
    ok, error = notifier("email"), notifier("feishu", success=False)
    error.send_test.return_value.errors.append("sensitive-provider-detail")
    monkeypatch.setattr(cli, "build_notifiers", lambda *a, **kw: [ok, error])
    assert cli.main(["--test-notify"]) == 1
    for bot in (ok, error):
        bot.send_test.assert_called_once()
        bot.send.assert_not_called()
    monkeypatch.setattr(cli, "run_pipeline", Mock(side_effect=ValueError("sensitive-configuration")))
    assert cli.main([]) == 1
    out = capsys.readouterr()
    assert "失败 1" in out.out and "sensitive" not in out.out + out.err


@pytest.mark.parametrize("args", [
    ["--sources", "unknown"], ["--sources", "ofac_recent,"], ["--since-days", "-1"],
    ["--max-notify-per-run", "-2"], ["--dry-run", "--test-notify"], ["--no-notify", "--test-notify"],
])
def test_invalid_options_fail_before_io(args):
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


@pytest.fixture
def sync():
    return runpy.run_path(str(ROOT / "scripts/workspace_sync.py"))


def test_source_mirror_exclusions_and_workflow_mapping(tmp_path, sync):
    source, target = tmp_path / "source", tmp_path / "repo"
    kept = ["android/app/src/main/java/app/data/Models.kt", "config/rules.yaml",
            "ci_workflows/monitor.yml", "monitor/src/watch.py",
            "cloudflare_trigger/src/worker.js", "cloudflare_trigger/wrangler.toml"]
    ignored = ["monitor/.venv/test", ".gradle/state", "android/app/build/out.apk",
               "data/state.json", "feed/index.html", "monitor/__pycache__/test.pyc", "monitor/data/state.json",
               "monitor/.pytest_cache/result", "android/local.properties", ".env", ".git/config",
               "cloudflare_trigger/.wrangler/state.json", "cloudflare_trigger/.dev.vars"]
    for rel in kept + ignored:
        path = source / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture", encoding="utf-8")
    (target / "data").mkdir(parents=True)
    state = target / "data/state.json"
    state.write_text("previous", encoding="utf-8")
    assert sync["mirror"](source, target) == len(kept) + 1
    assert sync["mirror"](source, target) == 0
    assert state.read_text("utf-8") == "previous"
    assert {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} == (
        set(kept) | {".github/workflows/monitor.yml", "data/state.json"}
    )
    for invalid in (source, source / "child", source.parent, tmp_path / "非ASCII"):
        with pytest.raises(ValueError):
            sync["mirror"](source, invalid)


def test_static_scan_reports_paths_and_line_numbers_only(sync, tmp_path):
    value = "stub" + "a" * 12
    rows = [
        "SMTP_PASS" + " = " + repr(value),
        "token = " + repr("stub-sk-" + value),
        "url = " + repr("https://open.feishu.cn/" + "open-apis/bot/v2/hook/" + value),
        "url = " + repr("https://oapi.dingtalk.com/" + "robot/send?access_token=" + value),
        "CONGRESS_API_KEY" + ": " + value,
        "FEISHU_WEBHOOK_SECRET" + " = " + repr(value),
        "server.login(user, " + repr(value) + ")",
        "os.getenv('SMTP_PASS', " + repr(value) + ")",
        "token = " + repr("github_pat_" + "a" * 24),
        "GITHUB_TOKEN" + " = " + repr(value),
        "SMTP_PASS: " + "$" + "{{ secrets.SMTP_PASS }}",
        "key = os.getenv('LLM_API_KEY')",
    ]
    (tmp_path / "source.py").write_text("\n".join(rows), encoding="utf-8")
    assert sync["scan_secrets"](tmp_path) == [(Path("source.py"), i) for i in range(1, 11)]


def test_mirror_build_commands_only_run_in_target(sync, tmp_path, monkeypatch):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    monkeypatch.setitem(sync["main"].__globals__, "ROOT", source)
    runner = Mock()
    monkeypatch.setattr("subprocess.run", runner)
    monkeypatch.setattr("shutil.which", lambda _: "gradle")
    args = ["--target", str(target)]
    assert sync["main"](args + ["--mirror-only"]) == 0
    runner.assert_not_called()
    assert sync["main"](args + ["--run-python-tests", "--build-android"]) == 0
    python, android = runner.call_args_list
    assert python.kwargs["cwd"] == target / "monitor"
    assert python.kwargs["env"]["PYTHONDONTWRITEBYTECODE"] == "1"
    assert python.args[0][1:] == ["-B", "-m", "pytest", "-p", "no:cacheprovider"]
    assert android.kwargs["cwd"] == target / "android"
    assert android.args[0][1:] == [":app:testDebugUnitTest", ":app:assembleDebug"]


def test_ci_triggers_notifier_env_and_artifacts():
    folder = ROOT / "ci_workflows"
    workflow = (folder / "monitor.yml").read_text("utf-8")
    assert "weekly" not in workflow.lower() and "0 1 * * 1" not in workflow
    monitor = yaml.safe_load(workflow)
    assert monitor["on"]["schedule"] == [{"cron": "23 */2 * * *"}]
    inputs = monitor["on"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"since_days", "no_notify", "repair_feed", "force_publish", "ops_test", "ops_preview_count"}
    assert inputs["force_publish"]["type"] == "boolean" and inputs["force_publish"]["default"] is False
    assert monitor["concurrency"]["cancel-in-progress"] is False
    jobs = monitor["jobs"]
    assert set(jobs) == {"monitor", "deploy", "notify", "ops_test", "ops_alert_on_failure"}
    assert {"publish", "notify"} <= jobs["monitor"]["outputs"].keys()
    steps = jobs["monitor"]["steps"]
    collect = next(s for s in steps if s.get("id") == "collect")
    assert all(flag in collect["run"] for flag in ("--repair-feed", "--no-notify", "--github-output"))
    for name in ("LLM_API_KEY", "LLM_API_BASE", "LLM_MODEL", "CONGRESS_API_KEY", "NYT_API_KEY"):
        assert collect["env"][name] == "$" + "{{ secrets." + name + " }}"
    commit = next(s for s in steps if s.get("id") == "commit")
    assert "has_pending_notify" in commit["env"]["PENDING"]
    assert "inputs.no_notify" in commit["env"]["ALLOW_SEND"]
    assert "inputs.force_publish" in commit["env"]["FORCE_PUBLISH"]
    assert "$FORCE_PUBLISH" in commit["run"] and "$GITHUB_EVENT_NAME" not in commit["run"]
    assert jobs["deploy"]["needs"] == "monitor"
    assert jobs["deploy"]["if"] == "needs.monitor.outputs.publish == 'true'"
    notify = jobs["notify"]
    assert notify["needs"] == ["monitor", "deploy"]
    for condition in ("always()", "needs.monitor.result == 'success'", "needs.deploy.result == 'success'",
                      "outputs.publish != 'true'", "outputs.notify == 'true'"):
        assert condition in notify["if"]
    delivery = next(s for s in notify["steps"] if "--notify-only" in s.get("run", ""))
    assert delivery["name"] == "Deliver pending notifications"
    assert "--weekly-digest" not in delivery["run"]
    for job in (jobs["monitor"], notify):
        setup = next(step for step in job["steps"] if step.get("uses") == "actions/setup-python@v5")
        assert setup["with"]["cache"] == "pip"
        assert setup["with"]["cache-dependency-path"] == "monitor/pyproject.toml"
    for retry in (commit["run"], notify["steps"][-1]["run"]):
        assert "git pull --rebase -X theirs" not in retry
        assert "health_base.json" in retry
        assert (retry.index("mktemp -d") < retry.index("git fetch origin")
                < retry.index("git reset --hard FETCH_HEAD") < retry.index("--merge-state-from"))
    assert "merge_archives" in commit["run"]
    env = delivery["env"]
    for name in ("SMTP_USER", "SMTP_PASS", "SMTP_HOST", "SMTP_PORT", "SMTP_TO", "FEISHU_WEBHOOK_URL",
                 "FEISHU_WEBHOOK_SECRET", "DINGTALK_WEBHOOK_URL", "DINGTALK_WEBHOOK_SECRET",
                 "DINGTALK_AT_MOBILES", "DINGTALK_AT_ALL"):
        assert env[name] == "$" + "{{ secrets." + name + " }}"
    assert "base_url" in env["FEED_BASE_WEB_URL"]
    actions = {s.get("uses") for job in monitor["jobs"].values() for s in job["steps"]}
    assert {"actions/configure-pages@v5", "actions/upload-pages-artifact@v4", "actions/deploy-pages@v4"} <= actions
    android = yaml.safe_load((folder / "android-build.yml").read_text("utf-8"))
    assert android["on"]["push"]["paths"] == ["android/**"] and "workflow_dispatch" in android["on"]
    steps = android["jobs"]["build"]["steps"]
    assert any(s.get("with", {}).get("java-version") == "17" for s in steps)
    assert any(s.get("with", {}).get("gradle-version") == "8.11.1" for s in steps)
    assert any(":app:testDebugUnitTest :app:assembleDebug" in s.get("run", "") for s in steps)
    assert any(s.get("with", {}).get("path", "").strip().endswith("*.apk") for s in steps)
