"""Real-model adapters, exercised against a mocked transport (no network, no keys)."""
import json
from datetime import date

import httpx
import pytest

from fama_poc.catalog import Catalog
from fama_poc.config import ROOT
from fama_poc.llm import HTTPChatLLM, build_llm, MockLLM

PRODUCT = Catalog.load(ROOT / "data" / "catalog.json").get("DW-1001")


def make(provider, reply_text):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(request.url), dict(request.headers), json.loads(request.content)
        if provider == "openai":
            return httpx.Response(200, json={"choices": [{"message": {"content": reply_text}}]})
        return httpx.Response(200, json={"content": [{"type": "text", "text": reply_text}]})

    llm = HTTPChatLLM(provider, "test-key-not-real", "any-model", client=httpx.Client(transport=httpx.MockTransport(handler)))
    return llm, seen


@pytest.mark.parametrize("provider,path,auth", [("openai", "/v1/chat/completions", "authorization"), ("anthropic", "/v1/messages", "x-api-key")])
def test_request_shape_and_json_extraction(provider, path, auth):
    llm, seen = make(provider, 'Sure! {"intent": "quote", "qty": 500}')
    out = llm.parse("500 mugs", 1, [])
    assert out == {"intent": "quote", "qty": 500} and seen["url"].endswith(path) and auth in seen["headers"]
    assert seen["body"]["model"] == "any-model" and seen["body"]["temperature"] == 0


def test_feedback_from_failed_checks_is_sent_to_the_model_on_retry():
    llm, seen = make("openai", '{"x": 1}')
    llm.draft({"qty": 500}, PRODUCT, {"as_of": date(2026, 12, 9)}, 2, ["output:number_mismatch:total"])
    assert "number_mismatch" in json.dumps(seen["body"])


def test_a_model_that_returns_garbage_is_a_failed_attempt_not_a_crash(rt):
    from fama_poc.engine import QuoteRequest
    llm, _ = make("openai", "I cannot help with that")
    rt.engine._llm_factory = lambda faults: llm
    d = rt.engine.handle(QuoteRequest(message="500 thermos bottles, 2-color logo"))
    assert d.outcome == "refused" and d.attempts == 3 and d.detail["last_violations"][0]["code"] == "model_error"


def test_adapter_never_ships_defaults_for_keys_or_models(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("FAMA_LLM_MODEL", raising=False)
    with pytest.raises(RuntimeError):
        build_llm("openai")
    assert isinstance(build_llm("mock"), MockLLM)
    with pytest.raises(ValueError):
        build_llm("nope")
