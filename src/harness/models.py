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


class Outcome(StrEnum):
    MEETING_BOOKED = "meeting_booked"
    FOLLOW_UP = "follow_up"
    LOST = "lost"
    NO_DECISION = "no_decision"            # only from the turn limit, never from the buyer


class ErrorKind(StrEnum):
    EXCEPTION = "exception"    # the model call raised (network, API error, ...)
    TIMEOUT = "timeout"        # the call took longer than the limit
    BAD_OUTPUT = "bad_output"  # the call returned text we can't use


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
    latency_s: float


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


@dataclass(frozen=True)
class Transcript:
    run_id: str
    agent_name: str
    persona_id: str
    turns: tuple[Turn, ...]
    status: RunStatus
    outcome: Outcome | None              # None when status is ENDED_ERROR
    elapsed_s: float
    failed_by: Speaker | None = None     # set only for ENDED_ERROR
    error_kind: ErrorKind | None = None
    error_turn: int | None = None
    error_detail: str | None = None      # short reason, e.g. "TimeoutError: 20.0s"; never transcript text
