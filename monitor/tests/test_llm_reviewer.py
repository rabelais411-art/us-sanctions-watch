import json

import httpx
import pytest

from sanctions_watch.classifier import LLMReviewer, RulesEngine
from sanctions_watch.config import load_config
from sanctions_watch.models import Article

A = "CHINA_SANCTIONS"
B = "GLOBAL_SANCTIONS_GUIDANCE"
C = "GLOBAL_SANCTIONS_CONTROL"
KEEP = {
    "decision": "keep", "match_tracks": [A], "title_zh": "对华出口管制指引",
    "reason_zh": "涉华出口管制。", "summary_zh": "新增限制。",
    "is_china_related": True, "china_focus_zh": "第3条限制向上海示例公司（Shanghai Sample Co.）出口。",
    "translation_zh": "第一条　出口管制措施。\n\n本规定自2026年12月26日起施行。",
}
DROP = {
    "decision": "drop", "match_tracks": [], "title_zh": "", "reason_zh": "仅背景提及。",
    "summary_zh": "", "translation_zh": "",
    "is_china_related": False, "china_focus_zh": "",
}


@pytest.fixture
def config():
    return load_config(environ={
        "LLM_API_BASE": "https://llm.test/v1/", "LLM_API_KEY": "stub-review", "LLM_MODEL": "mock",
    })


def article(source="treasury_press", title="PRC export controls"):
    return Article(source, title, "https://example.gov/release", "2026-12-26",
                   legislative_stage="PASSED_HOUSE" if source == "govinfo_bills" else "")


def response(decision):
    content = decision if isinstance(decision, str) else json.dumps(decision, ensure_ascii=False)
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


def test_review_success_headers_body_cap_and_article_fields(config):
    config.rules["llm_review"]["append_excerpt_note"] = False
    entry = article(title="PRC export controls advisory")
    entry.content_text = "0123456789" * 900 + "\nSec. 3. Restrict exports to Shanghai Sample Co."
    calls = []

    def handle(request):
        calls.append(request)
        return response(KEEP)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        rules = RulesEngine(config).classify(entry)
        assert rules.match_tracks == [A, C, B]
        decision = LLMReviewer(config, client=client).review(entry, rules)
        assert not client.is_closed
    request, = calls
    assert request.method == "POST" and str(request.url) == "https://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer stub-review"
    assert request.extensions["timeout"]["read"] == config.rules["llm_review"]["timeout_seconds"] == 90
    body = json.loads(request.content)
    assert body["model"] == "mock" and body["max_tokens"] == 8192
    assert body["response_format"] == {"type": "json_object"}
    assert all(key in body["messages"][0]["content"] for key in KEEP)
    material = json.loads(body["messages"][1]["content"])
    assert material["content"] == entry.content_text[:4500]
    assert "Shanghai Sample Co." in material["china_evidence_excerpts"]
    assert len(material["china_evidence_excerpts"]) <= 1500
    assert "legislative_stage_label" not in material
    assert material["match_tracks"] == [A, C, B] and material["matched_rules"] == rules.matched_rules
    assert decision == KEEP and entry.match_tracks == [A]
    assert entry.ai_title_zh == KEEP["title_zh"] and entry.ai_translation_zh == KEEP["translation_zh"]
    assert entry.ai_summary_zh == KEEP["summary_zh"] and entry.ai_reason_zh == KEEP["reason_zh"]
    assert entry.is_china_related and entry.china_focus_zh == KEEP["china_focus_zh"]
    assert entry.matched_rules == rules.matched_rules
    assert "stub-review" not in request.content.decode()


@pytest.mark.parametrize("fence,language", [("```", "json"), ("```", ""), ("~~~", "JSON")])
def test_complete_markdown_fence_preserves_translation(config, fence, language):
    entry = article()
    content = f"  {fence}{language}\r\n{json.dumps(KEEP)}\r\n{fence}\n"
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(content))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision == KEEP
    assert entry.ai_translation_zh == KEEP["translation_zh"]


@pytest.mark.parametrize("summary", ["新增限制。", None])
def test_legacy_response_optional_fields(config, summary):
    entry = article()
    legacy = {"decision": "keep", "match_tracks": [A], "reason_zh": KEEP["reason_zh"]}
    if summary is not None:
        legacy["summary_zh"] = summary
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(legacy))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision == dict(KEEP, title_zh="", summary_zh=summary or "", translation_zh="",
                            china_focus_zh="规则检测到涉华线索：PRC，请核对官方原文。")
    assert entry.ai_title_zh == entry.ai_translation_zh == ""
    assert entry.ai_summary_zh == (summary or "")


