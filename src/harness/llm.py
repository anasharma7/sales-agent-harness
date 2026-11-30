"""The single doorway for every model call.

Agents, buyers and (later) the judge all call an LLMClient. Swapping providers
(Gemini, Claude, ...) means adding one class here; nothing else changes.
So far there is only FakeLLM, which replays a script so tests are deterministic.
"""

import json
import re
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from harness.models import LLMResponse, Message, Speaker, Turn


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
