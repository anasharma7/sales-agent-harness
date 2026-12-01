"""GeminiLLM with a fake transport: request shape, parsing, backoff, one call at a time.

Offline: no network, no key, no real sleeping (sleep and clock are injected).
Response bodies copy the shape of real Interactions API replies seen on Nov 30.
"""

import json
import os
import threading
import time
import urllib.error

import pytest

from harness.env import load_dotenv
from harness.llm import (GEMINI_API_REVISION, GEMINI_DEADLINE_S, GEMINI_REQUEST_TIMEOUT_S,
                         GEMINI_RUNNER_TIMEOUT_S, GEMINI_URL, BadOutputError, GeminiError,
                         GeminiLLM, MissingKeyError)
from harness.models import Message

KEY = "test-key-abc123"


def ok_body(text="Mostly by hand.", inp=39, out=9, thought=0, model="gemini-3.5-flash-lite"):
    return json.dumps({
        "status": "completed", "object": "interaction", "model": model,
        "usage": {"total_input_tokens": inp, "total_output_tokens": out,
                  "total_thought_tokens": thought, "total_tokens": inp + out + thought},
        "steps": [{"type": "thought", "signature": "opaque"},
                  {"type": "model_output", "content": [{"type": "text", "text": text}]}],
    }).encode()


def err_body(code="service_unavailable", message="high demand"):
    return json.dumps({"error": {"code": code, "message": message}}).encode()


class FakeTransport:
    """Replays (status, headers, body) or raises an exception, recording each request."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, url, headers, body, timeout_s):
        self.requests.append({"url": url, "headers": headers,
                              "body": json.loads(body), "timeout_s": timeout_s})
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


class FakeClock:
    """sleep() advances the clock instead of waiting, so backoff tests run instantly."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


def client(*replies, **kwargs):
    transport, clock = FakeTransport(*replies), FakeClock()
    llm = GeminiLLM("gemini-3.5-flash-lite", KEY, transport=transport,
                    sleep=clock.sleep, clock=clock, **kwargs)
    return llm, transport, clock


MSGS = [Message("user", "Hi Dana, how do you handle invoices?"),
        Message("assistant", "Mostly by hand."),
        Message("user", "What did you just tell me?")]


# ---- request and response ----------------------------------------------------------
def test_request_shape(monkeypatch):
    llm, transport, _ = client((200, {}, ok_body()))
    llm.complete("You are Dana.", MSGS)
    req = transport.requests[0]

    assert req["url"] == GEMINI_URL
    assert req["headers"]["x-goog-api-key"] == KEY
    assert req["headers"]["Api-Revision"] == GEMINI_API_REVISION
    assert req["body"]["model"] == "gemini-3.5-flash-lite"
    assert req["body"]["store"] is False                    # stateless: our runner owns history
    assert req["body"]["system_instruction"] == "You are Dana."
    assert [s["type"] for s in req["body"]["input"]] == ["user_input", "model_output", "user_input"]
    assert req["body"]["input"][1]["content"] == [{"type": "text", "text": "Mostly by hand."}]


def test_reply_text_and_real_token_counts():
    llm, _, _ = client((200, {}, ok_body("Hello.", inp=13, out=5, thought=7)))
    r = llm.complete("sys", MSGS)
    assert r.text == "Hello."                               # thought step ignored
    assert (r.input_tokens, r.output_tokens, r.thought_tokens) == (13, 5, 7)
    assert r.model == "gemini-3.5-flash-lite" and r.wait_s == 0.0


def test_missing_usage_stays_unknown():
    body = json.loads(ok_body())
    del body["usage"]["total_thought_tokens"]
    llm, _, _ = client((200, {}, json.dumps(body).encode()))
    r = llm.complete("sys", MSGS)
    assert r.thought_tokens is None and r.input_tokens == 39   # never estimated


@pytest.mark.parametrize("body, problem", [
    (b"<html>oops</html>", "not JSON"),
    (json.dumps({"status": "failed", "steps": []}).encode(), "status 'failed'"),
    (json.dumps({"status": "completed", "steps": [{"type": "thought"}]}).encode(), "no text"),
])
def test_unusable_200_reply_is_bad_output(body, problem):
    llm, _, _ = client((200, {}, body))
    with pytest.raises(BadOutputError, match=problem):
        llm.complete("sys", MSGS)


