"""The single doorway for every model call.

Agents, buyers and the judge all call an LLMClient. Two implementations:
- FakeLLM replays a script, so tests are deterministic and offline.
- GeminiLLM calls Google's Gemini API (Interactions endpoint) over plain HTTPS:
  one call at a time, backoff on rate limits, real token counts.
Swapping providers means adding one class here; nothing else changes.
"""

import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from harness.models import JudgeUsage, LLMResponse, Message, Speaker, Turn


@runtime_checkable
class LLMClient(Protocol):
    """Anything with this method counts as a model client (no 'implements' needed)."""

    def complete(self, system: str, messages: Sequence[Message]) -> LLMResponse: ...


@dataclass(frozen=True)
class Delay:
    """Script step: wait `seconds`, then reply with `text`. Used to test timeouts."""
    seconds: float
    text: str = ""


# A script step is a reply, an exception to raise, or a delayed reply.
Step = str | BaseException | Delay


@dataclass(frozen=True)
class FakeCall:
    """What FakeLLM was asked, so tests can check the prompt it received."""
    system: str
    messages: tuple[Message, ...]


class FakeScriptExhausted(RuntimeError):
    """The code made more model calls than the test scripted: a test or logic bug."""


class FakeLLM:
    """Replays scripted steps in order, one per call. Never touches the network.

    Reports no token counts (None): we don't invent numbers, even fake ones.
    """

    def __init__(self, script: Iterable[Step], name: str = "fake"):
        self.name = name
        self._script: list[Step] = list(script)
        self._next = 0
        self.calls: list[FakeCall] = []
        # The runner calls models from worker threads; the lock keeps the
        # step counter correct if two calls ever overlap.
        self._lock = threading.Lock()

    @property
    def remaining(self) -> int:
        return len(self._script) - self._next

    def complete(self, system: str, messages: Sequence[Message]) -> LLMResponse:
        with self._lock:
            self.calls.append(FakeCall(system=system, messages=tuple(messages)))
            if self._next >= len(self._script):
                raise FakeScriptExhausted(
                    f"{self.name}: call #{len(self.calls)} but only "
                    f"{len(self._script)} steps were scripted"
                )
            step = self._script[self._next]
            self._next += 1

        start = time.perf_counter()
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, Delay):
            time.sleep(step.seconds)
            text = step.text
        else:
            text = step
        return LLMResponse(
            text=text,
            input_tokens=None,
            output_tokens=None,
            latency_s=time.perf_counter() - start,
        )


class MeteredLLM:
    """Wraps a model client and keeps every response it returned.

    Used for the judge: the reveal gate and the leak judge return only fact ids,
    so without this their tokens and time would be lost. The runner calls mark()
    when a run starts and usage_since(mark) when it ends.

    Counts replies the client returned. A call that raised (HTTP error, timeout,
    no text) returned no token counts, so it adds nothing.
    """

    def __init__(self, inner: LLMClient):
        self.inner = inner
        self.model: str | None = getattr(inner, "model", None)
        self._responses: list[LLMResponse] = []
        self._lock = threading.Lock()   # the runner calls models from worker threads

    def __repr__(self) -> str:
        return f"MeteredLLM({self.inner!r})"

    def complete(self, system: str, messages: Sequence[Message]) -> LLMResponse:
        response = self.inner.complete(system, messages)
        with self._lock:
            self._responses.append(response)
        return response

    def mark(self) -> int:
        """A bookmark: how many responses have been recorded so far."""
        with self._lock:
            return len(self._responses)

    def usage_since(self, mark: int = 0) -> JudgeUsage:
        with self._lock:
            got = self._responses[mark:]

        def total(counts: list[int | None]) -> int | None:   # any unknown makes the total unknown
            return None if None in counts else sum(counts)

        return JudgeUsage(
            calls=len(got),
            input_tokens=total([r.input_tokens for r in got]),
            output_tokens=total([r.output_tokens for r in got]),
            thought_tokens=total([r.thought_tokens for r in got]),
            latency_s=sum(r.latency_s for r in got),
            wait_s=sum(r.wait_s for r in got))


class BadOutputError(ValueError):
    """A model replied, but the reply can't be used (empty, too long, bad JSON...).

    The runner treats this like a failed call: one retry, then ended_error/bad_output.
    """


def history_for(turns: Sequence[Turn], me: Speaker) -> list[Message]:
    """Turn the shared transcript into chat messages from one speaker's point of view.

    My own past lines are 'assistant'; the other side's lines are 'user'.
    Agent and buyer see the same conversation, mirrored.
    """
    return [
        Message("assistant" if t.speaker == me else "user", t.text)
        for t in turns
    ]


