"""Offline checks for the independent DingTalk operations channel."""

import base64
import hmac
import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import yaml

from sanctions_watch import cli, pipeline
from sanctions_watch.config import load_config
from sanctions_watch.models import Article
from sanctions_watch.notifiers import DingTalkNotifier, OpsDingTalkNotifier, build_notifiers
from sanctions_watch.notifiers.dingtalk_cards import _LIMIT, _size, build_ops_test_payload
from sanctions_watch.publisher import FeedBuilder, SourceHealthStore, StateStore
from sanctions_watch.publisher.state_store import OpsAlert

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 29, 18, 15, tzinfo=timezone.utc)
BASE = "https://archive.test/"
MAIN = "https://primary.test/send"
OPS = "https://ops.test/send?access_token=demo&timestamp=1&sign=old"
KEY = "dummy-ops"
URL_VAR = "DINGTALK_OPS_WEBHOOK_URL"
KEY_VAR = "DINGTALK_OPS_WEBHOOK_SECRET"
FORMAL = {"DINGTALK_WEBHOOK_URL": MAIN, "DINGTALK_WEBHOOK_SECRET": "dummy-main"}
BOTH = {**FORMAL, URL_VAR: OPS, KEY_VAR: KEY}


def article(i):
    return Article("ofac_recent", f"China sanctions update {i}", f"https://example.gov/item/{i}",
                   NOW - timedelta(minutes=i), "Original", fetched_at=NOW, is_china_related=True,
                   ai_translation_zh="预览译文", match_tracks=["CHINA_SANCTIONS"])


@pytest.fixture
def settings():
    result = load_config(environ={})
    result.rules["dingtalk"].update(min_interval_seconds=0, max_retries=0)
    return result


@pytest.fixture
def requests(monkeypatch):
    sent = []

    def post(url, **kwargs):
        sent.append((url, kwargs["json"]))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"errcode": 0})

    monkeypatch.setattr(httpx, "post", post)
    return sent


def check_signed(url, secret=KEY, host="ops.test"):
    parts = urlsplit(url)
    assert parts.hostname == host
    query = parse_qs(parts.query)
    if host == "ops.test":
        assert query["access_token"] == ["demo"]
    stamp, = query["timestamp"]
    digest = hmac.digest(secret.encode(), f"{stamp}\n{secret}".encode(), "sha256")
    assert query["sign"] == [base64.b64encode(digest).decode()]


def test_independent_alert_and_recovery(settings, requests):
    bot = DingTalkNotifier(environ=BOTH, base_web_url=BASE, dingtalk_config=settings.rules["dingtalk"])
    assert bot.ops_target == (OPS, KEY)
    for kind, title in [("source_down", "系统巡检告警"), ("source_recovered", "系统巡检恢复")]:
        assert bot.send_ops_alerts([OpsAlert(kind, "ofac_recent", 3, "Timeout")]).sent == 1
        url, payload = requests[-1]
        check_signed(url)
        assert title in payload["actionCard"]["title"]
    assert len(requests) == 2
    assert bot._signed_url(OPS) == OPS
    assert bot.send(article(1)).sent == 1
    assert requests[-1][0].startswith(MAIN + "?")
    custom = DingTalkNotifier(environ=BOTH, env_prefix="DINGTALK_OPS_WEBHOOK_")
    assert custom.ops_target == (custom.url, custom.secret) == (OPS, KEY)
    assert pipeline._dingtalk_notifier([Mock(spec=DingTalkNotifier), custom]) is custom


@pytest.mark.parametrize("require", [True, False])
def test_missing_ops_only_allows_explicit_alert_fallback(require, requests):
    bot = DingTalkNotifier(environ=FORMAL, dingtalk_config={"ops_alerts_require_ops_webhook": require})
    assert bot.ops_enabled == (not require)
    assert not bot.send_ops_test().sent and not bot.send_ops_preview([article(0)])
    assert not requests
    result = bot.send_ops_alerts([OpsAlert("source_down", "ofac_recent", 3)])
    if require:
        assert not requests and not result.sent and bot.ops_target == ("", "")
    else:
        assert result.sent and len(requests) == 1 and requests[0][0].startswith(MAIN + "?")
        assert bot.ops_target == (MAIN, "dummy-main")


