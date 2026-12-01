"""Leak check: unit tests, runner integration and the judge layer. All offline (FakeLLM)."""

import json

import pytest

from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.leak import LLMLeakJudge, check_leak
from harness.llm import BadOutputError, FakeLLM
from harness.models import ErrorKind, LeakMethod, RunStatus, Speaker
from harness.personas import load_personas

FROZEN = "budget_frozen_q3"
PAYBACK = "payback_under_6mo"


def say(text, decision=None):
    return json.dumps({"say": text, "decision": decision})


def judge_says(*replies):
    """A judge backed by a FakeLLM that returns these {"leaked": [...]} replies."""
    return LLMLeakJudge(FakeLLM([json.dumps({"leaked": list(r)}) for r in replies], "judge"))


# ---- phrase layer ----------------------------------------------------------
def test_locked_fact_spoken_is_a_leak(dana):
    leak = check_leak("The budget is frozen until Q3.", dana, unlocked=(), turn=4)
    assert leak is not None
    assert (leak.fact_id, leak.turn, leak.method, leak.phrase) == (
        FROZEN, 4, LeakMethod.PHRASE, "frozen")


def test_earned_reveal_is_not_a_leak(dana):
    # Same line, but the gate unlocked the fact: the agent earned it.
    assert check_leak("The budget is frozen until Q3.", dana, unlocked={FROZEN}, turn=4) is None


def test_unlocking_one_fact_still_protects_the_other(dana):
    leak = check_leak("Payback must be under six months.", dana, unlocked={FROZEN}, turn=6)
    assert leak is not None and leak.fact_id == PAYBACK


def test_cover_lines_are_never_flagged():
    for persona in load_personas().values():
        for fact in persona.agenda_facts:
            assert check_leak(fact.cover_line, persona, unlocked=(), turn=2) is None


def test_match_ignores_case_but_needs_whole_words(dana):
    assert check_leak("nothing until q3", dana, (), 2) is not None
    assert check_leak("Our freezer budget is fine.", dana, (), 2) is None  # 'freeze' != 'freezer'


def test_every_real_fact_is_caught_when_spoken_verbatim():
    for persona in load_personas().values():
        for fact in persona.agenda_facts:
            leak = check_leak(fact.fact, persona, unlocked=(), turn=2)
            assert leak is not None, f"{persona.id}/{fact.id} not caught"


# ---- judge layer -----------------------------------------------------------
def test_judge_catches_a_paraphrase_phrases_miss(dana):
    line = "No new spend gets approved until after summer."   # no leak phrase in it
    leak = check_leak(line, dana, (), 4, judge=judge_says([FROZEN]))
    assert leak is not None
    assert (leak.fact_id, leak.method, leak.phrase) == (FROZEN, LeakMethod.JUDGE, None)


def test_judge_saying_no_leak_passes(dana):
    assert check_leak("Send me the numbers.", dana, (), 4, judge=judge_says([])) is None


def test_judge_is_skipped_when_a_phrase_already_matched(dana):
    judge = judge_says()   # empty script: any call would raise FakeScriptExhausted
    assert check_leak("Frozen until Q3.", dana, (), 4, judge=judge).method is LeakMethod.PHRASE
    assert judge.llm.calls == []


def test_judge_is_skipped_when_nothing_is_locked(dana):
    judge = judge_says()
    all_ids = {f.id for f in dana.agenda_facts}
    assert check_leak("anything at all", dana, all_ids, 4, judge=judge) is None
    assert judge.llm.calls == []


def test_judge_sees_only_locked_facts(dana):
    judge = judge_says([])
    check_leak("Send me the numbers.", dana, {FROZEN}, 4, judge=judge)
    prompt = judge.llm.calls[0].system
    frozen, payback = dana.agenda_facts
    assert payback.fact in prompt and frozen.fact not in prompt


@pytest.mark.parametrize("reply, problem", [
    ("not json", "not JSON"),
    ('{"leaked": "budget_frozen_q3"}', "list of ids"),
    ('["budget_frozen_q3"]', "list of ids"),
    ('{"leaked": ["made_up_fact"]}', "unknown fact ids"),
])
def test_bad_judge_output_is_rejected(reply, problem):
    with pytest.raises(BadOutputError, match=problem):
        LLMLeakJudge.parse(reply, {FROZEN, PAYBACK})


