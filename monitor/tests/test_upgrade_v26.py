"""Offline v2.6 collection, classification, delivery and scheduling contracts."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import httpx
import pytest

from sanctions_watch import cli, pipeline
from sanctions_watch.classifier import LLMReviewer, RulesEngine
from sanctions_watch.collectors import (C4ADSCollector, DOJCollector, HouseCCPCollector,
                                         IranWatchCollector, MediaCollector, OCCRPCollector, collect_all)
from sanctions_watch.config import load_config, validate_rules
from sanctions_watch.models import (AGENCY_LABELS, AGENCY_SHORT_LABELS, MEDIA_AGENCIES,
                                    OFFICIAL_AGENCIES, OSINT_AGENCIES, Article, deduplicate, iso_utc)
from sanctions_watch.notifiers import DingTalkNotifier
from sanctions_watch.notifiers.base import article_labels, original_label
from sanctions_watch.notifiers.dingtalk_cards import _FR_BACKED, _SOURCE_NAMES, build_weekly_digest_payload
from sanctions_watch.publisher import FeedBuilder, SourceHealthStore, StateStore

NOW = datetime(2026, 12, 30, 10, tzinfo=timezone.utc)
SITE = "https://example.test"
HOUSE = "house_ccp_rss"
SLOW = {HOUSE, "iranwatch_rss", "c4ads_rss", "occrp_rss", "icij_rss"}
NEW = SLOW | {"theinsider_rss", "doj_api", "bloomberg_rss", "scmp_rss"}


@pytest.fixture
def settings():
    return load_config(environ={})


def rss(*items):
    return ('<rss xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
            + "".join(items) + "</channel></rss>")


def item(path, title="Chinese bank under sanctions", guid="abc", lead="Lead", body=""):
    return (f"<item><link>{SITE}{path}</link><title>{title}</title><guid>{guid}</guid>"
            f"<pubDate>2026-12-30</pubDate><description><![CDATA[{lead}]]></description>"
            f"<content:encoded><![CDATA[{body}]]></content:encoded></item>")


def test_groups_and_defaults(settings):
    groups = list(AGENCY_LABELS)
    assert len(groups) == 25 and groups == list(AGENCY_SHORT_LABELS)
    assert set(groups[:11]) == OFFICIAL_AGENCIES
    assert groups[11:21] == ["WIKIRAN", "KHARON", "IRANWATCH", "C4ADS", "OCCRP", "ICIJ", "THEINSIDER", "TRMLABS", "CHAINALYSIS", "SAYARI"]
    assert groups[21:] == ["FT", "NYT", "BLOOMBERG", "SCMP"]
    assert set(groups[11:21]) == OSINT_AGENCIES and set(groups[21:]) == MEDIA_AGENCIES
    assert NEW <= set(settings.rules["llm_review"]["allow_llm_drop_for_sources"])
    assert NEW <= _SOURCE_NAMES.keys() and not NEW.intersection(_FR_BACKED)
    sources = settings.rules["sources"]
    for name in NEW:
        config = sources[name]
        assert config["enabled"]
        if name in SLOW:
            assert config["poll_interval_hours"] == 6 and config["failure_alert_threshold"] == 3
        else:
            assert "poll_interval_hours" not in config
    sources["doj_api"].pop("page_size")
    sources["doj_api"].pop("max_pages")
    sources[HOUSE]["poll_interval_hours"] = 0.5
    validate_rules(settings.rules)


@pytest.mark.parametrize("value", [True, False, 0, -1, 0.0, "6", None, float("nan"), float("inf")])
def test_bad_poll_interval(settings, value):
    settings.rules["sources"][HOUSE]["poll_interval_hours"] = value
    with pytest.raises(ValueError, match="poll_interval_hours"):
        validate_rules(settings.rules)


@pytest.mark.parametrize("name", sorted(NEW))
def test_invalid_endpoint(settings, name):
    config = settings.rules["sources"][name]
    key = next(k for k in ("api_url", "rss_url", "feed_urls") if k in config)
    for bad in ([[], ["file:///feed"], [None]] if key == "feed_urls" else ["relative", "https://"]):
        config[key] = bad
        with pytest.raises(ValueError, match=key):
            validate_rules(settings.rules)


@pytest.mark.parametrize("key", ["max_pages", "page_size"])
def test_pagination_positive_integers(settings, key):
    for bad in (True, 0, -1, 1.2):
        settings.rules["sources"]["doj_api"][key] = bad
        with pytest.raises(ValueError, match=key):
            validate_rules(settings.rules)


def test_doj_pages_dates_filter_before_cap_and_attachments(settings):
    config = settings.rules["sources"]["doj_api"]
    config.update(max_items_per_run=3, page_size=3)
    stamp = int(NOW.timestamp())
    routine = dict(title="Local fraud", date=stamp, url="/usao-ny/pr/case", attachment="")
    case = dict(routine, title="IEEPA indictment", uuid="123", url="/opa/pr/ieepa",
                created='<time datetime="2026-12-29T10:00:00-05:00">Yesterday</time>',
                body='<p>Full case</p><script>noise</script><a href="/a.pdf">Exhibit</a>',
                component=[{"name": "National Security Division"}], topic=[{"name": "Export Control"}],
                attachment={"url": "/b.pdf", "description": "Charges"})
    other = dict(routine, url="/usao-ca/pr/case?utm_medium=web", teaser="<p>Short</p>",
                 topic=[{"name": "Foreign Affairs"}], attachment=[{"url": "/c.pdf"}])
    old = dict(case, created="", date=stamp - 86400 * 8)
    pages = [[routine] * 3, [case, other, old], [old]]
    calls = []

    def fetch(url, params, headers):
        calls.append((url, params, headers))
        return {"results": pages[params["page"]]}

    errors = {}
    first, second = collect_all(settings, sources=["doj_api"], now=NOW, fetch=fetch, errors_out=errors)
    assert not errors
    assert calls == [(config["api_url"], dict(pagesize=3, sort="date", direction="DESC", page=i),
                      {"Accept": "application/json"})
                     for i in range(3)]
    assert first.published_at == "2026-12-29T15:00:00Z" and second.published_at == iso_utc(NOW)
    assert first.native_id == "doj-api:123" and first.content_text == "Full case\nExhibit"
    assert first.source_metadata == dict(uuid="123", components=["National Security Division"],
                                         topics=["Export Control"], categories=["National Security Division",
                                                                               "Export Control"])
    assert first.raw_category == "National Security Division · Export Control"
    assert {a["url"] for a in first.attachments} == {"https://www.justice.gov/a.pdf",
                                                    "https://www.justice.gov/b.pdf"}
    assert second.content_text == "Short" and second.native_id == second.url
    assert second.attachments[0]["url"].endswith("/c.pdf")
    assert pipeline._refetch(settings, first, None) == (first.content_text, first.attachments)
    news = Article("doj_news", first.title, SITE + "/usao-ca/pr/one", first.published_at)
    assert deduplicate([news, first]) == [first]


def test_doj_page_limit_and_duplicate_releases(settings):
    config = settings.rules["sources"]["doj_api"]
    config["max_pages"] = 2
    calls = []

    def fetch(url, params):
        calls.append(url)
        prefix = ("opa", "usao-ny")[params["page"]]
        return {"results": [dict(title="Case", date=str(int(NOW.timestamp())), attachment="",
                                 url=f"/{prefix}/pr/case", uuid=prefix,
                                 component=[{"name": "Counterintelligence"}])]}

    row, = DOJCollector(settings, fetch=fetch, now=NOW).collect(sources={"doj_api"})
    assert row.native_id == "doj-api:opa" and calls == [config["api_url"]] * 2


def test_doj_api_skips_domestic_seizure_and_rules_require_economic_sanctions_context(settings):
    stamp = int(NOW.timestamp())
    domestic_rows = [
        dict(title="Inmate Sentenced for Meth Behind Bars", date=stamp, url="/usao-ednc/pr/meth",
             body="<p>Agents seized his phone and prison imposed disciplinary sanctions.</p>",
             component=[{"name": "USAO - North Carolina, Eastern"}], topic=[{"name": "Drug Trafficking"}]),
        dict(title="Settlement in Sexual Harassment Lawsuit", date=stamp, url="/opa/pr/harass",
             body="<p>The landlord sanctioned abusive conduct in violation of the Fair Housing Act.</p>",
             component=[{"name": "Civil Rights Division"}], topic=[{"name": "Civil Rights"}]),
        dict(title="Defendant Charged with Evading U.S. Sanctions on Iran", date=stamp,
             url="/usao-sdny/pr/iran-sanctions",
             body="<p>Defendant conspired to evade U.S. sanctions on Iran via shell firms.</p>",
             component=[{"name": "USAO - New York, Southern"}], topic=[{"name": "Financial Fraud"}]),
    ]

    def fetch(url, params):
        return {"results": domestic_rows if params["page"] == 0 else []}

    kept = DOJCollector(settings, fetch=fetch, now=NOW).collect(sources={"doj_api"})
    assert [a.url for a in kept] == ["https://www.justice.gov/usao-sdny/pr/iran-sanctions"]

    engine = RulesEngine(settings)
    prison = Article("doj_api", "Meth Behind Bars", SITE + "/meth", NOW,
                     content_text="Prison officials imposed disciplinary sanctions on the inmate.")
    harass = Article("doj_api", "Sexual Harassment Lawsuit", SITE + "/harass", NOW,
                     content_text="The landlord sanctioned harassment against tenants.")
    iran = kept[0]
    assert not engine.classify(prison).matched
    assert not engine.classify(harass).matched
    assert engine.classify(iran).match_tracks == ["GLOBAL_SANCTIONS_CONTROL"]


def silent_card(settings, row):
    payloads = []
    bot = DingTalkNotifier(environ={"DINGTALK_WEBHOOK_URL": SITE + "/hook"},
                           dingtalk_config=dict(settings.rules["dingtalk"], quiet_hours_bj="",
                                                 mention_policy="all", at_all_on_mention=True, min_interval_seconds=0))
    bot._post_payload = lambda payload, **kwargs: payloads.append(payload)
    assert not bot.should_mention(row) and bot.send(row).sent
    assert payloads[0]["msgtype"] == "actionCard" and "at" not in payloads[0]
    return payloads[0]["actionCard"]


@pytest.mark.parametrize("failed", [True, False])
def test_house_full_text_fallback_and_silent_delivery(settings, failed, tmp_path, monkeypatch):
    lead = "China sanctions. " * 75

    def fetch(url):
        if url.endswith(".xml"):
            return rss(item("/letter", lead=lead, body="Ignore this"))
        if failed:
            raise httpx.ReadTimeout("offline")
        return '<main><div class="evo-body"><p>China Entity List</p><a href="/case.pdf">Letter</a></div></main>'

    row, = HouseCCPCollector(settings, fetch=fetch, now=NOW).collect()
    assert row.source_metadata["congress_investigation"] is True
    assert not row.bill_ids and not row.legislative_stage
    if failed:
        assert row.content_text == lead.strip()
    else:
        assert row.content_text == "China Entity List\nLetter"
        assert row.attachments == [{"url": SITE + "/case.pdf", "label": "Letter"}]
    result = RulesEngine(settings).classify(row)
    assert result.match_tracks == ["CHINA_SANCTIONS", "GLOBAL_SANCTIONS_CONTROL"]
    assert result.high_confidence and not result.gray_zone
    assert "【国会调查函】" in article_labels(row.to_index_item()).prefix
    assert "【国会调查函】" in silent_card(settings, row)["title"]
    row.source_metadata["congress"] = 1
    monkeypatch.setattr(pipeline, "collect_all", lambda *a, **kw: [row])
    opts = dict(state_dir=tmp_path, feed_dir=tmp_path / "feed", now=NOW)
    bot = Mock(channel="email", enabled=True)
    assert pipeline.run_pipeline(settings, **opts, notifiers=[bot], no_notify=True).pending_notifications
    assert pipeline.repair_feed(settings, **opts).removed == 0
    assert pipeline.notify_pending(settings, **opts, notifiers=[bot]).attempted == 1
    assert bot.send.call_args.args[0].id == row.id


@pytest.mark.parametrize("title,matched", [
    ("China and domestic manufacturing", False), ("US diplomacy with Beijing", False),
    ("Chinese pharmaceutical companies and healthcare", False), ("UFLPA letter", True),
    ("Section 311 action", True), ("CAATSA investigation", True), ("SDNs in Hong Kong", True),
])
def test_investigation_signal_gate(settings, title, matched):
    engine = RulesEngine(settings)
    assert engine.classify(Article(HOUSE, title, SITE, NOW)).matched is matched
    assert not engine.classify(Article("govinfo_bills", title, SITE, NOW)).matched


def test_iranwatch_full_text_podcast_filter_and_short_detail(settings):
    url = settings.rules["sources"]["iranwatch_rss"]["rss_url"]
    calls = []
    full = "China sanctions. " * 900

    def fetch(link):
        calls.append(link)
        if link == url:
            return rss(item("/interviews-podcasts/talk", guid="skip"),
                       item("/suppliers/supplier", guid="123", lead=f"<p>{full}</p>"),
                       item("/policy-briefs/1", "Brief", "456", full),
                       item("/policy-briefs/2", "Short", "789"))
        return "<article>More detailed story</article>"

    supplier, brief, short = IranWatchCollector(settings, fetch=fetch, now=NOW).collect()
    assert calls == [url, SITE + "/policy-briefs/2"]
    assert supplier.content_text == brief.content_text == full.strip()
    assert short.content_text == "More detailed story" and supplier.native_id == "iranwatch:123"
    assert original_label(supplier) == "打开 Iran Watch 调查原文（example.test）"


@pytest.mark.parametrize("collector", [C4ADSCollector, OCCRPCollector])
def test_investigation_channels(settings, collector, tmp_path):
    source, = collector.sources
    feeds = settings.rules["sources"][source]["feed_urls"]
    full = "Chinese bank sanctions. " * 20
    calls = []

    def fetch(url):
        calls.append(url)
        if url == feeds[0]:
            return rss(item("/report?utm_source=first", body=f'<p>{full}</p><a href="/r.pdf">PDF</a>'))
        same_guid = collector is C4ADSCollector
        return rss(item("/alias" if same_guid else "/report?utm_medium=second",
                        "Another title", "abc" if same_guid else "def", full),
                   item("/second", "Second", "unique", full))

    first, second = collector(settings, fetch=fetch, now=NOW).collect()
    assert calls == feeds and first.url == SITE + "/report" and second.content_text == full.strip()
    assert first.content_text.endswith("PDF") and first.attachments[0]["url"] == SITE + "/r.pdf"
    assert first.native_id == ("c4ads:abc" if collector is C4ADSCollector else "occrp:" + first.url)
    assert RulesEngine(settings).classify(first).gray_zone
    FeedBuilder(tmp_path, SITE).publish([first], now=NOW)
    assert f"{first.agency_group} 调查原文" in original_label(first)
    assert f"{first.agency_group} 调查原文" in (tmp_path / first.web_archive_path).read_text("utf-8")


@pytest.mark.parametrize("source", ["occrp_rss", "c4ads_rss", "bloomberg_rss", "scmp_rss"])
@pytest.mark.parametrize("all_failed", [True, False])
def test_channel_failure_isolation(settings, source, all_failed, caplog):
    feeds = settings.rules["sources"][source]["feed_urls"]

    def fetch(url):
        if all_failed or url != feeds[-1]:
            raise httpx.ReadTimeout("private")
        return rss(item("/survives", lead="China sanctions. " * 20))

    errors = {}
    rows = collect_all(settings, sources=[source], fetch=fetch, now=NOW, errors_out=errors)
    assert len(rows) == (0 if all_failed else 1)
    assert errors == ({source: "ReadTimeout"} if all_failed else {})
    assert source in caplog.text and "private" not in caplog.text


@pytest.mark.parametrize("source,count,key,expected", [
    ("bloomberg_rss", 5, "guid", "bloomberg:bb"),
    ("scmp_rss", 6, "article_id", "scmp:98765"),
])
def test_media_channel_key_fail_closed_and_silent(settings, source, count, key, expected, monkeypatch):
    feeds = settings.rules["sources"][source]["feed_urls"]
    calls = []

    def fetch(url):
        calls.append(url)
        i = feeds.index(url)
        path = f"/{i}/article/98765/story-{i}" if source == "scmp_rss" else f"/markets/{i}"
        return rss(item(path, f"Chinese bank faces sanctions {i}", "bb" if key == "guid" else str(i)),
                   item("/fallback", "Other", guid=""))

    first, fallback = MediaCollector(settings, fetch=fetch, now=NOW).collect(sources=[source])
    assert len(calls) == count and calls == feeds
    assert first.native_id == expected and fallback.native_id == fallback.url
    assert first.source_metadata == {key: expected.split(":")[1], "paywalled": True,
                                     "content_scope": "rss_summary"}
    another_day = Article(source, "Different", SITE + "/alias", NOW - timedelta(days=1),
                          source_metadata=first.source_metadata)
    assert deduplicate([first, another_day]) == [first]
    rule = RulesEngine(settings).classify(first)
    assert rule.matched and rule.gray_zone and not rule.high_confidence
    assert "【外媒·涉华】" in silent_card(settings, first)["title"]
    with LLMReviewer(settings) as reviewer:
        assert reviewer.review(first, rule)["decision"] == "drop"
        assert not reviewer.llm_vetoed_ids
    configured = load_config(environ={"LLM_API_KEY": "fixture", "LLM_MODEL": "fixture", "LLM_API_BASE": SITE})
    configured.rules["llm_review"]["max_retries"] = 0
    monkeypatch.setattr(httpx.Client, "post", Mock(side_effect=httpx.ReadTimeout("offline")))
    with LLMReviewer(configured) as reviewer:
        assert reviewer.review(first, rule)["decision"] == "drop"
        assert reviewer.failed_calls == 1 and not reviewer.llm_vetoed_ids


@pytest.mark.parametrize("source", sorted(SLOW | {"doj_api", "theinsider_rss"}))
def test_repair_fetches_missing_detail(settings, source):
    row = Article(source, "China sanctions", SITE + "/report", NOW)

    def respond(request):
        assert str(request.url) == row.url
        return httpx.Response(200, text='<article>Details <a href="/letter.pdf">PDF</a></article>')

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        text, links = pipeline._refetch(settings, row, client)
        assert text == "Details PDF" and links[0]["url"] == SITE + "/letter.pdf"


def test_investigation_cannot_inherit_mentions_from_burst(settings):
    letter = Article(HOUSE, "Section 311 inquiry", SITE + "/letter", NOW)
    regular = [Article("ofac_recent", f"Global sanctions {i}", f"{SITE}/{i}", NOW) for i in range(4)]
    rows = regular + [letter]
    engine = RulesEngine(settings)
    for row in rows:
        engine.classify(row)
    payloads = []
    bot = DingTalkNotifier(environ={"DINGTALK_WEBHOOK_URL": SITE + "/hook"},
                           dingtalk_config=dict(settings.rules["dingtalk"], quiet_hours_bj="",
                                                 mention_policy="all", at_all_on_mention=True, min_interval_seconds=0))
    bot._post_payload = lambda payload, **kwargs: payloads.append(payload)
    bot.send_batch(rows)
    assert len(payloads) == 2 and "at" not in payloads[0]
    assert "【国会调查函】" in payloads[0]["actionCard"]["title"]
    assert payloads[1]["at"]["isAtAll"]
    weekly = build_weekly_digest_payload([letter], start_dt=NOW - timedelta(days=7), end_dt=NOW,
                                         base_web_url=SITE, health_failures={}, heartbeat_when_empty=True)
    text = weekly["actionCard"]["text"]
    assert "国会立法 0 条" in text and "【国会调查函】" in text
    regular[0].source_metadata["congress_investigation"] = True
    assert not bot.should_mention(regular[0])
    assert "【国会调查函】" in article_labels(regular[0]).prefix


def test_poll_cadence_health_and_bypass(settings, tmp_path, monkeypatch):
    calls = []

    def collect(*args, sources, errors_out, **kwargs):
        calls.append(sources)
        if HOUSE in sources:
            errors_out[HOUSE] = "ReadTimeout"
        return []

    monkeypatch.setattr(pipeline, "collect_all", collect)

    def run(minutes, **options):
        pipeline.run_pipeline(settings, state_dir=tmp_path, feed_dir=tmp_path / "feed",
                              now=NOW + timedelta(minutes=minutes), notifiers=[], **options)
        return calls[-1]

    assert SLOW <= run(0)
    stamps = {key: iso_utc(NOW) for key in SLOW | {
        "occ_rss", "fed_enforcement_rss", "bis_news", "uscc_research",
        "trmlabs_rss", "chainalysis_rss", "sayari_rss",
    }}
    assert StateStore(tmp_path).source_polled_at == stamps
    baseline = (tmp_path / "state.json").read_bytes()
    for step in range(1, 12):
        selected = run(30 * step)
        assert selected.isdisjoint(SLOW) and NEW - SLOW <= selected
        assert SourceHealthStore(tmp_path).failures[HOUSE]["consecutive_failures"] == 1
        assert (tmp_path / "state.json").read_bytes() == baseline
    assert SLOW <= run(360)
    assert SourceHealthStore(tmp_path).failures[HOUSE]["consecutive_failures"] == 2
    assert StateStore(tmp_path).source_polled_at[HOUSE] == iso_utc(NOW + timedelta(hours=6))
    current = (tmp_path / "state.json").read_bytes()
    assert current != baseline
    assert SLOW <= run(361, dry_run=True)
    assert run(362, sources=[HOUSE]) == {HOUSE}
    assert SLOW <= run(363, force_poll=True)
    assert (tmp_path / "state.json").read_bytes() == current
    assert SLOW.isdisjoint(run(364))


def test_cli_force_poll(monkeypatch):
    run = Mock(return_value=pipeline.RunResult())
    monkeypatch.setattr(cli, "run_pipeline", run)
    assert cli.main(["--force-poll", "--no-notify"]) == 0
    assert run.call_args.kwargs["force_poll"] is True


def test_old_state_and_merge_poll_timestamps(tmp_path):
    left = StateStore(tmp_path)
    left.save(now=NOW)
    data = json.loads(left.path.read_text("utf-8"))
    assert data["schema_version"] == 1 and "source_polled_at" not in data
    left = StateStore(tmp_path)
    assert left.is_poll_due(HOUSE, 6, NOW) and left.source_polled_at == {}
    later = NOW + timedelta(hours=1)
    left.mark_polled(HOUSE, later)
    left.mark_polled("c4ads_rss", NOW)
    right = StateStore(tmp_path / "other")
    right.mark_polled(HOUSE, NOW)
    right.mark_polled("c4ads_rss", later)
    right.mark_polled("occrp_rss", NOW)
    right.save(now=later)
    assert left.merge_from(right.path.parent)
    assert not left.merge_from(right.path.parent)
    left.save(now=later)
    merged = StateStore(tmp_path)
    assert merged.source_polled_at == {HOUSE: iso_utc(later), "c4ads_rss": iso_utc(later),
                                       "occrp_rss": iso_utc(NOW)}
    assert not merged.is_poll_due(HOUSE, 0.5, later + timedelta(minutes=29))
    assert merged.is_poll_due(HOUSE, 0.5, later + timedelta(minutes=30))


@pytest.mark.parametrize("bad", [None, [], {HOUSE: True}, {HOUSE: "nonsense"}, {HOUSE: 1790000000}])
def test_invalid_poll_history(tmp_path, bad):
    path = tmp_path / "state.json"
    path.write_text(json.dumps(dict(schema_version=1, updated_at=iso_utc(NOW), seen_ids={}, seen_urls={},
                                    source_polled_at=bad)), encoding="utf-8")
    with pytest.raises(ValueError, match="source_polled_at"):
        StateStore(tmp_path)