@pytest.mark.parametrize("source", [
    "treasury_press", "govinfo_bills", "govinfo_plaw", "congress_api", "dod_rss", "federal_register",
])
def test_authorized_drop_even_if_strong(config, source):
    stage = {"govinfo_bills": "PASSED_SENATE", "govinfo_plaw": "SIGNED_INTO_LAW",
             "congress_api": "ENROLLED"}.get(source, "")
    entry = Article(source, "PRC export controls", "https://example.gov/1", "2026-12-26",
                    legislative_stage=stage,
                    agency_group="COMMERCE" if source == "federal_register" else None)
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(DROP))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision == DROP and entry.match_tracks == []
    assert not entry.is_china_related and not entry.china_focus_zh
    assert "china:PRC" in entry.matched_rules


@pytest.mark.parametrize("source", ["ofac_recent", "bis_news", "fincen_advisories"])
def test_high_confidence_protected_from_veto(config, source):
    config.rules["sources"]["bis_news"]["enabled"] = True
    entry = article(source)
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(DROP))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision["decision"] == "keep" and A in decision["match_tracks"]
    assert decision["match_tracks"] == entry.match_tracks


@pytest.mark.parametrize("failure", [
    "timeout", "http", "transport", "invalid-json", "missing-content", "null-content", "bad-envelope",
    "not-object", "missing-field", "unknown-field", "unknown-track", "wrong-type",
    "unknown-decision", "contradiction", "extra-track", "duplicate-key", "broken-fence",
    "commentary", "empty-reason", "invalid-title", "invalid-summary", "invalid-translation", "surrogate",
    "invalid-flag", "invalid-focus", "empty-focus", "inconsistent-flag", "incomplete-new-fields",
])
def test_provider_failure_cannot_drop_high_confidence(config, failure):
    config.rules["llm_review"]["retry_backoff_seconds"] = 0
    def handle(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("timeout")
        if failure == "transport":
            raise httpx.ConnectError("connection")
        if failure == "http":
            return httpx.Response(429)
        if failure == "missing-content":
            return httpx.Response(200, json={"choices": []})
        if failure == "null-content":
            return httpx.Response(200, json={"choices": [{"message": {"content": None}}]})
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
            "broken-fence": "~~~json\n" + json.dumps(DROP) + "\n```",
            "commentary": "说明\n```json\n" + json.dumps(DROP) + "\n```",
            "empty-reason": dict(KEEP, reason_zh=" \t\n"),
            "invalid-title": dict(DROP, title_zh=None),
            "invalid-summary": dict(DROP, summary_zh=42),
            "invalid-translation": dict(DROP, translation_zh=["错误类型"]),
            "invalid-flag": dict(KEEP, is_china_related=1),
            "invalid-focus": dict(KEEP, china_focus_zh=42),
            "empty-focus": dict(KEEP, china_focus_zh=" "),
            "inconsistent-flag": dict(KEEP, is_china_related=False),
            "incomplete-new-fields": {k: v for k, v in KEEP.items() if k != "china_focus_zh"},
            "surrogate": json.dumps(dict(DROP, translation_zh="\ud800")),
        }[failure])

    entry = article()
    entry.ai_title_zh, entry.ai_translation_zh = "旧标题", "旧译文"
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert set(decision) == set(KEEP)
    assert decision["decision"] == "keep" and decision["match_tracks"] == [A, C]
    assert entry.match_tracks == [A, C] and not entry.ai_summary_zh
    assert decision["is_china_related"] is entry.is_china_related is True
    assert decision["china_focus_zh"] == entry.china_focus_zh == "规则检测到涉华线索：PRC，请核对官方原文。"
    assert entry.ai_title_zh == entry.ai_translation_zh == ""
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
    entry = article("dod_rss", "China and the NDAA")
    config.rules["llm_review"]["allow_llm_drop_for_sources"].remove("dod_rss")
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
    assert seen[0]["legislative_stage_label"] == "众议院通过"
    assert "china_evidence_excerpts" not in seen[0]


def test_global_keep_clears_stale_china_focus_and_respects_custom_timeout(config):
    config.rules["llm_review"]["timeout_seconds"] = 37
    entry = article("ofac_recent", "Syria sanctions")
    entry.is_china_related = True
    entry.china_focus_zh = "上次标注"

    def handle(request):
        assert request.extensions["timeout"]["read"] == 37
        return response(dict(KEEP, match_tracks=[C], is_china_related=False, china_focus_zh="不应保留",
                             title_zh="叙利亚制裁", reason_zh="全球制裁。"))

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision["decision"] == "keep" and entry.ai_title_zh == "叙利亚制裁"
    assert decision["is_china_related"] is entry.is_china_related is False
    assert decision["china_focus_zh"] == entry.china_focus_zh == ""


