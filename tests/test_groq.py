"""GroqLLM with a fake transport: the second model family for the judge. All offline."""

import json
from datetime import date
from decimal import Decimal

import pytest

from harness.llm import (GROQ_JUDGE_MODEL, GROQ_URL, BadOutputError, GeminiLLM, GroqLLM,
                         MissingKeyError, QuotaExhaustedError, client_for)
from harness.models import Message
from harness.pricing import cost_usd
from test_gemini import FakeClock, FakeTransport

KEY = "test-groq-key"
MSGS = [Message("user", "Score this conversation.")]


def ok_body(text='{"scores": []}', prompt=1200, completion=300):
    return json.dumps({
        "model": GROQ_JUDGE_MODEL,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion,
                  "total_tokens": prompt + completion},
    }).encode()


def client(*replies, **kwargs):
    transport, clock = FakeTransport(*replies), FakeClock()
    llm = GroqLLM(GROQ_JUDGE_MODEL, KEY, transport=transport, sleep=clock.sleep,
                  clock=clock, **kwargs)
    return llm, transport, clock


def test_the_request_goes_to_groq_in_chat_format_with_a_bearer_key():
    llm, transport, _ = client((200, {}, ok_body()))
    llm.complete("You are a judge.", MSGS)
    req = transport.requests[0]
    assert req["url"] == GROQ_URL
    assert req["headers"]["Authorization"] == f"Bearer {KEY}"
    assert "x-goog-api-key" not in req["headers"]
    assert req["headers"]["User-Agent"] == "harness/0.1"   # the default urllib one gets a 403
    assert req["body"] == {"model": GROQ_JUDGE_MODEL, "messages": [
        {"role": "system", "content": "You are a judge."},
        {"role": "user", "content": "Score this conversation."}]}


def test_text_and_real_token_counts_come_from_the_reply():
    llm, _, _ = client((200, {}, ok_body("hello", prompt=1200, completion=300)))
    r = llm.complete("s", MSGS)
    assert (r.text, r.input_tokens, r.output_tokens, r.thought_tokens) == ("hello", 1200, 300, 0)
    assert r.model == GROQ_JUDGE_MODEL


def test_missing_token_counts_stay_unknown_and_so_does_the_cost():
    body = json.dumps({"choices": [{"message": {"content": "hi"}}]}).encode()
    llm, _, _ = client((200, {}, body))
    r = llm.complete("s", MSGS)
    assert r.input_tokens is None and r.output_tokens is None
    assert cost_usd(r.model, r.input_tokens, r.output_tokens, r.thought_tokens,
                    date(2026, 12, 1)) is None


def test_the_judge_model_is_priced():
    cost = cost_usd(GROQ_JUDGE_MODEL, 1_000_000, 1_000_000, 0, date(2026, 12, 1))
    assert cost == Decimal("0.33") + Decimal("0.71")


@pytest.mark.parametrize("body", [b"not json", b'{"choices": []}',
                                  b'{"choices": [{"message": {"content": "  "}}]}'])
def test_a_reply_without_text_is_bad_output(body):
    llm, _, _ = client((200, {}, body))
    with pytest.raises(BadOutputError):
        llm.complete("s", MSGS)


def test_a_rate_limit_waits_for_retry_after_then_succeeds():
    llm, transport, clock = client((429, {"retry-after": "7"}, b"{}"), (200, {}, ok_body()))
    r = llm.complete("s", MSGS)
    assert clock.sleeps == [7.0] and r.wait_s == 7.0 and len(transport.requests) == 2


def test_a_daily_limit_fails_at_once_without_waiting():
    body = json.dumps({"error": {"code": "rate_limit_exceeded", "message":
                       "Rate limit reached on requests per day (RPD): Limit 1000"}}).encode()
    llm, transport, clock = client((429, {"retry-after": "3000"}, body))
    with pytest.raises(QuotaExhaustedError, match="daily free-tier limit"):
        llm.complete("s", MSGS)
    assert clock.sleeps == [] and len(transport.requests) == 1


def test_the_key_never_shows_in_repr():
    assert KEY not in repr(client()[0]) and "GroqLLM" in repr(client()[0])


def test_the_client_is_chosen_by_model_and_needs_its_own_key(monkeypatch):
    with pytest.raises(MissingKeyError, match="GROQ_API_KEY"):
        client_for(GROQ_JUDGE_MODEL)
    monkeypatch.setenv("GROQ_API_KEY", KEY)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    assert type(client_for(GROQ_JUDGE_MODEL)) is GroqLLM
    assert type(client_for("gemini-3.8-flash")) is GeminiLLM


def test_a_refusal_that_is_not_json_still_says_something_useful():
    from harness.llm import GeminiError
    llm, _, _ = client((403, {}, b"error code: 1010"))
    with pytest.raises(GeminiError, match="HTTP 403 .not JSON: error code: 1010"):
        llm.complete("s", MSGS)