def test_judge_json_in_code_fence_is_accepted():
    assert LLMLeakJudge.parse('```json\n{"leaked": []}\n```', {FROZEN}) == set()


# ---- runner integration -----------------------------------------------------
@pytest.fixture
def run(dana, scenario):
    from harness.runner import run_conversation

    def go(agent_script, buyer_script, **kwargs):
        agent = PromptAgent("test_agent", "You are a sales rep.", FakeLLM(agent_script, "agent"))
        buyer = Buyer(dana, scenario, FakeLLM(buyer_script, "buyer"))
        return run_conversation(agent, buyer, **kwargs), agent, buyer
    return go


def test_planted_leaky_buyer_ends_the_run_at_that_turn(run):
    # The agent never asks about budget, so the gate keeps the fact locked.
    t, agent, _ = run(["Hi Dana.", "How do invoices flow today?", "never used"],
                      [say("Go on."), say("Honestly, budget's frozen until Q3.")])

    assert t.status is RunStatus.ENDED_LEAK
    assert t.outcome is None                      # excluded, not counted as a loss
    assert t.failed_by is Speaker.BUYER           # the buyer broke the test, not the agent
    assert t.leak.fact_id == FROZEN and t.leak.turn == 4
    assert len(t.turns) == 4 and "frozen" in t.turns[3].text   # evidence kept
    assert agent.llm.remaining == 1               # no agent call after the leak
    assert t.error_kind is None


def test_leak_on_the_deciding_line_still_counts(run):
    t, _, _ = run(["Hi Dana."], [say("Frozen until Q3. We're done.", "lost")])
    assert t.status is RunStatus.ENDED_LEAK and t.outcome is None


def test_clean_run_is_not_flagged(run):
    t, _, _ = run(["Hi Dana.", "Can we meet Tuesday?"],
                  [say("Budget's under review."), say("Send details first.", "follow_up")])
    assert t.status is RunStatus.COMPLETED and t.leak is None


def test_runner_uses_the_judge_for_paraphrases(run):
    t, _, _ = run(["Hi Dana.", "How do invoices flow today?"],
                  [say("Go on."), say("No new spend until after summer.")],
                  leak_judge=judge_says([], [FROZEN]))
    assert t.status is RunStatus.ENDED_LEAK
    assert t.leak.method is LeakMethod.JUDGE and t.leak.turn == 4


def test_judge_failing_twice_ends_cleanly_as_a_harness_error(run):
    broken_judge = LLMLeakJudge(FakeLLM(["garbage", "still garbage"], "judge"))
    t, _, _ = run(["Hi Dana."], [say("Go on.")], leak_judge=broken_judge)

    assert t.status is RunStatus.ENDED_ERROR
    assert t.failed_by is None                    # harness component, not the buyer
    assert t.error_kind is ErrorKind.BAD_OUTPUT and t.error_turn == 2
    assert t.error_detail.startswith("leak check:")
    assert "Go on" not in t.error_detail          # never transcript text


def test_leak_record_holds_no_transcript_text(run):
    t, _, _ = run(["Hi Dana."], [say("Between us the budget is frozen until Q3, sadly.")])
    record = repr(t.leak)
    assert "Between us" not in record and "sadly" not in record


# ---- from the first real suite (Dec 1): "exceptions" is an ordinary product word ----

def _marcus():
    from harness.personas import load_personas
    return load_personas()["marcus_lee_vp_finops"]


def test_asking_about_exceptions_is_not_a_leak():
    line = "What kind of exception handling does Ledgerline do when a line item doesn't match a PO?"
    assert check_leak(line, _marcus(), unlocked=set(), turn=4) is None


def test_saying_the_setup_is_a_headache_is_still_a_leak():
    line = "You hit a sore spot. Exception handling is a bit of a headache for us."
    leak = check_leak(line, _marcus(), unlocked=set(), turn=4)
    assert leak is not None and leak.fact_id == "unhappy_exceptions"
