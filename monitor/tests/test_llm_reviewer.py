import json

import httpx
import pytest

from sanctions_watch.classifier import LLMReviewer, RulesEngine
from sanctions_watch.config import load_config
from sanctions_watch.models import Article

A = "CHINA_SANCTIONS"
B = "GLOBAL_SANCTIONS_GUIDANCE"
KEEP = {"decision": "keep", "match_tracks": [A], "reason_zh": "涉华出口管制。", "summary_zh": "新增限制。"}
DROP = {"decision": "drop", "match_tracks": [], "reason_zh": "仅背景提及。", "summary_zh": ""}


@pytest.fixture
def config():
    return load_config(environ={
        "LLM_API_BASE": "https://llm.test/v1/", "LLM_API_KEY": "stub-review", "LLM_MODEL": "mock",
    })


def article(source="treasury_press", title="PRC export controls"):
    return Article(source, title, "https://example.gov/release", "2026-12-26")


def response(decision):
    content = decision if isinstance(decision, str) else json.dumps(decision, ensure_ascii=False)
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_review_success_headers_body_cap_and_article_fields(config):
    entry = article(title="PRC export controls advisory")
    entry.content_text = "0123456789" * 900
    calls = []

    def handle(request):
        calls.append(request)
        return response(KEEP)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        rules = RulesEngine(config).classify(entry)
        assert rules.match_tracks == [A, B]
        decision = LLMReviewer(config, client=client).review(entry, rules)
        assert not client.is_closed
    request, = calls
    assert request.method == "POST" and str(request.url) == "https://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer stub-review"
    assert request.extensions["timeout"]["read"] == 25
    body = json.loads(request.content)
    assert body["model"] == "mock"
    assert body["response_format"] == {"type": "json_object"}
    material = json.loads(body["messages"][1]["content"])
    assert material["content"] == entry.content_text[:8000]
    assert material["match_tracks"] == [A, B] and material["matched_rules"] == rules.matched_rules
    assert decision == KEEP and entry.match_tracks == [A]
    assert entry.ai_summary_zh == KEEP["summary_zh"] and entry.ai_reason_zh == KEEP["reason_zh"]
    assert entry.matched_rules == rules.matched_rules
    assert "stub-review" not in request.content.decode()


@pytest.mark.parametrize("source", ["treasury_press", "govinfo_bills", "congress_api", "dod_rss", "federal_register"])
def test_authorized_drop_even_if_strong(config, source):
    entry = Article(source, "PRC export controls", "https://example.gov/1", "2026-12-26",
                    agency_group="COMMERCE" if source == "federal_register" else None)
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(DROP))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision == DROP and entry.match_tracks == []
    assert "china:PRC" in entry.matched_rules


@pytest.mark.parametrize("source", ["ofac_recent", "bis_news", "fincen_advisories"])
def test_high_confidence_protected_from_veto(config, source):
    entry = article(source)
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(DROP))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision["decision"] == "keep" and A in decision["match_tracks"]
    assert decision["match_tracks"] == entry.match_tracks


@pytest.mark.parametrize("failure", [
    "timeout", "http", "transport", "invalid-json", "missing-content", "bad-envelope",
    "not-object", "missing-field", "unknown-field", "unknown-track", "wrong-type",
    "unknown-decision", "contradiction", "extra-track", "duplicate-key", "markdown",
])
def test_provider_failure_cannot_drop_high_confidence(config, failure):
    def handle(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout")
        if failure == "transport":
            raise httpx.ConnectError("connection")
        if failure == "http":
            return httpx.Response(429)
        if failure == "missing-content":
            return httpx.Response(200, json={"choices": []})
        if failure == "bad-envelope":
            return httpx.Response(200, text="not json")
        return response({
            "invalid-json": "{", "not-object": "[]",
            "missing-field": {"decision": "drop", "match_tracks": []},
            "unknown-field": dict(DROP, extra=1),
            "unknown-track": dict(KEEP, match_tracks=["OTHER"]),
            "wrong-type": dict(DROP, reason_zh=True),
            "unknown-decision": dict(DROP, decision="skip"),
            "contradiction": dict(DROP, match_tracks=[A]),
            "extra-track": dict(KEEP, match_tracks=[B]),
            "duplicate-key": '{"decision":"keep",' + json.dumps(DROP)[1:],
            "markdown": "~~~json\n" + json.dumps(DROP) + "\n~~~",
        }[failure])

    entry = article()
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert set(decision) == set(KEEP)
    assert decision["decision"] == "keep" and decision["match_tracks"] == [A]
    assert entry.match_tracks == [A] and not entry.ai_summary_zh
    assert "stub-review" not in entry.ai_reason_zh


@pytest.mark.parametrize("missing", ["llm_api_key", "llm_api_base", "llm_model", "disabled"])
def test_no_credentials_or_disabled_and_non_candidates_skip_request(config, missing):
    if missing == "disabled":
        config.rules["llm_review"]["enabled_when_api_key_present"] = False
    else:
        setattr(config, missing, "")
    reviewer = LLMReviewer(config)
    assert reviewer.review(article())["decision"] == "keep"
    assert reviewer.review(article("dod_rss", "China NDAA"))["decision"] == "drop"
    assert reviewer.review(article(title="Local budget"))["decision"] == "drop"


@pytest.mark.parametrize("provider_decision", [DROP, KEEP])
def test_gray_zone_may_be_reviewed_on_protected_source(config, provider_decision):
    entry = article("bis_news", "China semiconductor market")
    assert RulesEngine(config).classify(entry).gray_zone
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(provider_decision))) as client:
        assert LLMReviewer(config, client=client).review(entry) == provider_decision


def test_bill_review_does_not_extend_scan(config):
    config.rules["sources"]["congress"]["bill_scan_chars"] = 8
    entry = article("govinfo_bills")
    entry.content_text = "12345678Excluded"
    seen = []

    def handle(request):
        seen.append(json.loads(json.loads(request.content)["messages"][1]["content"]))
        return response(KEEP)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        reviewer = LLMReviewer(config, client=client)
        reviewer.review(entry)
        reviewer.review(article(title="Local budget"))
    assert len(seen) == 1 and seen[0]["content"] == "12345678"