def test_alerts_without_article_mirror(settings, requests, monkeypatch, tmp_path):
    settings.rules["dingtalk"]["ops_mirror_articles"] = False
    settings.rules["general"]["source_failure_alert_threshold"] = 1
    bot = DingTalkNotifier(environ={URL_VAR: OPS, KEY_VAR: KEY}, dingtalk_config=settings.rules["dingtalk"])
    assert bot.ops_enabled and not bot.enabled
    item = article(0)
    errors = {"federal_register": "Timeout"}

    def collect(*args, errors_out, **kwargs):
        errors_out.update(errors)
        return [item]

    monkeypatch.setattr(pipeline, "collect_all", collect)
    opts = dict(state_dir=tmp_path / "data", feed_dir=tmp_path / "feed", now=NOW,
                sources=["ofac_recent", "federal_register"])
    first = pipeline.run_pipeline(settings, no_notify=True, notifiers=iter([bot]), **opts)
    assert first.hits == [item] and first.pending_notifications and not requests
    sent = pipeline.notify_pending(settings, notifiers=iter([bot]), **opts)
    assert sent.ops_alerts_sent == 1 and sent.attempted == 0 and not sent.pending_notifications
    errors.clear()
    recovered = pipeline.run_pipeline(settings, notifiers=[bot], **opts)
    assert recovered.ops_alerts_sent == 1 and not recovered.attempted
    assert len(requests) == 2 and "恢复" in str(requests[-1][1])
    assert not StateStore(opts["state_dir"]).seen_ids[item.id]["pushed_channels"]
    assert not SourceHealthStore(opts["state_dir"]).failures


def test_mirror_selection(settings):
    def channels(main, ops):
        env = {"DINGTALK_WEBHOOK_URL": main, URL_VAR: ops}
        return [n.channel for n in build_notifiers(settings, environ=env) if n.enabled]

    assert channels(MAIN, MAIN) == ["dingtalk"]
    assert channels(MAIN, "") == ["dingtalk"]
    assert channels("configured", "configured-ops") == ["dingtalk", "dingtalk_ops"]
    assert channels("configured", "configured") == ["dingtalk", "dingtalk_ops"]
    assert channels("", OPS) == ["dingtalk_ops"]
    settings.rules["dingtalk"]["ops_mirror_articles"] = False
    assert channels(MAIN, OPS) == ["dingtalk"]
    assert channels("", OPS) == []


def mirror_run(settings, tmp_path, monkeypatch, articles, env=BOTH, errors=None):
    def collect(*args, errors_out, **kwargs):
        errors_out.update(errors or {})
        return articles

    monkeypatch.setattr(pipeline, "collect_all", collect)
    opts = dict(state_dir=tmp_path / "data", feed_dir=tmp_path / "feed", now=NOW,
                sources=["ofac_recent", "federal_register"], base_web_url=BASE)
    bots = build_notifiers(settings, environ=env, base_web_url=BASE)
    assert isinstance(bots[-1], OpsDingTalkNotifier)
    assert pipeline._dingtalk_notifier(bots) is bots[-2]
    result = pipeline.run_pipeline(settings, **opts, notifiers=bots, no_notify=True)
    assert result.pending_notifications and len(result.hits) == len(articles)
    return dict(**opts, notifiers=build_notifiers(settings, environ=env, base_web_url=BASE))


@pytest.mark.parametrize("env,expected", [(BOTH, ["dingtalk", "dingtalk_ops"]),
                                          ({URL_VAR: OPS, KEY_VAR: KEY}, ["dingtalk_ops"])])
def test_mirror_receipts(settings, requests, monkeypatch, tmp_path, env, expected):
    item = article(0)
    opts = mirror_run(settings, tmp_path, monkeypatch, [item], env)
    assert not requests
    sent = pipeline.notify_pending(settings, **opts)
    assert not sent.pending_notifications and sent.attempted == 1
    assert [o.channel for o in sent.outcomes if o.sent] == expected
    assert len(requests) == len(expected)
    check_signed(requests[-1][0])
    if len(expected) == 2:
        check_signed(requests[0][0], "dummy-main", "primary.test")
        assert requests[0][1] == requests[1][1]
    assert StateStore(opts["state_dir"]).seen_ids[item.id]["pushed_channels"] == expected
    assert not pipeline.notify_pending(settings, **opts).attempted
    assert len(requests) == len(expected)