def test_empty_history_is_refused():
    llm, transport, _ = client()
    with pytest.raises(ValueError):
        llm.complete("sys", [])
    assert transport.requests == []


# ---- backoff -------------------------------------------------------------------------
def test_429_waits_for_retry_after_then_succeeds():
    llm, transport, clock = client((429, {"Retry-After": "30"}, err_body("resource_exhausted")),
                                   (200, {}, ok_body()))
    r = llm.complete("sys", MSGS)
    assert clock.sleeps == [30.0]                           # Google's suggested wait
    assert len(transport.requests) == 2
    assert r.wait_s == 30.0 and r.latency_s == 30.0         # latency includes the wait


def test_503_without_retry_after_backs_off_exponentially():
    llm, _, clock = client((503, {}, err_body()), (503, {}, err_body()), (502, {}, b""),
                           (200, {}, ok_body()))
    llm.complete("sys", MSGS)
    assert clock.sleeps == [2.0, 4.0, 8.0]


def test_wait_is_capped_at_max_delay():
    llm, _, clock = client((429, {"retry-after": "600"}, b""), (200, {}, ok_body()))
    llm.complete("sys", MSGS)
    assert clock.sleeps == [60.0]


# ---- time budgets: a stuck request fails fast; only quota waits use the long budget ---
def test_each_request_gets_its_own_60s_timeout():
    llm, transport, _ = client((503, {}, b""), (200, {}, ok_body()))
    llm.complete("sys", MSGS)
    assert [r["timeout_s"] for r in transport.requests] == [60.0, 60.0]
    assert GEMINI_REQUEST_TIMEOUT_S == 60.0


@pytest.mark.parametrize("error", [TimeoutError("timed out"),
                                   urllib.error.URLError("connection reset")])
def test_stuck_or_broken_request_fails_fast_without_backoff(error):
    llm, transport, clock = client(error, (200, {}, ok_body()))
    with pytest.raises(GeminiError, match="limit 60s per request") as e:
        llm.complete("sys", MSGS)
    assert len(transport.requests) == 1 and clock.sleeps == []   # no long-budget waiting
    assert e.value.status is None


def test_slow_rate_limited_requests_never_pass_the_deadline():
    clock = FakeClock()

    def slow_429(url, headers, body, timeout_s):
        clock.now += timeout_s                      # every request uses its full 60 s
        return 429, {"Retry-After": "10"}, b""

    llm = GeminiLLM("gemini-3.8-flash", KEY, transport=slow_429, sleep=clock.sleep, clock=clock)
    with pytest.raises(GeminiError, match="gave up"):
        llm.complete("sys", MSGS)
    assert clock.now <= GEMINI_DEADLINE_S < GEMINI_RUNNER_TIMEOUT_S


def test_timeout_longer_than_deadline_is_refused():
    with pytest.raises(ValueError):
        GeminiLLM("m", KEY, timeout_s=300, deadline_s=270)


def test_gives_up_after_max_attempts():
    llm, transport, clock = client(*[(503, {}, err_body())] * 3, max_attempts=3)
    with pytest.raises(GeminiError, match="gave up after 3 attempt") as e:
        llm.complete("sys", MSGS)
    assert e.value.status == 503 and len(transport.requests) == 3
    assert clock.sleeps == [2.0, 4.0]                       # no pointless sleep after the last try


def test_stops_before_blowing_the_deadline():
    llm, transport, clock = client(*[(429, {"Retry-After": "50"}, b"")] * 6, deadline_s=120)
    with pytest.raises(GeminiError, match="gave up after 2 attempt"):
        llm.complete("sys", MSGS)
    # 1st retry: 0 + 50 wait + 60 request = 110 <= 120. 2nd: 50 + 50 + 60 = 160 > 120: stop.
    assert clock.sleeps == [50.0]


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_client_errors_are_not_retried(status):
    llm, transport, clock = client((status, {}, err_body("bad_request", "nope")))
    with pytest.raises(GeminiError, match=f"HTTP {status} bad_request: nope") as e:
        llm.complete("sys", MSGS)
    assert e.value.status == status
    assert len(transport.requests) == 1 and clock.sleeps == []