def test_timeout_preserves_tail_evidence_but_not_negative_phrases(config):
    config.rules["llm_review"]["retry_backoff_seconds"] = 0
    entry = article("govinfo_bills", "Export controls on fine china")
    entry.content_text = "Section 1.\n" + "0" * 20000 + "\nSHANGHAI Sample Co., China"

    def timeout(request):
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        assert len(data["content"]) == 4500 and "SHANGHAI" not in data["content"]
        assert "SHANGHAI Sample Co., China" in data["china_evidence_excerpts"]
        raise httpx.ReadTimeout("mock")

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert decision["decision"] == "keep" and entry.is_china_related
    assert entry.china_focus_zh == "规则检测到涉华线索：China、SHANGHAI，请核对官方原文。"


def test_six_field_legacy_response_keeps_translation_and_china_evidence(config):
    entry = article()
    legacy = {k: v for k, v in KEEP.items() if k not in {"is_china_related", "china_focus_zh"}}
    with httpx.Client(transport=httpx.MockTransport(lambda r: response(legacy))) as client:
        decision = LLMReviewer(config, client=client).review(entry)
    assert len(decision) == 8 and decision["translation_zh"] == entry.ai_translation_zh == KEEP["translation_zh"]
    assert entry.is_china_related and "PRC" in entry.china_focus_zh


def test_system_prompt_requires_drop_for_routine_ita_trade_remedies(config):
    calls = []

    def handle(request):
        calls.append(json.loads(request.content)["messages"][0])
        return response(DROP)

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        LLMReviewer(config, client=client).review(article())

    system, = calls
    assert system["role"] == "system"
    policy = next(sentence for sentence in system["content"].split("。") if "ITA" in sentence)
    for term in (
        "反倾销", "Antidumping", "反补贴", "Countervailing Duty", "行政复审", "日落复审",
        "范围裁定", "普通贸易救济", "若不涉及", "经济制裁", "出口管制", "实体清单",
        "OFAC/SDN", "ICTS", "国家安全禁令", "必须判为 drop",
    ):
        assert term in policy


@pytest.mark.parametrize("failure", [429, 500, 502, 503, 504, "length", "json", "timeout", "network", "protocol"])
def test_retry_backoff_max_tokens_and_excerpt(config, failure):
    attempts, waits = [], []
    config.rules["llm_review"].update(max_tokens=1234, retry_backoff_seconds=0.25, max_input_chars=4)

    def handle(request):
        attempts.append(json.loads(request.content))
        if len(attempts) == 3:
            return response(KEEP)
        if isinstance(failure, int):
            return httpx.Response(failure)
        if failure == "length":
            return httpx.Response(200, json={"choices": [{"finish_reason": "length"}]})
        if failure == "json":
            return response('{"decision":"ke')
        raise {"timeout": httpx.ReadTimeout, "network": httpx.ConnectError,
               "protocol": httpx.RemoteProtocolError}[failure]("private")

    entry = article()
    entry.content_text = "Export controls."
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with LLMReviewer(config, client=client, sleep=waits.append) as reviewer:
            decision = reviewer.review(entry)
        assert not client.is_closed
    assert [r["max_tokens"] for r in attempts] == [1234] * 3 and waits == [0.25, 0.5]
    assert decision["translation_zh"].startswith(KEEP["translation_zh"])
    assert "节译" in entry.ai_translation_zh and "4 个字符" in entry.ai_translation_zh


@pytest.mark.parametrize("status,count", [(401, 1), (400, 1), (503, 3)])
def test_retries_exhausted_or_permanent_logs_only_status(config, caplog, status, count):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, text="secret-provider-body")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = LLMReviewer(config, client=client, sleep=lambda _: None).review(article())
    assert len(calls) == count and result["decision"] == "keep"
    assert f"HTTP {status}" in caplog.text
    assert "secret-provider-body" not in caplog.text and "stub-review" not in caplog.text


def test_persistent_owned_client(config, monkeypatch):
    client = httpx.Client(transport=httpx.MockTransport(lambda _: response(KEEP)))
    calls = []
    monkeypatch.setattr(httpx, "Client", lambda: calls.append(1) or client)
    with LLMReviewer(config) as reviewer:
        assert reviewer.review(article()) == reviewer.review(article()) == KEEP
        assert not client.is_closed
    assert calls == [1] and client.is_closed
