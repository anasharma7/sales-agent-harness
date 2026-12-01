"""The conversation runner: plain code that owns the conversation.

Models only write lines. This code decides who speaks (agent on odd turns,
buyer on even turns), when it ends (buyer decision or turn limit), and what
happens when a model call fails (one retry, then a clean ended_error).
Before each buyer turn the reveal gate decides which facts the agent's latest
line earned; the buyer is told only unlocked facts. Every buyer line is then
leak-checked; a locked fact spoken ends the run as ended_leak.
run_conversation() never raises and never hangs.
"""

import dataclasses
import threading
import time
import uuid
from collections.abc import Callable
from typing import TypeVar

from harness.agents import Agent
from harness.buyer import Buyer
from harness.gate import KeywordGate, RevealGate
from harness.leak import LeakJudge, check_leak
from harness.llm import BadOutputError, MeteredLLM
from harness.models import (ErrorKind, Leak, Outcome, Phase, Progress, RunStatus, Speaker, Step,
                            Transcript, Turn)

T = TypeVar("T")

DEFAULT_MAX_TURNS = 16      # 8 agent lines + 8 buyer lines
DEFAULT_TIMEOUT_S = 20.0
DEFAULT_RETRIES = 1


class CallTimeout(Exception):
    pass


class CallFailed(Exception):
    """A model call failed on every attempt."""

    def __init__(self, kind: ErrorKind, detail: str):
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


def run_with_timeout(fn: Callable[[], T], timeout_s: float) -> T:
    """Run fn on a daemon thread and wait at most timeout_s.

    Python can't kill a thread, so a timed-out call keeps running in the
    background. Daemon threads don't block the program from exiting, so even a
    call that never returns can't hang the harness. Real clients will also pass
    the timeout to their HTTP library so the call itself gives up.
    """
    box: dict[str, object] = {}
    done = threading.Event()

    def target() -> None:
        try:
            box["value"] = fn()
        except Exception as e:  # hand the error back to the waiting thread
            box["error"] = e
        finally:
            done.set()

    threading.Thread(target=target, daemon=True, name="model-call").start()
    if not done.wait(timeout_s):
        raise CallTimeout(f"no reply after {timeout_s}s")
    if "error" in box:
        raise box["error"]  # type: ignore[misc]
    return box["value"]  # type: ignore[return-value]


def call_with_retry(fn: Callable[[], T], *, timeout_s: float, retries: int) -> tuple[T, int]:
    """Try fn up to 1 + retries times. Returns (result, attempts) or raises CallFailed."""
    failure = CallFailed(ErrorKind.EXCEPTION, "no attempts made")
    for attempt in range(1, retries + 2):
        try:
            return run_with_timeout(fn, timeout_s), attempt
        except CallTimeout as e:
            failure = CallFailed(ErrorKind.TIMEOUT, f"CallTimeout: {e}")
        except BadOutputError as e:
            failure = CallFailed(ErrorKind.BAD_OUTPUT, f"BadOutputError: {e}")
        except Exception as e:
            failure = CallFailed(ErrorKind.EXCEPTION, f"{type(e).__name__}: {e}"[:200])
            if getattr(e, "no_retry", False):   # e.g. a daily quota: a retry can't help
                break
    raise failure


def _judge_model_of(*judges: object) -> str | None:
    """The one model behind the LLM-based judges (gate, leak judge), or None if neither
    uses a real model. Two different judge models in one run is refused."""
    models = {getattr(getattr(j, "llm", None), "model", None) for j in judges if j is not None}
    models.discard(None)
    if len(models) > 1:
        raise ValueError(f"one judge model per run, got {sorted(models)}")
    return models.pop() if models else None


def _judge_meter_of(*judges: object) -> MeteredLLM | None:
    """The metered client behind the LLM judges, if they use one. The gate and the
    leak judge share one judge client, so there is at most one meter per run."""
    meters = {id(m): m for m in (getattr(j, "llm", None) for j in judges)
              if isinstance(m, MeteredLLM)}
    if len(meters) > 1:
        raise ValueError("one metered judge client per run: give the gate and the "
                         "leak judge the same client")
    return next(iter(meters.values()), None)