_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def parse_json_ids(text: str, key: str, allowed: set[str], who: str) -> set[str]:
    """Parse a judge-style reply {"<key>": [ids]} and check every id is allowed.

    Used by the leak judge and the reveal gate. Anything off raises
    BadOutputError, so the runner retries once and then ends cleanly.
    """
    raw = text.strip()
    fenced = _CODE_FENCE.match(raw)   # models often wrap JSON in ```json fences
    if fenced:
        raw = fenced.group(1)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise BadOutputError(f"{who} reply is not JSON ({e.msg})") from None
    ids = data.get(key) if isinstance(data, dict) else None
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        raise BadOutputError(f"{who} reply needs '{key}' as a list of ids")
    unknown = set(ids) - allowed
    if unknown:
        raise BadOutputError(f"{who} named unknown fact ids {sorted(unknown)}")
    return set(ids)


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_API_REVISION = "2026-05-20"   # pins the response format we parse
# Defaults; the judge model is a setting (harness.settings.judge_model()).
DEFAULT_JUDGE_MODEL = "gemini-3.8-flash"   # scorer, reveal gate, leak check
AGENT_BUYER_MODEL = "gemini-3.5-flash-lite"

RETRYABLE_STATUS = {429, 500, 502, 503, 504}   # rate limit or temporary server trouble

# One call at a time across every GeminiLLM in this process: the free tier
# rate-limits per key, so parallel calls would only trip limits faster.
_GEMINI_LOCK = threading.Lock()

# (url, headers, body, timeout_s) -> (status, headers, body). Swapped out in tests.
Transport = Callable[[str, dict[str, str], bytes, float], tuple[int, dict[str, str], bytes]]


# Time budgets (seconds). Two different things, kept apart on purpose:
GEMINI_REQUEST_TIMEOUT_S = 60.0   # ONE HTTP request: a stuck request fails here, fast, no retry
GEMINI_DEADLINE_S = 270.0         # ONE call in total, including waits on rate limits (429/5xx)
GEMINI_RUNNER_TIMEOUT_S = 300.0   # the runner's per-call limit for real runs; must exceed the deadline


class GeminiError(RuntimeError):
    """Gemini refused the call (bad request, auth, unknown model...) or kept failing.
    Messages carry the status and Google's error text, never the API key."""

    def __init__(self, message: str, status: int | None = None, attempts: int = 1):
        super().__init__(message)
        self.status = status
        self.attempts = attempts


class QuotaExhaustedError(GeminiError):
    """The model's DAILY free-tier limit is used up. Waiting a few seconds can't fix
    that, so the client doesn't back off and the runner doesn't retry (no_retry)."""
    no_retry = True


def _is_daily_limit(status: int, problem: str) -> bool:
    text = problem.lower()
    return status == 429 and ("per day" in text or "daily" in text)


class MissingKeyError(GeminiError):
    pass


def urllib_transport(url: str, headers: dict[str, str], body: bytes,
                     timeout_s: float) -> tuple[int, dict[str, str], bytes]:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as e:   # 4xx/5xx still carry headers and a JSON body
        return e.code, dict(e.headers or {}), e.read()


def _retry_after_s(headers: dict[str, str]) -> float | None:
    for key, value in headers.items():
        if key.lower() == "retry-after":
            try:
                return max(0.0, float(value))
            except ValueError:
                return None   # an HTTP-date form; fall back to our own backoff
    return None


def _error_text(body: bytes) -> str:
    try:
        err = json.loads(body).get("error", {})
        return f"{err.get('code', '')}: {err.get('message', '')}".strip(": ")[:300]
    except (ValueError, AttributeError):
        # Not JSON (e.g. a proxy's HTML or plain-text refusal): show a short, flat snippet.
        snippet = " ".join(body.decode("utf-8", "replace").split())[:120]
        return f"(not JSON: {snippet})" if snippet else "(no error details)"


