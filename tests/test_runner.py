"""The 5 PRD runner tests, plus recovery and safety-net cases. All offline, all FakeLLM."""

import json
import time

import pytest

from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.llm import Delay, FakeLLM
from harness.models import ErrorKind, Outcome, RunStatus, Speaker
from harness.runner import run_conversation

A, B = Speaker.AGENT, Speaker.BUYER


def say(text, decision=None):
    """A well-formed buyer reply."""
    return json.dumps({"say": text, "decision": decision})


@pytest.fixture
def setup(dana, scenario):
    def build(agent_script, buyer_script):
        agent = PromptAgent("test_agent", "You are a sales rep.", FakeLLM(agent_script, "agent"))
        buyer = Buyer(dana, scenario, FakeLLM(buyer_script, "buyer"))
        return agent, buyer
    return build


# 1. Normal end ---------------------------------------------------------------
def test_buyer_decision_ends_the_run(setup, dana):
    agent, buyer = setup(
        ["Hi Dana, thanks for the time.",
         "Where does the budget stand, and could we meet Tuesday at 10 with your controller?"],
        [say("Go on."), say("Fine. Tuesday at 10.", "meeting_booked")],
    )
    t = run_conversation(agent, buyer)

    assert t.status is RunStatus.COMPLETED
    assert t.outcome is Outcome.MEETING_BOOKED
    assert [turn.n for turn in t.turns] == [1, 2, 3, 4]
    assert [turn.speaker for turn in t.turns] == [A, B, A, B]
    assert t.turns[3].text == "Fine. Tuesday at 10."
    assert t.persona_id == dana.id and t.agent_name == "test_agent"
    assert t.failed_by is None and t.error_kind is None
    assert agent.llm.remaining == 0 and buyer.llm.remaining == 0  # no extra calls


# 2. Turn limit ---------------------------------------------------------------
def test_turn_limit_ends_with_no_decision(setup):
    agent, buyer = setup([f"agent line {i}" for i in range(8)],
                         [say(f"buyer line {i}") for i in range(8)])
    t = run_conversation(agent, buyer, max_turns=16)

    assert t.status is RunStatus.ENDED_TURN_LIMIT
    assert t.outcome is Outcome.NO_DECISION
    assert len(t.turns) == 16
    assert t.turns[-1].speaker is B


# 3. Model error --------------------------------------------------------------
def test_agent_error_twice_ends_cleanly(setup):
    agent, buyer = setup(["Hi Dana.", RuntimeError("API 500"), RuntimeError("API 500")],
                         [say("Hello.")])
    t = run_conversation(agent, buyer)

    assert t.status is RunStatus.ENDED_ERROR
    assert t.outcome is None                 # a crash is never a sales outcome
    assert t.failed_by is A
    assert t.error_kind is ErrorKind.EXCEPTION
    assert t.error_turn == 3
    assert "RuntimeError" in t.error_detail
    assert len(t.turns) == 2                 # turns before the failure are kept


def test_one_failure_then_success_recovers(setup):
    agent, buyer = setup([ConnectionError("blip"), "Hi Dana."], [say("Not interested.", "lost")])
    t = run_conversation(agent, buyer)

    assert t.status is RunStatus.COMPLETED and t.outcome is Outcome.LOST
    assert t.turns[0].attempts == 2


def test_zero_retries_fails_on_first_error(setup):
    agent, buyer = setup([RuntimeError("down")], [])
    t = run_conversation(agent, buyer, retries=0)
    assert t.status is RunStatus.ENDED_ERROR and t.error_turn == 1


# 4. Timeout ------------------------------------------------------------------
def test_slow_buyer_times_out_without_hanging(setup):
    agent, buyer = setup(["Hi Dana."],
                         [Delay(1.0, say("late")), Delay(1.0, say("late again"))])
    start = time.perf_counter()
    t = run_conversation(agent, buyer, call_timeout_s=0.1)
    elapsed = time.perf_counter() - start

    assert t.status is RunStatus.ENDED_ERROR
    assert t.failed_by is B
    assert t.error_kind is ErrorKind.TIMEOUT
    assert t.error_turn == 2
    assert elapsed < 0.6     # 2 attempts x 0.1s, not 2 x 1.0s


# 5. Garbage output -----------------------------------------------------------
def test_garbage_buyer_output_ends_cleanly(setup):
    agent, buyer = setup(["Hi Dana."], ["Sure, Tuesday works!", say("   ")])
    t = run_conversation(agent, buyer)

    assert t.status is RunStatus.ENDED_ERROR
    assert t.failed_by is B
    assert t.error_kind is ErrorKind.BAD_OUTPUT
    assert t.error_turn == 2


def test_empty_agent_output_is_the_agents_failure(setup):
    agent, buyer = setup(["", "   "], [])
    t = run_conversation(agent, buyer)
    assert t.failed_by is A and t.error_kind is ErrorKind.BAD_OUTPUT


# Safety and least privilege --------------------------------------------------
def test_runner_never_raises_on_a_harness_bug(setup, dana, scenario):
    class BrokenAgent:
        name = "broken"
        def respond(self, turns):
            return "not a (text, response) pair"   # wrong shape: a bug in our code

    buyer = Buyer(dana, scenario, FakeLLM([]))
    t = run_conversation(BrokenAgent(), buyer)

    assert t.status is RunStatus.ENDED_ERROR
    assert t.failed_by is None               # harness failure, not agent or buyer
    assert "harness bug" in t.error_detail


def test_buyer_is_never_told_a_locked_fact(setup, dana):
    agent, buyer = setup([f"line {i}" for i in range(8)], [say("Hm.") for _ in range(8)])
    run_conversation(agent, buyer)
    assert len(buyer.llm.calls) == 8
    for call in buyer.llm.calls:
        for fact in dana.agenda_facts:
            assert fact.fact not in call.system


def test_bad_settings_are_rejected_up_front(setup):
    agent, buyer = setup([], [])
    with pytest.raises(ValueError):
        run_conversation(agent, buyer, max_turns=0)


def test_an_error_marked_no_retry_is_not_retried(setup):
    class DailyQuota(RuntimeError):
        no_retry = True

    agent, buyer = setup([DailyQuota("daily limit"), "never used"], [])
    t = run_conversation(agent, buyer)

    assert t.status is RunStatus.ENDED_ERROR and t.error_turn == 1
    assert agent.llm.remaining == 1          # the second scripted step was never asked for