def test_api_key_never_appears_in_errors_or_repr():
    llm, _, _ = client((403, {}, err_body("permission_denied", "key rejected")),
                       *[(503, {}, b"")] * 6)
    for _ in range(2):
        try:
            llm.complete("sys", MSGS)
        except GeminiError as e:
            assert KEY not in str(e)
    assert KEY not in repr(llm)


# ---- one call at a time ------------------------------------------------------------------
def test_calls_never_overlap_across_clients():
    active, peak, lock = [0], [0], threading.Lock()

    def slow_transport(url, headers, body, timeout_s):
        with lock:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
        time.sleep(0.05)
        with lock:
            active[0] -= 1
        return 200, {}, ok_body()

    clients = [GeminiLLM(m, KEY, transport=slow_transport)
               for m in ("gemini-3.5-flash-lite", "gemini-3.8-flash")] * 2
    threads = [threading.Thread(target=c.complete, args=("sys", MSGS)) for c in clients]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] == 1


# ---- key loading ------------------------------------------------------------------------
@pytest.fixture
def clean_key_env():
    """Remove GEMINI_API_KEY for the test and put back whatever was there after."""
    saved = os.environ.pop("GEMINI_API_KEY", None)
    yield
    os.environ.pop("GEMINI_API_KEY", None)
    if saved is not None:
        os.environ["GEMINI_API_KEY"] = saved


def test_from_env_reads_the_key_from_dotenv(tmp_path, clean_key_env):
    env = tmp_path / ".env"
    env.write_text('# comment\nGEMINI_API_KEY="from-file"\n')
    assert GeminiLLM.from_env("gemini-3.5-flash-lite", env_path=env)._api_key == "from-file"


def test_real_environment_wins_over_dotenv(tmp_path, clean_key_env):
    os.environ["GEMINI_API_KEY"] = "from-shell"
    env = tmp_path / ".env"
    env.write_text("GEMINI_API_KEY=from-file\n")
    load_dotenv(env)
    assert os.environ["GEMINI_API_KEY"] == "from-shell"


def test_missing_key_is_a_clear_error(tmp_path, clean_key_env):
    with pytest.raises(MissingKeyError, match="GEMINI_API_KEY is not set"):
        GeminiLLM.from_env("gemini-3.5-flash-lite", env_path=tmp_path / "none.env")


# ---- daily quota: fail at once ----------------------------------------------

def test_a_daily_limit_fails_at_once_without_backoff():
    from harness.llm import QuotaExhaustedError
    body = json.dumps({"error": {"code": "too_many_requests", "message":
                       "Rate limit exceeded for model gemini-3.8-flash "
                       "(limit: 20 requests per day on Free Tier)."}}).encode()
    calls, sleeps = [], []

    def transport(url, headers, payload, timeout_s):
        calls.append(1)
        return 429, {"Retry-After": "30"}, body

    llm = GeminiLLM("gemini-3.8-flash", "k", transport=transport, sleep=sleeps.append)
    with pytest.raises(QuotaExhaustedError) as e:
        llm.complete("sys", [Message("user", "hi")])

    assert len(calls) == 1 and sleeps == []          # one request, no waiting
    assert "daily free-tier limit reached" in str(e.value)
    assert e.value.no_retry is True


def test_a_per_minute_limit_still_backs_off():
    body = json.dumps({"error": {"code": "too_many_requests",
                                 "message": "Rate limit exceeded (per minute)."}}).encode()
    ok = json.dumps({"status": "completed", "model": "m", "steps": [
        {"type": "model_output", "content": [{"type": "text", "text": "hi"}]}],
        "usage": {"total_input_tokens": 1, "total_output_tokens": 1,
                  "total_thought_tokens": 0}}).encode()
    replies, sleeps = [(429, {}, body), (200, {}, ok)], []
    llm = GeminiLLM("m", "k", transport=lambda *a: replies.pop(0), sleep=sleeps.append)

    assert llm.complete("sys", [Message("user", "hi")]).text == "hi"
    assert sleeps == [2.0]
