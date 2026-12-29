"""Offline tests of the maintenance command and GitHub Actions retry merge."""

import json
from copy import deepcopy

import pytest

from sanctions_watch import cli
from sanctions_watch.models import Article
from sanctions_watch.publisher.feed_builder import FeedBuilder
from sanctions_watch.publisher.state_store import SourceHealthStore, StateStore


def _hit(slug):
    return Article("ofac_recent", f"Action {slug}", f"https://example.org/{slug}", "2026-12-25")


def test_merge_state_only_unions_and_is_idempotent(tmp_path, monkeypatch):
    def no_config(*args, **kwargs):
        pytest.fail("State maintenance must not enter the monitoring pipeline")

    monkeypatch.setattr(cli, "load_config", no_config)
    remote, local = tmp_path / "remote", tmp_path / "local"
    common, extra = _hit("both"), _hit("new")
    for folder, channel, day in ((remote, "email", "25"), (local, "dingtalk", "26")):
        state = StateStore(folder)
        state.record(common)
        state.mark_pushed(common.id, channel)
        if folder == local:
            state.record(extra)
        state.save()
        health = {"bis_news": {"consecutive_failures": 3, "last_error": "HTTP 403",
                               "last_alerted_at": f"2026-12-{day}T00:00:00Z"}}
        (folder / "health.json").write_text(json.dumps(health), encoding="utf-8")

    args = ["--state-dir", str(remote), "--merge-state-from", str(local)]
    assert cli.main(args) == 0
    merged = StateStore(remote)
    assert set(merged.seen_ids) == {common.id, extra.id}
    assert sorted(merged.seen_ids[common.id]["pushed_channels"]) == ["dingtalk", "email"]
    assert SourceHealthStore(remote).failures["bis_news"]["last_alerted_at"] == "2026-12-26T00:00:00Z"
    snapshot = {p: p.read_bytes() for p in remote.iterdir()}
    assert cli.main(args) == 0
    assert snapshot == {p: p.read_bytes() for p in remote.iterdir()}


@pytest.mark.parametrize("recovered_locally", [False, True])
def test_retry_does_not_reopen_delivered_recovery(tmp_path, recovered_locally):
    remote, local = tmp_path / "remote", tmp_path / "local"
    remote.mkdir()
    local.mkdir()
    pending = {"bis_news": {"pending_alert": "source_recovered", "consecutive_failures": 0,
                            "last_error": "", "last_alerted_at": "2026-12-25T00:00:00Z"}}
    (local / "health_base.json").write_text(json.dumps(pending), encoding="utf-8")
    for folder, delivered in ((remote, not recovered_locally), (local, recovered_locally)):
        (folder / "health.json").write_text(json.dumps({} if delivered else pending), encoding="utf-8")
    assert cli.main(["--state-dir", str(remote), "--merge-state-from", str(local)]) == 0
    assert not SourceHealthStore(remote).failures
    assert not (remote / "state.json").exists()


@pytest.mark.parametrize("mode", ["--dry-run", "--no-notify", "--repair-feed", "--notify-only",
                                  "--weekly-digest", "--test-notify"])
def test_merge_state_mode_exclusive(tmp_path, mode):
    with pytest.raises(SystemExit) as error:
        cli.main(["--merge-state-from", str(tmp_path), mode])
    assert error.value.code == 2


@pytest.mark.parametrize("local_promotion", [False, True])
def test_retry_keeps_both_additions_retirements_and_inspection_upgrade(tmp_path, local_promotion):
    base, remote, local = [FeedBuilder(tmp_path / name) for name in ("base", "remote", "local")]
    pi = Article("federal_register", "Inspection", "https://example.org/inspection", "2026-12-25",
                 agency_group="OFAC", source_metadata={"public_inspection": True})
    first, second = _hit("retired-remotely"), _hit("retired-locally")
    base.publish([pi, first, second])
    formal, translated = deepcopy(pi), deepcopy(pi)
    formal.title = "Formal action"
    formal.url = "https://example.org/formal"
    formal.source_metadata.update(public_inspection=False, previously_public_inspection=True)
    translated.ai_translation_zh = "新补译"
    a, b = _hit("from-remote"), _hit("from-local")
    remote.publish([translated if local_promotion else formal, second, a])
    first.ai_title_zh = "过期修订"
    local.publish([formal if local_promotion else translated, first, b])

    result = remote.merge_archives(base.feed_dir, local.feed_dir, [pi.id, first.id, b.id])
    assert {row["id"] for row in result["items"]} == {pi.id, a.id, b.id}
    published = remote.load_article(pi.id)
    assert published.url == formal.url and published.ai_translation_zh == translated.ai_translation_zh
    assert remote.load_article(second.id).title == second.title
    for path in ("index.html", "feed.xml"):
        content = (remote.feed_dir / path).read_text("utf-8")
        assert a.title in content and b.title in content and formal.title in content
        assert first.title not in content and second.title not in content


def test_retry_first_feed_uses_local_site_url(tmp_path):
    remote = FeedBuilder(tmp_path / "remote")
    local = FeedBuilder(tmp_path / "local", "https://example.org/site/")
    article = _hit("first")
    local.publish([article])
    result = remote.merge_archives(tmp_path / "empty-base", local.feed_dir, [article.id])
    assert result["base_web_url"] == local.base_web_url
    assert remote.load_article(article.id).title == article.title
