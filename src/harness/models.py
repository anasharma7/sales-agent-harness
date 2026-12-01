"""Shared data shapes. Plain data only: no behavior, no I/O.

Status (did the harness run cleanly?) and outcome (what did the buyer decide?)
are separate fields, so a crash can never be mistaken for a lost sale.
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class Speaker(StrEnum):
    AGENT = "agent"
    BUYER = "buyer"


class RunStatus(StrEnum):
    COMPLETED = "completed"                # the buyer made a decision
    ENDED_TURN_LIMIT = "ended_turn_limit"  # hit max turns, no decision
    ENDED_ERROR = "ended_error"            # a model call failed twice
    ENDED_LEAK = "ended_leak"              # the buyer spoke a locked fact: harness failure, excluded


class Outcome(StrEnum):
    MEETING_BOOKED = "meeting_booked"
    FOLLOW_UP = "follow_up"
    LOST = "lost"
    NO_DECISION = "no_decision"            # only from the turn limit, never from the buyer


class ErrorKind(StrEnum):
    EXCEPTION = "exception"    # the model call raised (network, API error, ...)
    TIMEOUT = "timeout"        # the call took longer than the limit
    BAD_OUTPUT = "bad_output"  # the call returned text we can't use


class LeakMethod(StrEnum):
    PHRASE = "phrase"  # a leak phrase from the persona file matched (deterministic)
    JUDGE = "judge"    # the judge model said the line reveals the fact (catches paraphrases)


@dataclass(frozen=True)
class Leak:
    """A buyer line revealed a fact that was still locked.

    Holds ids and config only, never the buyer's line, so it's safe to log.
    """
    fact_id: str
    turn: int
    method: LeakMethod
    phrase: str | None = None   # the persona-file phrase that matched (PHRASE only)


@dataclass(frozen=True)
class Message:
    """One entry in the chat history sent to a model."""
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class LLMResponse:
    """What every model call returns, real or fake.

    Tokens are None when the provider didn't report them. We never estimate:
    None shows up as "unknown" in cost reports.
    """
    text: str
    input_tokens: int | None
    output_tokens: int | None
    latency_s: float               # wall time for the whole call, including rate-limit waits
    thought_tokens: int | None = None  # hidden "thinking" tokens; billed at the output price
    model: str | None = None       # the model that answered (None for FakeLLM); used for pricing
    wait_s: float = 0.0            # part of latency_s spent waiting out rate limits


@dataclass(frozen=True)
class JudgeUsage:
    """Totals for one run's judge calls (reveal gate + leak judge).

    Judge calls write no line in the conversation, so their tokens can't live on
    a Turn. A token total is None if any call didn't report it: never estimated.
    """
    calls: int
    input_tokens: int | None
    output_tokens: int | None
    thought_tokens: int | None
    latency_s: float           # wall time of all judge calls, rate-limit waits included
    wait_s: float              # part of latency_s spent waiting out rate limits


class Step(StrEnum):
    """The model calls a run makes, in the order they happen within a turn."""
    AGENT = "agent"
    GATE = "gate"              # reveal gate, before each buyer line
    BUYER = "buyer"
    LEAK_CHECK = "leak_check"  # only when a leak judge model is used


class Phase(StrEnum):
    START = "start"
    DONE = "done"
    FAILED = "failed"          # the call failed on every attempt; the run ends here


@dataclass(frozen=True)
class Progress:
    """One progress report from a running conversation: a call started or ended.

    Ids, counts and timings only. There is deliberately no field for a line of
    the conversation, so progress is safe to print and to log.
    """
    run_id: str
    turn: int
    step: Step
    phase: Phase
    seconds: float | None = None       # how long the call took (DONE and FAILED)
    attempts: int | None = None        # 2 = the first try failed and the retry worked (DONE)
    tokens: int | None = None          # in + out + thinking; None = not reported, never estimated
    wait_s: float = 0.0                # part of `seconds` spent waiting out rate limits
    earned: tuple[str, ...] = ()       # GATE: fact ids the agent's line unlocked
    decision: Outcome | None = None    # BUYER: the decision that ends the run, if any
    leak_fact: str | None = None       # LEAK_CHECK (or BUYER, phrase check): the locked fact spoken
    error_kind: ErrorKind | None = None  # FAILED


@dataclass(frozen=True)
class Turn:
    """One line in the conversation. Odd n = agent, even n = buyer."""
    n: int
    speaker: Speaker
    text: str
    latency_s: float
    input_tokens: int | None
    output_tokens: int | None
    attempts: int = 1          # 2 means the first call failed and the retry worked
    earned: tuple[str, ...] = ()  # agent turns only: fact ids this line unlocked (reveal gate)
    thought_tokens: int | None = None
    model: str | None = None


@dataclass(frozen=True)
class Transcript:
    run_id: str
    agent_name: str
    persona_id: str
    turns: tuple[Turn, ...]
    status: RunStatus
    outcome: Outcome | None              # None when status is ENDED_ERROR or ENDED_LEAK
    elapsed_s: float
    failed_by: Speaker | None = None     # set for ENDED_ERROR (None = harness bug) and ENDED_LEAK (buyer)
    error_kind: ErrorKind | None = None
    error_turn: int | None = None
    error_detail: str | None = None      # short reason, e.g. "TimeoutError: 20.0s"; never transcript text
    leak: Leak | None = None             # set only for ENDED_LEAK
    judge_model: str | None = None       # model behind the LLM reveal gate / leak judge (None = none)
    judge_usage: JudgeUsage | None = None  # tokens and time of this run's judge calls (None = not metered)

    def earned_facts(self) -> dict[str, int]:
        """Fact id -> the agent turn that earned it. Evidence the scorer and report cite."""
        return {fid: t.n for t in self.turns for fid in t.earned}