def _total(*counts: int | None) -> int | None:
    """Sum of token counts; unknown if any count is unknown (never estimated)."""
    return None if None in counts else sum(counts)


def run_conversation(
    agent: Agent,
    buyer: Buyer,
    *,
    max_turns: int = DEFAULT_MAX_TURNS,
    call_timeout_s: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
    run_id: str | None = None,
    leak_judge: LeakJudge | None = None,
    gate: RevealGate | None = None,
    on_event: Callable[[Progress], None] | None = None,
) -> Transcript:
    """Run one conversation.

    gate: decides which facts the agent earns. Default KeywordGate (offline,
    deterministic); pass LLMRevealGate for real runs.
    leak_judge: optional; the phrase leak check is always on, the judge also
    catches paraphrases (one extra model call per buyer line).
    on_event: optional listener, called when each model call starts and ends
    (ids, counts and timings only, never conversation text). It lets a caller
    show progress during a slow run; an error inside it never affects the run.
    """
    gate = gate or KeywordGate()
    judge_model = _judge_model_of(gate, leak_judge)   # raises before the run if they disagree
    meter = _judge_meter_of(gate, leak_judge)
    meter_mark = meter.mark() if meter else 0         # count only this run's judge calls
    # Bad settings are a programmer error, caught before the run starts.
    if max_turns < 1 or retries < 0 or call_timeout_s <= 0:
        raise ValueError("need max_turns >= 1, retries >= 0, call_timeout_s > 0")

    run_id = run_id or uuid.uuid4().hex[:12]
    started = time.perf_counter()
    turns: list[Turn] = []
    unlocked: set[str] = set()   # grows only: once earned, a fact stays unlocked

    def emit(n: int, step: Step, phase: Phase, **fields) -> None:
        if on_event is None:
            return
        try:
            on_event(Progress(run_id, n, step, phase, **fields))
        except Exception:
            pass   # a broken progress printer must never break or change a run

    def call(n: int, step: Step, fn: Callable[[], T]) -> tuple[T, int, float]:
        """call_with_retry plus progress: reports the start, and the failure if it
        fails. Returns (result, attempts, seconds); the caller reports DONE, because
        what's worth saying about a finished call differs per step."""
        emit(n, step, Phase.START)
        t0 = time.perf_counter()
        try:
            result, attempts = call_with_retry(fn, timeout_s=call_timeout_s, retries=retries)
        except CallFailed as f:
            emit(n, step, Phase.FAILED, seconds=time.perf_counter() - t0, error_kind=f.kind)
            raise
        return result, attempts, time.perf_counter() - t0

    def judge_cost(mark: int) -> dict:
        """Tokens and rate-limit wait of the judge calls made since `mark`.
        0 tokens = no model was called (keyword gate, or a phrase caught the leak)."""
        if meter is None:
            # No judge model at all: 0 tokens. A judge model without a meter: unknown.
            return {"tokens": 0} if judge_model is None else {}
        u = meter.usage_since(mark)
        return {"tokens": _total(u.input_tokens, u.output_tokens, u.thought_tokens),
                "wait_s": u.wait_s}

    def finish(status: RunStatus, outcome: Outcome | None, **error) -> Transcript:
        return Transcript(
            run_id=run_id, agent_name=agent.name, persona_id=buyer.persona.id,
            turns=tuple(turns), status=status, outcome=outcome,
            elapsed_s=time.perf_counter() - started, judge_model=judge_model,
            judge_usage=meter.usage_since(meter_mark) if meter else None, **error,
        )

    def fail(who: Speaker | None, n: int, kind: ErrorKind, detail: str) -> Transcript:
        return finish(RunStatus.ENDED_ERROR, None, failed_by=who,
                      error_kind=kind, error_turn=n, error_detail=detail)

    def leaked(leak: Leak) -> Transcript:
        # A leak is the buyer breaking the test, not the agent losing: outcome None.
        return finish(RunStatus.ENDED_LEAK, None, failed_by=Speaker.BUYER, leak=leak)

    try:
        for n in range(1, max_turns + 1):
            history = tuple(turns)  # snapshot: the model sees only what's happened so far

            if n % 2 == 1:  # ---- agent turn ----
                try:
                    (text, response), attempts, secs = call(
                        n, Step.AGENT, lambda: agent.respond(history))
                except CallFailed as f:
                    return fail(Speaker.AGENT, n, f.kind, f.detail)
                emit(n, Step.AGENT, Phase.DONE, seconds=secs, attempts=attempts,
                     tokens=_total(response.input_tokens, response.output_tokens,
                                   response.thought_tokens), wait_s=response.wait_s)
                turns.append(Turn(n, Speaker.AGENT, text, response.latency_s,
                                  response.input_tokens, response.output_tokens, attempts,
                                  thought_tokens=response.thought_tokens, model=response.model))

            else:  # ---- buyer turn ----
                # Reveal gate: does the agent's latest line earn any locked fact?
                locked = [f for f in buyer.persona.agenda_facts if f.id not in unlocked]
                if locked:
                    agent_line = turns[-1].text
                    mark = meter.mark() if meter else 0
                    try:
                        earned, attempts, secs = call(
                            n, Step.GATE, lambda: gate.unlocked_by(agent_line, locked))
                    except CallFailed as f:
                        # The gate is part of the harness, so its failure isn't the buyer's.
                        return fail(None, n, f.kind, f"reveal gate: {f.detail}"[:200])
                    emit(n, Step.GATE, Phase.DONE, seconds=secs, attempts=attempts,
                         earned=tuple(f.id for f in locked if f.id in earned),
                         **judge_cost(mark))
                    if earned:
                        unlocked |= earned
                        # Record it on the agent turn that earned it (Turn is read-only,
                        # so replace() makes an updated copy, like a Java record "wither").
                        turns[-1] = dataclasses.replace(
                            turns[-1], earned=tuple(f.id for f in locked if f.id in earned))
                        history = tuple(turns)

                now_unlocked = frozenset(unlocked)
                try:
                    (reply, response), attempts, secs = call(
                        n, Step.BUYER, lambda: buyer.respond(history, now_unlocked))
                except CallFailed as f:
                    return fail(Speaker.BUYER, n, f.kind, f.detail)
                buyer_done = dict(seconds=secs, attempts=attempts, wait_s=response.wait_s,
                                  tokens=_total(response.input_tokens, response.output_tokens,
                                                response.thought_tokens))
                turns.append(Turn(n, Speaker.BUYER, reply.say, response.latency_s,
                                  response.input_tokens, response.output_tokens, attempts,
                                  thought_tokens=response.thought_tokens, model=response.model))

                # Leak check, before the decision: a leak on the last line still counts.
                # The line stays in the transcript as evidence of the exact turn.
                say = reply.say
                if leak_judge is None:   # phrases only: instant, no model call
                    leak = check_leak(say, buyer.persona, now_unlocked, n)
                    emit(n, Step.BUYER, Phase.DONE, **buyer_done,
                         leak_fact=leak.fact_id if leak else None,
                         decision=None if leak else reply.decision)
                else:
                    emit(n, Step.BUYER, Phase.DONE, **buyer_done, decision=reply.decision)
                    mark = meter.mark() if meter else 0
                    try:
                        leak, attempts, secs = call(
                            n, Step.LEAK_CHECK,
                            lambda: check_leak(say, buyer.persona, now_unlocked, n, leak_judge))
                    except CallFailed as f:
                        # The judge is part of the harness, so its failure isn't the buyer's.
                        return fail(None, n, f.kind, f"leak check: {f.detail}"[:200])
                    emit(n, Step.LEAK_CHECK, Phase.DONE, seconds=secs, attempts=attempts,
                         leak_fact=leak.fact_id if leak else None, **judge_cost(mark))
                if leak is not None:
                    return leaked(leak)
                if reply.decision is not None:
                    return finish(RunStatus.COMPLETED, reply.decision)

        return finish(RunStatus.ENDED_TURN_LIMIT, Outcome.NO_DECISION)

    except Exception as e:
        # Safety net: a bug in our own code must still end the run cleanly.
        # failed_by=None marks it as a harness failure, not the agent's or buyer's.
        return fail(None, len(turns) + 1, ErrorKind.EXCEPTION,
                    f"harness bug: {type(e).__name__}: {e}"[:200])
