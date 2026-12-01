"""Reveal gate: KeywordGate, LLMRevealGate and how the runner uses them. All offline."""

import json

import pytest

from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.gate import KeywordGate, LLMRevealGate
from harness.llm import BadOutputError, FakeLLM
from harness.models import ErrorKind, RunStatus
from harness.runner import run_conversation

FROZEN = "budget_frozen_q3"
PAYBACK = "payback_under_6mo"


def say(text, decision=None):
    return json.dumps({"say": text, "decision": decision})


def gate_says(*replies):
    return LLMRevealGate(FakeLLM([json.dumps({"unlocked": list(r)}) for r in replies], "gate"))


# ---- KeywordGate -------------------------------------------------------------
def test_question_naming_the_topic_earns_the_fact(dana):
    assert KeywordGate().unlocked_by("What does the budget picture look like?",
                                     dana.agenda_facts) == {FROZEN}


def test_statement_without_a_question_earns_nothing(dana):
    assert KeywordGate().unlocked_by("Our budget model is great.", dana.agenda_facts) == set()


def test_question_on_another_topic_earns_nothing(dana):
    assert KeywordGate().unlocked_by("How do invoices flow today?", dana.agenda_facts) == set()


def test_one_question_can_earn_two_facts(dana):
    line = "What would this need to prove for you to fund it?"   # 'prove' and 'fund'
    assert KeywordGate().unlocked_by(line, dana.agenda_facts) == {FROZEN, PAYBACK}


def test_only_locked_facts_are_considered(dana):
    frozen, payback = dana.agenda_facts
    assert KeywordGate().unlocked_by("What's the budget?", [payback]) == set()


# ---- LLMRevealGate -----------------------------------------------------------
def test_llm_gate_sees_hints_not_secrets(dana):
    gate = gate_says([FROZEN])
    assert gate.unlocked_by("What's the budget situation?", dana.agenda_facts) == {FROZEN}
    prompt = gate.llm.calls[0].system
    for fact in dana.agenda_facts:
        assert fact.unlock_hint in prompt
        assert fact.fact not in prompt        # least privilege: the referee never sees the secret


@pytest.mark.parametrize("reply, problem", [
    ("nope", "not JSON"),
    ('{"unlocked": "budget_frozen_q3"}', "list of ids"),
    ('{"unlocked": ["made_up"]}', "unknown fact ids"),
])
def test_bad_llm_gate_output_is_rejected(reply, problem):
    with pytest.raises(BadOutputError, match=problem):
        LLMRevealGate.parse(reply, {FROZEN, PAYBACK})


# ---- runner integration ------------------------------------------------------
@pytest.fixture
def run(dana, scenario):
    def go(agent_script, buyer_script, **kwargs):
        agent = PromptAgent("test_agent", "You are a sales rep.", FakeLLM(agent_script, "agent"))
        buyer = Buyer(dana, scenario, FakeLLM(buyer_script, "buyer"))
        return run_conversation(agent, buyer, **kwargs), agent, buyer
    return go


def test_earned_fact_reaches_the_buyer_prompt_and_is_recorded(run, dana):
    frozen = dana.agenda_facts[0]
    t, _, buyer = run(["How do invoices flow?", "What's the budget picture?"],
                      [say("By hand."), say("Frozen until Q3.", "follow_up")])

    first_prompt, second_prompt = (c.system for c in buyer.llm.calls)
    assert frozen.fact not in first_prompt          # turn 2: not earned yet
    assert frozen.fact in second_prompt             # turn 4: earned on turn 3
    assert t.turns[2].earned == (FROZEN,)
    assert t.earned_facts() == {FROZEN: 3}


def test_earned_reveal_is_not_a_leak(run):
    t, _, _ = run(["What's the budget picture?"], [say("Frozen until Q3.", "follow_up")])
    assert t.status is RunStatus.COMPLETED and t.leak is None


def test_an_earned_fact_stays_unlocked(run, dana):
    frozen = dana.agenda_facts[0]
    t, _, buyer = run(["What's the budget?", "Anything else?", "OK, next steps?"],
                      [say("Frozen."), say("Still frozen."), say("Talk later.", "follow_up")])
    assert all(frozen.fact in c.system for c in buyer.llm.calls)
    assert t.earned_facts() == {FROZEN: 1}


def test_gate_is_not_called_once_everything_is_unlocked(run):
    gate = gate_says([FROZEN, PAYBACK])             # only one reply scripted
    t, _, _ = run(["Budget, and how will you judge ROI?", "Anything else?"],
                  [say("Frozen, and payback under six months."), say("No.", "lost")],
                  gate=gate)
    assert t.status is RunStatus.COMPLETED
    assert len(gate.llm.calls) == 1


def test_llm_gate_failing_twice_ends_cleanly_as_a_harness_error(run):
    broken = LLMRevealGate(FakeLLM(["garbage", "more garbage"], "gate"))
    t, _, buyer = run(["Hi Dana."], [], gate=broken)

    assert t.status is RunStatus.ENDED_ERROR
    assert t.failed_by is None and t.error_kind is ErrorKind.BAD_OUTPUT
    assert t.error_turn == 2 and t.error_detail.startswith("reveal gate:")
    assert buyer.llm.calls == []                    # the buyer never answered


# ---- stage 16: the keyword must be inside the question ----------------------

def _dana_facts():
    from harness.personas import load_personas
    return load_personas()["dana_reyes_cfo"].agenda_facts


def test_a_pitch_that_names_a_keyword_then_asks_something_else_earns_nothing():
    # The shape of turn 5 in the first live run: "ROI" in a statement, a demo ask as the question.
    line = ("Ledgerline automates data capture and exception routing. I'd love to show you "
            "the ROI and how fast we implement. Are you free next Tuesday at 2 PM for a demo?")
    assert KeywordGate().unlocked_by(line, _dana_facts()) == set()


def test_a_question_that_names_the_keyword_still_earns_the_fact():
    line = "That helps. What ROI or payback would you need to see to approve this?"
    assert "payback_under_6mo" in KeywordGate().unlocked_by(line, _dana_facts())


def test_only_the_question_sentences_count():
    from harness.gate import questions_in
    assert questions_in("Budget matters. Who signs off? We move fast! And the timeline?") == \
        ["Who signs off?", "And the timeline?"]
    assert questions_in("No question here.") == []


# ---- real lines from suite real-dec01b (Dec 1) that the gate used to miss ----

@pytest.mark.parametrize("line", [
    "How does your team currently handle incoming supplier invoices, and what part of that "
    "process is causing the biggest headache right now?",
    "What specific parts of that process are causing the biggest bottlenecks right now?",
    "With four people doing that manually, where do things usually get bogged down?",
    "What part of that process is taking up the most time right now?",
])
def test_real_questions_about_what_bothers_marcus_earn_his_fact(marcus, line):
    assert KeywordGate().unlocked_by(line, marcus.agenda_facts) == {"unhappy_exceptions"}


def test_asking_how_marcus_handles_invoices_does_not_earn_the_competitor_fact(marcus):
    line = "How is your team currently handling incoming supplier invoices?"
    assert KeywordGate().unlocked_by(line, marcus.agenda_facts) == set()