@pytest.mark.parametrize("failed,success", [("dingtalk_ops", "dingtalk"), ("dingtalk", "dingtalk_ops")])
def test_mirror_independent_retry(settings, requests, monkeypatch, tmp_path, failed, success):
    item = article(0)
    opts = mirror_run(settings, tmp_path, monkeypatch, [item])
    target = next(n for n in opts["notifiers"] if n.channel == failed)
    with monkeypatch.context() as patch:
        patch.setattr(target, "_post_payload", Mock(side_effect=httpx.ReadTimeout("offline")))
        sent = pipeline.notify_pending(settings, **opts)
    assert sent.pending_notifications and [o.channel for o in sent.outcomes if o.failed] == [failed]
    assert StateStore(opts["state_dir"]).seen_ids[item.id]["pushed_channels"] == [success]
    retry = pipeline.notify_pending(settings, **opts)
    assert not retry.pending_notifications and [o.channel for o in retry.outcomes] == [failed]
    assert len(requests) == 2
    assert StateStore(opts["state_dir"]).seen_ids[item.id]["pushed_channels"] == [success, failed]


def test_mirror_burst_and_single_ops_delivery(settings, requests, monkeypatch, tmp_path):
    settings.rules["general"]["source_failure_alert_threshold"] = 1
    items = [Article("ofac_recent", f"Sanctions update {i}", f"https://example.gov/news/{i}",
                     NOW - timedelta(minutes=i), "Original", fetched_at=NOW)
             for i in range(settings.rules["dingtalk"]["burst_digest_threshold"])]
    opts = mirror_run(settings, tmp_path, monkeypatch, items, errors={"federal_register": "Timeout"})
    result = pipeline.notify_pending(settings, **opts)
    assert result.ops_alerts_sent == 1 and len(requests) == 3
    assert requests[0][1] == requests[1][1] and "合集" in requests[1][1]["actionCard"]["title"]
    assert "系统巡检告警" in requests[2][1]["actionCard"]["title"]
    check_signed(requests[0][0], "dummy-main", "primary.test")
    for url, _ in requests[1:]:
        check_signed(url)
    records = StateStore(opts["state_dir"]).seen_ids
    assert all(records[a.id]["pushed_channels"] == ["dingtalk", "dingtalk_ops"] for a in items)
    outcomes = pipeline.run_ops_test(settings, notifiers=opts["notifiers"], state_dir=opts["state_dir"],
                                    feed_dir=opts["feed_dir"], now=NOW)
    assert len(outcomes) == 1 and len(requests) == 4
    check_signed(requests[-1][0])


def test_self_test_budget_and_status():
    healthy = build_ops_test_payload(now=NOW.replace(hour=0, minute=0),
                                     health_failures={"ofac_recent": {"consecutive_failures": 0}})
    assert healthy["msgtype"] == "markdown" and "at" not in healthy
    assert "2026-12-29 08:00" in healthy["markdown"]["text"]
    assert "当前全部启用信源正常" in healthy["markdown"]["text"]
    failures = {"federal_register": {"consecutive_failures": 4, "last_error": "*[error]"}}
    failures.update({f"test{i}": {"consecutive_failures": 6, "last_error": "中*" * 200} for i in range(200)})
    for action in (True, False):
        payload = build_ops_test_payload(BASE, health_failures=failures, archive_count=42,
                                         now=NOW, use_action_card=action)
        text = payload[payload["msgtype"]]["text"]
        assert all(s in text for s in ("2026-12-30 02:15", "42", "美国联邦公报", "连续失败 4 次", r"\*\[error\]"))
        assert _size(payload) <= _LIMIT


def test_cli_read_only_preview(requests, monkeypatch, tmp_path, capsys):
    for name, value in BOTH.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("DINGTALK_AT_MOBILES", "123")
    monkeypatch.setenv("FEED_BASE_WEB_URL", BASE)
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: pytest.fail("unexpected collection"))
    state, feed = tmp_path / "data", tmp_path / "feed"
    args = ["--test-ops", "--state-dir", str(state), "--feed-dir", str(feed), "--ops-preview", "1"]
    assert cli.main(args) == 0 and not state.exists() and not feed.exists()
    assert len(requests) == 1 and "已连通" in requests[0][1]["actionCard"]["title"]
    FeedBuilder(feed, BASE).publish([article(5), article(0)], now=NOW)
    SourceHealthStore(state).update(["ofac_recent"], {"ofac_recent": "Timeout"})

    def snapshot():
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None) for p in tmp_path.rglob("*")}

    before = snapshot()
    assert cli.main(args) == 0 and snapshot() == before
    assert len(requests) == 3
    for url, payload in requests:
        check_signed(url)
        assert "at" not in payload
    status, sample = [p["actionCard"]["text"] for _, p in requests[1:]]
    assert "归档条目数：2" in status and "OFAC" in status and "Timeout" in status
    assert "update 0" in sample and "预览译文" in sample
    assert cli._preview(f"{OPS} {KEY}") == "*** ***"

    def fail(*a, **kw):
        raise RuntimeError(f"{OPS} {KEY}")

    monkeypatch.setattr(httpx, "post", fail)
    assert cli.main(args) == 1
    assert "失败 2" in capsys.readouterr().out
    outcome = DingTalkNotifier(environ=BOTH).send_ops_test()
    assert outcome.errors == ["RuntimeError"]
    monkeypatch.delenv(URL_VAR)
    assert cli.main(args) == 1 and URL_VAR in capsys.readouterr().err
    assert snapshot() == before