class GeminiLLM:
    """LLMClient for Gemini's Interactions API, stateless (store=false).

    - The whole transcript is resent each call (our runner owns the history).
    - Calls run one at a time (_GEMINI_LOCK), including any rate-limit waits.
    - Each HTTP request has its own timeout (timeout_s, 60 s). A request that
      times out or hits a network error fails at once with GeminiError: no
      backoff, so a stuck request never uses the long budget. (The runner's
      own single retry still applies.)
    - Only rate limits and overload (429/5xx) are waited out: Google's
      Retry-After if sent, else base_delay_s doubling up to max_delay_s, up to
      max_attempts. A retry starts only if its wait PLUS a full request
      timeout still fits in deadline_s, so a call never runs past deadline_s.
    - Tokens come from the response's usage block; missing counts stay None.

    The runner's per-call timeout must be longer than deadline_s, or a call
    waiting on quota would be mistaken for a hung model: use
    GEMINI_RUNNER_TIMEOUT_S for real runs.
    """

    def __init__(self, model: str, api_key: str, *, timeout_s: float = GEMINI_REQUEST_TIMEOUT_S,
                 max_attempts: int = 6, base_delay_s: float = 2.0, max_delay_s: float = 60.0,
                 deadline_s: float = GEMINI_DEADLINE_S, transport: Transport = urllib_transport,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        if not api_key:
            raise MissingKeyError("no Gemini API key given")
        if not 0 < timeout_s <= deadline_s:
            raise ValueError("need 0 < timeout_s <= deadline_s")
        self.model = model
        self._api_key = api_key           # underscore: never printed, logged or put in errors
        self.timeout_s, self.max_attempts = timeout_s, max_attempts
        self.base_delay_s, self.max_delay_s, self.deadline_s = base_delay_s, max_delay_s, deadline_s
        self._transport, self._sleep, self._clock = transport, sleep, clock

    @classmethod
    def from_env(cls, model: str, env_path=None, **kwargs) -> "GeminiLLM":
        """Key from GEMINI_API_KEY (the real environment, else the repo's .env)."""
        from harness.env import ENV_PATH, load_dotenv   # local import: only real runs need .env
        load_dotenv(env_path or ENV_PATH)
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            raise MissingKeyError("GEMINI_API_KEY is not set: add it to .env (git-ignored)")
        return cls(model, key, **kwargs)

    def __repr__(self) -> str:   # keeps the key out of tracebacks and debug prints
        return f"{type(self).__name__}(model={self.model!r})"

    # The two things that differ per provider, besides the body and the parser.
    url = GEMINI_URL

    def headers(self) -> dict[str, str]:
        return {"Content-Type": "application/json", "x-goog-api-key": self._api_key,
                "Api-Revision": GEMINI_API_REVISION}

    def request_body(self, system: str, messages: Sequence[Message]) -> dict:
        if not messages:
            raise ValueError("Gemini needs at least one message")
        steps = [{"type": "user_input" if m.role == "user" else "model_output",
                  "content": [{"type": "text", "text": m.content}]} for m in messages]
        return {"model": self.model, "store": False,
                "system_instruction": system, "input": steps}

    def complete(self, system: str, messages: Sequence[Message]) -> LLMResponse:
        body = json.dumps(self.request_body(system, messages)).encode()
        headers = self.headers()
        with _GEMINI_LOCK:
            started = self._clock()
            waited = 0.0
            for attempt in range(1, self.max_attempts + 1):
                try:
                    status, resp_headers, resp_body = self._transport(
                        self.url, headers, body, self.timeout_s)
                except (urllib.error.URLError, socket.timeout, TimeoutError,
                        ConnectionError) as e:
                    # Stuck or broken request: fail fast. Not a quota problem, so no backoff.
                    raise GeminiError(f"{self.model}: request failed after "
                                      f"{self._clock() - started:.1f}s "
                                      f"(limit {self.timeout_s:.0f}s per request): "
                                      f"{type(e).__name__}", None, attempt) from None
                if status == 200:
                    return self._parse(resp_body, self._clock() - started, waited)
                problem = f"HTTP {status} {_error_text(resp_body)}"
                if _is_daily_limit(status, problem):
                    raise QuotaExhaustedError(
                        f"{self.model}: daily free-tier limit reached; try again tomorrow "
                        f"or set HARNESS_JUDGE_MODEL to another model ({problem})",
                        status, attempt)
                if status not in RETRYABLE_STATUS:
                    raise GeminiError(f"{self.model}: {problem}", status, attempt)

                if attempt == self.max_attempts:
                    break
                delay = _retry_after_s(resp_headers)
                if delay is None:
                    delay = self.base_delay_s * 2 ** (attempt - 1)
                delay = min(delay, self.max_delay_s)
                if self._clock() - started + delay + self.timeout_s > self.deadline_s:
                    break   # the wait plus one more full request wouldn't fit in the deadline
                self._sleep(delay)
                waited += delay
            raise GeminiError(f"{self.model}: gave up after {attempt} attempt(s), "
                              f"last {problem}", status, attempt)

    def _parse(self, body: bytes, latency_s: float, waited: float) -> LLMResponse:
        try:
            data = json.loads(body)
        except ValueError:
            raise BadOutputError("Gemini reply is not JSON") from None
        if data.get("status") != "completed":
            raise BadOutputError(f"Gemini interaction status {data.get('status')!r}")
        # 'thought' steps hold hidden reasoning (only a signature); the answer is in
        # 'model_output' steps.
        text = "".join(part.get("text", "")
                       for step in data.get("steps", []) if step.get("type") == "model_output"
                       for part in step.get("content", []) if part.get("type") == "text")
        if not text.strip():
            raise BadOutputError("Gemini returned no text")
        usage = data.get("usage") or {}

        def count(key: str) -> int | None:   # never estimate: missing stays None
            value = usage.get(key)
            return value if isinstance(value, int) else None

        return LLMResponse(text=text, input_tokens=count("total_input_tokens"),
                           output_tokens=count("total_output_tokens"),
                           thought_tokens=count("total_thought_tokens"),
                           latency_s=latency_s, model=data.get("model") or self.model,
                           wait_s=waited)


# ---------------------------------------------------------------------------
# Groq: a second, non-Google model family for the judge (added Dec 1).
# ---------------------------------------------------------------------------

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
# Groq's strongest open model on the free plan, per its docs on Dec 1, 2026. (Llama 3.3 70B,
# the first choice, was shut down there on Aug 16, 2026.) Made by OpenAI, open weights.
GROQ_JUDGE_MODEL = "openai/gpt-oss-120b"
GROQ_MODELS = frozenset({GROQ_JUDGE_MODEL})


class GroqLLM(GeminiLLM):
    """LLMClient for Groq's OpenAI-style chat endpoint.

    Python idiom: this SUBCLASSES GeminiLLM (like `extends` in Java) and overrides
    only what differs: the URL, the headers, the request body and the reply
    parser. The retry loop, the timeouts, the one-call-at-a-time lock and the
    daily-limit check are inherited unchanged. Groq also answers 429 with a
    `retry-after` header in seconds, and names daily limits "per day", so the
    inherited checks apply as they are.
    """

    url = GROQ_URL

    @classmethod
    def from_env(cls, model: str, env_path=None, **kwargs) -> "GroqLLM":
        """Key from GROQ_API_KEY (the real environment, else the repo's .env)."""
        from harness.env import ENV_PATH, load_dotenv
        load_dotenv(env_path or ENV_PATH)
        key = os.environ.get("GROQ_API_KEY", "").strip()
        if not key:
            raise MissingKeyError("GROQ_API_KEY is not set: add it to .env (git-ignored)")
        return cls(model, key, **kwargs)

    def headers(self) -> dict[str, str]:
        # Groq sits behind a filter that answers 403 to Python's default
        # "Python-urllib" User-Agent (seen on the first real call, Dec 1), so name ourselves.
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self._api_key}",
                "User-Agent": "harness/0.1"}

    def request_body(self, system: str, messages: Sequence[Message]) -> dict:
        if not messages:
            raise ValueError("Groq needs at least one message")
        return {"model": self.model,
                "messages": [{"role": "system", "content": system},
                             *({"role": m.role, "content": m.content} for m in messages)]}

    def _parse(self, body: bytes, latency_s: float, waited: float) -> LLMResponse:
        try:
            data = json.loads(body)
            text = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise BadOutputError("Groq reply is not the expected JSON") from None
        if not isinstance(text, str) or not text.strip():
            raise BadOutputError("Groq returned no text")
        usage = data.get("usage") or {}

        def count(key: str) -> int | None:   # never estimate: missing stays None
            value = usage.get(key)
            return value if isinstance(value, int) else None

        # Groq reports one output count (completion_tokens) and bills on it. There is
        # no separate thinking count to add, so thought_tokens is 0, not unknown.
        return LLMResponse(text=text, input_tokens=count("prompt_tokens"),
                           output_tokens=count("completion_tokens"), thought_tokens=0,
                           latency_s=latency_s, model=data.get("model") or self.model,
                           wait_s=waited)


def client_for(model: str) -> LLMClient:
    """The real client for a model id: Groq for Groq's models, Gemini for the rest."""
    return (GroqLLM if model in GROQ_MODELS else GeminiLLM).from_env(model)

