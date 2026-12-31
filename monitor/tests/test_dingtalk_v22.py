"""Offline v2.2 regression tests. No credentials, network or real sleeps."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from sanctions_watch import cli, pipeline
from sanctions_watch.classifier import LLMReviewer
from sanctions_watch.classifier.rules_engine import extract_china_excerpts
from sanctions_watch.config import DINGTALK_DEFAULTS, load_config, validate_rules
from sanctions_watch.models import Article
from sanctions_watch.notifiers import DingTalkNotifier, build_notifiers
from sanctions_watch.notifiers.dingtalk_cards import (
    article_action_links, build_article_payload, build_burst_digest_payload, build_ops_alert_payload,
    build_weekly_digest_payload, format_beijing_time, safe_structured_markdown,
)
from sanctions_watch.publisher import FeedBuilder, SourceHealthStore, StateStore
from sanctions_watch.publisher.state_store import OpsAlert

NOW = datetime(2026, 12, 28, 1, tzinfo=timezone.utc)
BASE = "https://pages.test/watch/"
HOOK = "https://robot.test/send"
ENV = {"DINGTALK" + "_WEBHOOK_URL": HOOK}


@pytest.fixture
def settings():
    return load_config(environ={})


def article(i=0, *, china=False, stage="", fetched=NOW, **kw):
    return Article(
        "govinfo_bills" if stage else "ofac_recent",
        ("China " if china else "") + f"Sanctions update {i} [official]",
        f"https://example.gov/update/{i}", NOW - timedelta(minutes=i), "Original [text] <body>.",
        fetched_at=fetched, is_china_related=china, legislative_stage=stage, native_id=f"entry-{i}",
        match_tracks=["CHINA_SANCTIONS" if china else "GLOBAL_SANCTIONS_CONTROL"], **kw)


def bot(requests, replies=(), *, env=None, clock=lambda: 0, sleep=lambda _: None, **config):
    responses = iter(replies)

    def handler(request):
        requests.append(json.loads(request.content))
        response = next(responses, {"errcode": 0})
        if isinstance(response, Exception):
            raise response
        if isinstance(response, int):
            return httpx.Response(response, text="private details")
        return httpx.Response(200, json=response)

    return DingTalkNotifier(environ={**ENV, **(env or {})}, base_web_url=BASE,
                            dingtalk_config={"min_interval_seconds": 0, **config},
                            client=httpx.Client(transport=httpx.MockTransport(handler)),
                            clock=clock, sleep=sleep)


def size(payload):
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def body(payload):
    return payload[payload["msgtype"]]["text"]


def test_config_defaults_and_required_keys(settings):
    doc = settings.rules
    assert DINGTALK_DEFAULTS["weekly_heartbeat_when_empty"] is False
    assert DINGTALK_DEFAULTS["ops_alerts_enabled"] is True
    assert DINGTALK_DEFAULTS["ops_alerts_require_ops_webhook"] is False
    assert DINGTALK_DEFAULTS["ops_mirror_articles"] is False
    assert doc["dingtalk"]["ops_alerts_enabled"] is True
    assert doc["dingtalk"]["ops_alerts_require_ops_webhook"] is True
    assert doc["dingtalk"]["quiet_hours_bj"] == "23:00-08:00"
    assert doc["dingtalk"]["ops_mirror_articles"] is True
    assert {**doc.pop("dingtalk"), "quiet_hours_bj": "", "ops_alerts_require_ops_webhook": False,
            "ops_mirror_articles": False} == DINGTALK_DEFAULTS
    validate_rules(doc)
    assert doc["dingtalk"] == DINGTALK_DEFAULTS and doc["dingtalk"] is not DINGTALK_DEFAULTS
    for field in DINGTALK_DEFAULTS:
        doc["dingtalk"] = DINGTALK_DEFAULTS.copy()
        del doc["dingtalk"][field]
        with pytest.raises(ValueError, match=f"dingtalk.{field}"):
            validate_rules(doc)
    for invalid in ([], False, None):
        doc["dingtalk"] = invalid
        with pytest.raises(ValueError, match="dingtalk"):
            validate_rules(doc)


@pytest.mark.parametrize("key,value", [
    ("card_mode", "short"), ("message_type", "actionCard"), ("mention_policy", "some"),
    ("at_all_on_mention", 1), ("ops_alerts_enabled", "yes"), ("weekly_heartbeat_when_empty", 0),
    ("ops_alerts_require_ops_webhook", 1),
    ("ops_mirror_articles", "true"),
    ("burst_digest_threshold", False), ("burst_digest_threshold", -1), ("max_retries", 2.0),
    ("ops_alert_cooldown_hours", 0), ("weekly_digest_days", True), ("weekly_digest_days", 0),
    ("min_interval_seconds", -0.1), ("min_interval_seconds", True), ("min_interval_seconds", float("inf")),
    ("retry_backoff_seconds", float("nan")), ("retry_backoff_seconds", "0"),
])
def test_strict_config(settings, key, value):
    settings.rules["dingtalk"][key] = value
    with pytest.raises(ValueError, match=f"dingtalk.{key}"):
        validate_rules(settings.rules)


@pytest.mark.parametrize("heading", [
    "CHINA, PEOPLE’S REPUBLIC OF", "People's Republic of China", "HONG KONG", "MACAU", "MACAO",
    "Under China, People S Republic of", "under the destinations of Brazil, France and China",
])
def test_forward_window_and_exact_budget(settings, heading):
    item = article()
    item.content_text = ("fine china. " * 600 + "\n" + heading + "\nA Limited\n\n* * *\n\nB Limited\n"
                         + "Other entities. " * 400 + "Hong Kong, China. " * 400)
    for limit in (1, 10, 180, 3600):
        settings.rules["llm_review"]["max_china_excerpt_chars"] = limit
        text = extract_china_excerpts(item, settings)
        assert len(text) <= limit
        if limit >= 180:
            assert "A Limited\n\n* * *\n\nB Limited" in text


def test_formatting_and_links():
    assert format_beijing_time("2026-12-28T00:00:00Z") == "2026-12-28"
    assert format_beijing_time("2026-12-28T18:23:00Z") == "2026-12-29 02:23 (北京时间)"
    text = safe_structured_markdown("- 甲\n• 乙\n1. 丙\n\n# Title\n<tag>[link]~" + chr(96))
    assert text.startswith("- 甲\n• 乙\n1. 丙\n\n\\# Title\n")
    assert all("\\" + c in text for c in "<>[]~" + chr(96))
    item = article(attachments=[{"label": "skip", "url": "javascript:bad()"}] + [
        {"label": "X" * 200, "url": f"https://example.gov/file({i}).pdf"} for i in range(3)])
    links = article_action_links(item, BASE)
    assert [u for _, u in links] == [BASE + item.web_archive_path, item.url,
                                     "https://example.gov/file(0).pdf", "https://example.gov/file(1).pdf"]
    assert len(links[-1][0]) < 60
    assert article_action_links(item, "https://user@page.test/") == links[1:]


def test_card_modes_fallback_and_escaping():
    item = article(china=True, stage="ENROLLED", ai_title_zh="标题", china_focus_zh="- 甲\n- 乙",
                   ai_summary_zh="导读内容", ai_translation_zh="译文内容")
    card = build_article_payload(item, BASE)
    assert card["actionCard"]["btnOrientation"] == "0" and "at" not in card
    assert all(s in body(card) for s in ("🔴【涉华】", "原标题", r"\[official\]", "呈送总统", "涉华专项标注",
                                         "- 甲\n- 乙", "导读内容", "北京时间"))
    assert "译文内容" not in body(card) and "Original" not in body(card)
    assert "译文内容" in body(build_article_payload(item, BASE, card_mode="full"))
    item.ai_translation_zh = ""
    assert r"Original \[text\]" in body(build_article_payload(item, BASE, card_mode="full"))
    item.ai_summary_zh = ""
    md = build_article_payload(item, BASE, use_action_card=False, at_mobiles=["123", "456"], at_all=True)
    assert "英文原文摘录" in body(md) and body(md).endswith("@123 @456")
    assert md["at"] == {"atMobiles": ["123", "456"], "isAtAll": False}
    assert body(md).index(BASE) < body(md).index(item.url)


@pytest.mark.parametrize("action", [True, False])
def test_json_envelope_exact_limit_and_oversize(action):
    item = article(china=True, ai_summary_zh="x")
    def render():
        return build_article_payload(item, BASE, card_mode="full", use_action_card=action, at_all=True)
    item.ai_summary_zh += "x" * (16000 - size(render()))
    assert size(render()) == 16000
    item.ai_summary_zh += "a"
    assert size(render()) <= 16000
    item.title = item.ai_title_zh = item.china_focus_zh = item.ai_translation_zh = '中🔴"\\[x]\n' * 7000
    card = render()
    assert size(card) <= 16000 and "涉华专项标注" in body(card)
    assert item.url in json.dumps(card) and item.web_archive_path in json.dumps(card)


@pytest.mark.parametrize("policy,expected", [
    ("china_and_major_law", [False, True, False, True, True]),
    ("china_only", [False, True, False, False, False]), ("all", [True] * 5), ("none", [False] * 5),
])
def test_mention_policy(settings, policy, expected):
    settings.rules["dingtalk"]["quiet_hours_bj"] = ""
    settings.rules["dingtalk"]["mention_policy"] = policy
    settings.rules["dingtalk"]["at_all_on_mention"] = True
    channel = build_notifiers(settings, environ=ENV)[-1]
    rows = [article(), article(china=True), article(stage="PASSED_HOUSE"), article(stage="ENROLLED"),
            article(stage="SIGNED_INTO_LAW")]
    assert [channel.should_mention(a) for a in rows] == expected
    assert not DingTalkNotifier(environ=ENV).should_mention(rows[1])


@pytest.mark.parametrize("flag", ["false", "0", "NO", "true", "1", "Yes"])
def test_smart_mention_override_and_mobiles(flag):
    sent = []
    enabled = flag.lower() in {"true", "1", "yes"}
    channel = bot(sent, env={"DINGTALK_AT_ALL": flag}, at_all_on_mention=not enabled, mention_policy="china_only")
    assert channel.send(article(china=True)).sent
    assert sent[0]["msgtype"] == ("markdown" if enabled else "actionCard")
    assert sent[0].get("at") == ({"isAtAll": True} if enabled else None)
    channel = bot(sent, env={"DINGTALK_AT_MOBILES": " 123, ,456,123,invalid", "DINGTALK_AT_ALL": flag},
                  mention_policy="china_only")
    channel.send(article(china=True))
    assert sent[-1]["at"] == {"atMobiles": ["123", "456"], "isAtAll": False}
    bot(sent, message_type="markdown").send(article())
    assert sent[-1]["msgtype"] == "markdown" and "at" not in sent[-1]


@pytest.mark.parametrize("transient", [
    429, 500, 502, 503, 504, httpx.ReadTimeout("hidden"), httpx.ConnectError("hidden"),
    *[{"errcode": code} for code in (130101, "300001", 410100, 88)],
    *[{"errcode": -1, "errmsg": word} for word in ("限流", "TOO FAST", "frequency")],
])
def test_throttle_and_backoff(transient):
    elapsed, sent = [], []
    channel = bot(sent, [transient, transient], min_interval_seconds=3.1, clock=lambda: sum(elapsed),
                  sleep=elapsed.append, retry_backoff_seconds=4)
    assert channel.send(article()).sent == 1
    assert channel.send(article(1)).sent == 1
    assert elapsed == pytest.approx([4, 8, 3.1]) and len(sent) == 4


def test_failure_redaction_and_retry_cap():
    sent = []
    channel = bot(sent, [500, 500, 500, 401, {"errcode": 2, "errmsg": "private details"}])
    for count in (3, 4, 5):
        outcome = channel.send(article())
        assert outcome.failed and "private" not in repr(outcome) and len(sent) == count


def test_burst_pagination_and_receipt_mapping():
    regular = [article(i, ai_title_zh=f"唯一标题{i:03d}", ai_summary_zh="中" * 200) for i in range(80)]
    cards = build_burst_digest_payload(regular, BASE)
    assert len(cards) > 1 and all(size(p) <= 16000 for p in cards)
    text = "".join(map(body, cards))
    assert all(text.count(a.ai_title_zh) == 1 for a in regular)
    sent = []
    special = [article(81, china=True), article(82, stage="PASSED_HOUSE")]
    outcomes = bot(sent, [{"errcode": 0}, {"errcode": 0}, 400]).send_batch(regular + special)
    assert [ids for ids, _ in outcomes[:2]] == [[a.id] for a in special]
    assert [key for ids, _ in outcomes[2:] for key in ids] == [a.id for a in regular]
    assert outcomes[2][1].failed and all(o.sent for _, o in outcomes[3:])
    assert sent[2:] == cards
    for ids, payload in zip((ids for ids, _ in outcomes[2:]), cards):
        assert ids == [a.id for a in regular if a.ai_title_zh in body(payload)]
    assert len(bot([], burst_digest_threshold=0).send_batch(regular[:4])) == 4
    assert len(bot([]).send_batch(regular[:3])) == 3
    assert len(bot([]).send_batch(regular[:4])) == 1


def test_weekly_health_heartbeat_and_ops_cards():
    options = dict(start_dt=NOW - timedelta(days=7), end_dt=NOW, base_web_url=BASE,
                   health_failures={"ofac_recent": {"consecutive_failures": 1}}, heartbeat_when_empty=True)
    assert "每周巡检存活心跳" in body(build_weekly_digest_payload([], **options))
    assert build_weekly_digest_payload([], **{**options, "heartbeat_when_empty": False}) is None
    rows = [article(china=True), article(1, stage="PASSED_SENATE"), article(2)]
    payload = build_weekly_digest_payload(rows, **options)
    for text in ("12.21 - 12.28", "本周概览", "共 3 条", "涉华 1 条", "国会立法 1 条", "信源健康状态",
                 "异常", "本周官方涉华重点动态", "开源调查与外媒涉华报道", "国会实质立法推进",
                 "全球其他管制与提示", "参议院通过"):
        assert text in body(payload)
    large = build_weekly_digest_payload(rows * 100, **options)
    assert size(large) <= 16000 and "云端归档首页" in body(large)
    assert "系统巡检恢复" in body(build_ops_alert_payload([OpsAlert("llm_recovered", "_llm_review")], BASE))
    assert "系统巡检告警" in body(build_ops_alert_payload([OpsAlert("source_down", "bis_news", 6)], BASE))


def paths(tmp_path):
    return dict(state_dir=tmp_path / "data", feed_dir=tmp_path / "feed", now=NOW)


def test_weekly_active_index_and_inclusive_boundaries(tmp_path, settings):
    opts = paths(tmp_path)
    feed = FeedBuilder(opts["feed_dir"], BASE)
    records = [article(i, fetched=NOW + timedelta(days=d)) for i, d in enumerate((0, -7, -8, 1, 0, 0))]
    feed.publish(records)
    feed.publish(records[:-1], replace_index=True)
    for filename in ("index.json", records[4].article_path):
        path = opts["feed_dir"] / filename
        data = json.loads(path.read_text("utf-8"))
        (data["items"][-1] if filename == "index.json" else data).pop("fetched_at")
        path.write_text(json.dumps(data), encoding="utf-8")
    requests = []
    opts["notifiers"] = [bot(requests)]
    assert not pipeline.run_weekly_digest(settings, dry_run=True, **opts).sent and not requests
    assert pipeline.run_weekly_digest(settings, **opts).sent
    text = body(requests[-1])
    assert [r.url in text for r in records] == [True, True, False, False, True, False]
    opts["now"] += timedelta(days=30)
    assert not pipeline.run_weekly_digest(settings, days=1, **opts).sent
    settings.rules["dingtalk"]["weekly_heartbeat_when_empty"] = True
    assert pipeline.run_weekly_digest(settings, days=1, **opts).sent
    assert "心跳" in body(requests[-1])
    settings.rules["dingtalk"]["weekly_heartbeat_when_empty"] = False
    assert not pipeline.run_weekly_digest(settings, **opts).sent and len(requests) == 2


@pytest.mark.parametrize("code", [401, 402, 403, 500])
def test_review_diagnostics_are_per_candidate_and_thread_safe(settings, code):
    settings.llm_api_key, settings.llm_api_base, settings.llm_model = "private", "https://private.test", "demo"
    def respond(request):
        if "update 0 " in request.content.decode():
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
                {"decision": "keep", "match_tracks": ["GLOBAL_SANCTIONS_CONTROL"], "reason_zh": "成功"}
            )}}]})
        return httpx.Response(code, text="private")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        reviewer = LLMReviewer(settings, client=client, sleep=lambda _: None)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(reviewer.review, [article(i) for i in range(20)]))
    assert (reviewer.total_calls, reviewer.failed_calls, reviewer.succeeded_calls) == (20, 19, 1)
    assert reviewer.hard_auth_or_quota_error == (code != 500)
    assert reviewer.last_error == f"HTTP {code}"


def test_noop_and_two_phase_outage_retry_cooldown_recovery(settings, monkeypatch, tmp_path):
    settings.rules["general"]["source_failure_alert_threshold"] = 2
    settings.rules["sources"]["bis_news"].pop("poll_interval_hours")
    settings.rules["sources"]["bis_news"].pop("failure_alert_threshold")
    settings.rules["dingtalk"]["ops_alerts_enabled"] = True
    errors, sent = {}, []
    def collect(*args, errors_out, **kwargs):
        errors_out.update(errors)
        return []
    monkeypatch.setattr(pipeline, "collect_all", collect)
    # Keep this no-write check on the unthrottled source under test. Scheduled
    # sources persist their first attempt even when there are no new articles.
    opts = dict(**paths(tmp_path), sources=["bis_news"],
                notifiers=[bot(sent, [400, {"errcode": 0}, {"errcode": 0}, 400])])
    def poll():
        return pipeline.run_pipeline(settings, no_notify=True, **opts).pending_notifications
    def dispatch():
        return pipeline.notify_pending(settings, **opts)
    def health():
        return SourceHealthStore(opts["state_dir"]).failures
    assert not poll() and not dispatch().pending_notifications and not list(tmp_path.iterdir())
    errors["bis_news"] = "ReadTimeout"
    assert not poll() and poll() and not sent
    assert health()["bis_news"]["pending_alert"] == "source_down"
    assert dispatch().pending_notifications and "last_alerted_at" not in health()["bis_news"]
    assert dispatch().ops_alerts_sent == 1 and health()["bis_news"]["last_alerted_at"]
    opts["now"] += timedelta(hours=23)
    assert not poll() and not dispatch().ops_alerts_sent
    opts["now"] += timedelta(hours=1)
    assert not dispatch().ops_alerts_sent
    assert poll() and dispatch().ops_alerts_sent == 1
    errors.clear()
    assert poll() and health()["bis_news"]["pending_alert"] == "source_recovered"
    assert dispatch().pending_notifications and dispatch().ops_alerts_sent == 1
    assert not health() and "恢复" in body(sent[-1])
    snapshot = {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    assert not poll() and not dispatch().pending_notifications
    assert snapshot == {p: p.stat().st_mtime_ns for p in tmp_path.rglob("*")}
    settings.rules["dingtalk"]["ops_alerts_enabled"] = False
    opts["notifiers"][0].config["ops_alerts_enabled"] = False
    errors["bis_news"] = "ReadTimeout"
    assert not poll() and not poll() and not dispatch().ops_alerts_sent


@pytest.mark.parametrize("hard", [False, True])
def test_llm_health_across_jobs_and_no_candidate_run(settings, monkeypatch, tmp_path, hard):
    settings.llm_api_key, settings.llm_api_base, settings.llm_model = "private", "https://private.test", "demo"
    settings.rules["llm_review"]["max_retries"] = 0
    settings.rules["dingtalk"]["ops_alerts_enabled"] = True
    rows, sent = [], []
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: rows)
    def request(self, client, a, result):
        if a.title.startswith("Sanctions update 3"):
            return self._rules_only(result, True, "成功")
        if hard:
            httpx.Response(402, request=httpx.Request("POST", settings.llm_api_base)).raise_for_status()
        raise httpx.ReadTimeout("private")
    monkeypatch.setattr(LLMReviewer, "_request", request)
    monkeypatch.setattr(LLMReviewer, "_client", lambda self: None)
    opts = dict(**paths(tmp_path), notifiers=[bot(sent)])
    def run():
        pipeline.run_pipeline(settings, no_notify=True, **opts)
        return pipeline.notify_pending(settings, **opts).ops_alerts_sent
    rows.append(article(1))
    assert run() == int(hard)
    rows.clear()
    assert not run() and "_llm_review" in SourceHealthStore(opts["state_dir"]).failures
    rows.append(article(2))
    assert run() == int(not hard)
    rows[:] = [article(3)]
    assert run() == 1 and "恢复" in body(sent[-1])
    assert "_llm_review" not in SourceHealthStore(opts["state_dir"]).failures
    assert "private" not in repr(sent)


def test_notification_only_batch_partial_receipts_and_no_network_review(settings, monkeypatch, tmp_path):
    rows = [article(i, ai_summary_zh="摘要" * 100) for i in range(60)]
    sent = []
    opts = dict(**paths(tmp_path), notifiers=[bot(sent, [400])], max_notify_per_run=60)
    store = StateStore(opts["state_dir"])
    for row in rows:
        store.record(row, now=NOW)
    store.save(now=NOW)
    FeedBuilder(opts["feed_dir"], BASE).publish(rows)
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: pytest.fail("collection"))
    monkeypatch.setattr(pipeline, "LLMReviewer", lambda *a, **kw: pytest.fail("review"))
    result = pipeline.notify_pending(settings, **opts)
    assert result.pending_notifications and len(sent) > 1
    failed = [a.id for a in rows if a.url in body(sent[0])]
    assert list(dict(StateStore(opts["state_dir"]).pending(["dingtalk"], now=NOW))) == failed
    again = pipeline.notify_pending(settings, **opts)
    assert again.attempted == len(failed) and not again.pending_notifications
    assert not pipeline.notify_pending(settings, **opts).attempted


def test_cli_github_output_redaction_and_modes(settings, tmp_path, monkeypatch):
    sent, output = [], tmp_path / "github-output"
    monkeypatch.setattr(pipeline, "build_notifiers", lambda *a, **kw: [bot(sent)])
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [article()])
    monkeypatch.setenv("DINGTALK_AT_MOBILES", "123, 456")
    assert cli._preview("Hello 123 and 456") == "Hello *** and ***"
    args = ["--state-dir", str(tmp_path / "data"), "--feed-dir", str(tmp_path / "feed")]
    flags = ["--github-output", str(output)]
    assert cli.main(args + flags + ["--no-notify"]) == 0 and not sent
    assert cli.main(args + flags + ["--notify-only"]) == 0 and len(sent) == 1
    assert output.read_text("utf-8").splitlines() == ["has_pending_notify=true", "has_pending_notify=false"]
    assert cli.main(args + ["--weekly-digest", "--digest-days", "2", "--dry-run"]) == 0
    assert len(sent) == 1


def test_cli_conflicts_and_invalid_days():
    for mode in ("--weekly-digest", "--notify-only"):
        for invalid in ("--test-notify", "--no-notify", "--repair-feed"):
            with pytest.raises(SystemExit):
                cli.main([mode, invalid])
    for args in (["--notify-only", "--dry-run"], ["--notify-only", "--weekly-digest"],
                 ["--digest-days", "0"], ["--digest-days", "-1"]):
        with pytest.raises(SystemExit):
            cli.main(args)


def test_focus_repair_without_missing_translation(tmp_path, settings, monkeypatch):
    settings.llm_api_key = "private"
    rows = [article(i, china=True, ai_translation_zh="原译文", china_focus_zh=focus)
            for i, focus in enumerate(("", "规则检测到涉华线索，核对。", "未载明具体中国大陆或香港实体的完整名称。",
                                       "完整实体"))]
    feed = FeedBuilder(tmp_path / "feed", BASE)
    feed.publish(rows)
    def review(self, item, result):
        item.china_focus_zh = "已补全"
        return {"decision": "keep"}
    monkeypatch.setattr(LLMReviewer, "review", review)
    assert pipeline.repair_feed(settings, **paths(tmp_path)).translated == 3
    assert [feed.load_article(a.id).china_focus_zh for a in rows] == ["已补全"] * 3 + ["完整实体"]