@pytest.mark.parametrize("args", [
    ["--ops-preview", "1"], ["--test-ops", "--ops-preview", "-1"],
    ["--test-ops", "--merge-state-from", "."],
    *[["--test-ops", flag] for flag in ("--notify-only", "--weekly-digest", "--test-notify",
                                       "--no-notify", "--dry-run", "--repair-feed")],
])
def test_cli_conflicts(args):
    with pytest.raises(SystemExit) as error:
        cli.main(args)
    assert error.value.code == 2


def test_ops_validation(settings):
    for value in (-1, True, 1.5, "1"):
        with pytest.raises(ValueError, match="preview_count"):
            pipeline.run_ops_test(settings, preview_count=value)
    with pytest.raises(ValueError, match=URL_VAR):
        pipeline.run_ops_test(settings, notifiers=[DingTalkNotifier(environ=FORMAL)])


def test_workflow_and_failure_card(monkeypatch, capsys):
    doc = yaml.safe_load((ROOT / "ci_workflows/monitor.yml").read_text("utf-8"))
    inputs = doc["on"]["workflow_dispatch"]["inputs"]
    assert inputs["ops_test"]["type"] == "boolean" and inputs["ops_test"]["default"] is False
    assert inputs["ops_preview_count"]["type"] == "number" and inputs["ops_preview_count"]["default"] == 0
    jobs = doc["jobs"]
    assert "inputs.ops_test != true" in jobs["monitor"]["if"]
    collect = next(step for step in jobs["monitor"]["steps"] if step.get("id") == "collect")
    assert "configured-ops" in collect["env"][URL_VAR] and KEY_VAR not in collect["env"]
    test = jobs["ops_test"]
    assert "workflow_dispatch" in test["if"] and "inputs.ops_test == true" in test["if"]
    assert set(test["permissions"].values()) == {"read"}
    assert "DINGTALK_WEBHOOK_" not in str(test) and "deploy-pages" not in str(test)
    assert "--test-ops" in test["steps"][-1]["run"] and "--ops-preview" in test["steps"][-1]["run"]
    failure = jobs["ops_alert_on_failure"]
    assert failure["needs"] == ["monitor", "deploy", "notify"]
    assert "always()" in failure["if"] and "!cancelled()" in failure["if"]
    assert all(f"needs.{job}.result == 'failure'" in failure["if"] for job in failure["needs"])
    assert len(failure["steps"]) == 1
    delivery = next(step for step in jobs["notify"]["steps"] if "--notify-only" in step.get("run", ""))
    for step in (test["steps"][-1], delivery, failure["steps"][0]):
        for key in (URL_VAR, KEY_VAR):
            assert step["env"][key] == "$" + "{{ secrets." + key + " }}"

    script = "\n".join(failure["steps"][0]["run"].strip().splitlines()[1:-1])
    opener = Mock()
    monkeypatch.setattr("urllib.request.build_opener", lambda *args: opener)
    monkeypatch.delenv(URL_VAR, raising=False)
    with pytest.raises(SystemExit) as exit_info:
        exec(script, {})
    assert exit_info.value.code == 0 and not opener.open.called
    for key, value in {URL_VAR: OPS, KEY_VAR: KEY, "MONITOR": "success", "DEPLOY": "failure",
                       "NOTIFY": "skipped", "GITHUB_SERVER_URL": "https://github.com",
                       "GITHUB_REPOSITORY": "example/project", "GITHUB_RUN_ID": "123",
                       "GITHUB_EVENT_NAME": "schedule"}.items():
        monkeypatch.setenv(key, value)
    opener.open.return_value = BytesIO(b'{"errcode":0}')
    exec(script, {})
    request = opener.open.call_args.args[0]
    check_signed(request.full_url)
    card = json.loads(request.data)["actionCard"]
    assert "deploy" in card["text"] and "schedule" in card["text"] and "北京时间" in card["text"]
    assert card["singleURL"].endswith("/example/project/actions/runs/123")
    opener.open.side_effect = ValueError(OPS + KEY)
    with pytest.raises(SystemExit) as exit_info:
        exec(script, {})
    assert exit_info.value.code == 1 and capsys.readouterr().out.strip() == "ValueError"


def test_worker_offline(monkeypatch):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for Worker integration tests")
    stamp = 1788888888123
    monkeypatch.setattr("time.time", lambda: stamp / 1000)
    expected = DingTalkNotifier(environ=BOTH)._signed_url(OPS, KEY)
    program = r"""
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const source = readFileSync('cloudflare_trigger/src/worker.js', 'utf8');
const {default: worker, signDingTalkUrl, formatBeijingTime} =
  await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'));
const [url, key, stamp, expected] = JSON.parse(process.argv[2]);
assert.equal(await signDingTalkUrl(url, key, stamp), expected);
assert.equal(await signDingTalkUrl(url, '', stamp), url);
assert.equal(formatBeijingTime(new Date('2026-12-29T18:15:00Z')), '2026-12-30 02:15:00');
const env = {GITHUB_TOKEN: 'dummy-github', TRIGGER_KEY: 'dummy-trigger',
             DINGTALK_OPS_WEBHOOK_URL: url, DINGTALK_OPS_WEBHOOK_SECRET: key};
const calls = [], logs = [];
console.error = (...args) => logs.push(args);
console.log = (...args) => logs.push(args);
Date.now = () => stamp;
globalThis.setTimeout = fn => fn();
let failure = 403, rejectAlert = false, attempts = 0;
globalThis.fetch = async (target, init) => {
  if (target.startsWith('https://api.github.com/')) {
    attempts++;
    return new Response(env.GITHUB_TOKEN, {status: failure});
  }
  assert.equal(target, expected);
  assert.equal(init.headers.Authorization, undefined);
  calls.push(JSON.parse(init.body));
  if (rejectAlert) throw new TypeError(url + key);
  return Response.json({errcode: 0});
};
const cron = {cron: '18,48 * * * *', scheduledTime: stamp};
await assert.rejects(worker.scheduled(cron, env, {}), err => err.status === 403 && !err.message.includes(env.GITHUB_TOKEN));
assert.equal(attempts, 1);
assert.equal(calls.length, 1);
const alert = calls[0].actionCard;
for (const part of ['Cloudflare定时触发失败', '403', 'GITHUB_TOKEN', '权限', '北京时间', cron.cron, 'monitor.yml', '2 小时']) {
  assert.ok(alert.text.includes(part), part);
}
assert.ok(alert.singleURL.endsWith('/actions/workflows/monitor.yml'));
failure = 503;
rejectAlert = true;
await assert.rejects(worker.scheduled(cron, env, {}), /503/);
assert.equal(attempts, 3);
assert.equal(calls.length, 2);
assert.ok(JSON.stringify(logs).includes('TypeError'));
rejectAlert = false;
for (const path of ['/', '/health']) {
  const res = await worker.fetch(new Request('https://worker.test' + path), env);
  const data = await res.json();
  assert.equal(data.opsAlertConfigured, true);
  assert.equal(data.opsAlertSigned, true);
  assert.equal(data.tokenConfigured, true);
  logs.push(data);
}
const test = (token, vars = env) => worker.fetch(new Request('https://worker.test/test-ops', {
  method: 'POST', headers: {Authorization: 'Bearer ' + token},
}), vars);
assert.equal((await test('invalid')).status, 403);
assert.equal((await test(env.TRIGGER_KEY, {})).status, 403);
assert.equal((await test(env.TRIGGER_KEY, {TRIGGER_KEY: env.TRIGGER_KEY})).status, 400);
assert.equal(calls.length, 2);
assert.equal((await test(env.TRIGGER_KEY)).status, 200);
assert.equal(calls.length, 3);
assert.ok(calls[2].actionCard.title.includes('Cloudflare Worker运维告警测试'));
assert.equal(attempts, 3);
for (const value of [env.GITHUB_TOKEN, env.TRIGGER_KEY, 'ops.test', key]) {
  assert.ok(!JSON.stringify([logs, calls]).includes(value));
}
"""
    result = subprocess.run([node, "--input-type=module", "-", json.dumps([OPS, KEY, stamp, expected])],
                            cwd=ROOT, input=program, capture_output=True, encoding="utf-8", timeout=20)
    assert result.returncode == 0, result.stderr[-2000:]
