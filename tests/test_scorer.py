"""The scorer: one judge call per conversation, every score checked. All offline."""

import json

import pytest

from conftest import make_turns
from harness.llm import BadOutputError, FakeLLM
from harness.models import Outcome, RunStatus, Transcript
from harness.scorer import SKILL_IDS, SKILLS, Scorer, apply_caps, is_scorable

LINES = ["Hi Dana. How do invoices work today?", "By hand.",
         "Where does the budget stand?", "It's frozen until Q3.",
         "Could we meet Tuesday at 10?", "Send details first."]


def transcript(outcome=Outcome.FOLLOW_UP, earned=("budget_frozen_q3",), status=RunStatus.COMPLETED):
    import dataclasses
    turns = make_turns(*LINES)
    turns[2] = dataclasses.replace(turns[2], earned=tuple(earned))
    return Transcript(run_id="run1", agent_name="discovery_first", persona_id="dana_reyes_cfo",
                      turns=tuple(turns), status=status, outcome=outcome, elapsed_s=1.0)


def reply(**overrides):
    scores = {s: {"skill": s, "score": 2, "evidence_turns": [3], "reason": "Because."}
              for s in SKILL_IDS}
    for skill, change in overrides.items():
        scores[skill] = {**scores[skill], **change}
    return json.dumps({"scores": list(scores.values())})


TURNS = {1, 2, 3, 4, 5, 6}


# ---- what the judge is told -------------------------------------------------

def test_the_judge_gets_the_rubric_the_product_facts_and_numbered_turns(dana, scenario):
    llm = FakeLLM([reply()])
    Scorer(llm, scenario).score(transcript(), dana)
    system, messages = llm.calls[0].system, llm.calls[0].messages
    for skill in SKILLS:
        assert skill.id in system and all(anchor in system for anchor in skill.anchors)
    for fact in scenario.product_facts:
        assert fact in system
    user = messages[0].content
    assert "Turn 3 - Agent: Where does the budget stand?" in user
    assert "Hidden fact 'budget_frozen_q3': earned on turn 3." in user
    assert "Hidden fact 'payback_under_6mo': never earned." in user
    assert "final decision: follow_up" in user


def test_the_judge_is_told_what_the_product_does_so_repeating_the_pitch_is_not_invented(scenario):
    # v2 marked agents down for "reads invoices, matches POs...": true, but the judge wasn't told.
    system = Scorer(FakeLLM([]), scenario).system_prompt()
    assert scenario.product_pitch in system
    assert "the rep may say any of this" in system


def test_the_judge_is_told_not_to_score_an_objection_the_rep_had_no_turn_to_answer(scenario):
    system = Scorer(FakeLLM([]), scenario).system_prompt()
    assert "Do not count an\n  objection in that final buyer line" in system
    assert "if a skill was absent, cite the turn where it should have happened" in system


def test_the_agent_prompt_never_contains_the_rubric(scenario):
    from harness.agents import AGENT_KINDS, make_agent
    for kind in AGENT_KINDS:
        prompt = make_agent(kind, scenario, FakeLLM([]), buyer_name="Dana Reyes",
                            buyer_role="CFO").system_prompt
        assert not any(anchor in prompt for skill in SKILLS for anchor in skill.anchors)


# ---- a good reply -----------------------------------------------------------

def test_a_valid_reply_gives_one_score_per_skill_in_rubric_order(dana, scenario):
    scores, response = Scorer(FakeLLM([reply()]), scenario).score(transcript(), dana)
    assert [s.skill for s in scores] == list(SKILL_IDS)
    assert all(s.score == 2 and s.evidence_turns == (3,) for s in scores)
    assert response.text


def test_json_in_a_code_fence_is_accepted():
    assert len(Scorer.parse(f"```json\n{reply()}\n```", TURNS)) == len(SKILL_IDS)


# ---- replies that can't be trusted ------------------------------------------

@pytest.mark.parametrize("bad, why", [
    ("not json", "not JSON"),
    ('{"nope": []}', "'scores' list"),
    (reply(discovery={"score": 4}), "0-3"),
    (reply(discovery={"score": True}), "0-3"),
    (reply(discovery={"score": 2.5}), "0-3"),
    (reply(discovery={"evidence_turns": []}), "cite at least one turn"),
    (reply(discovery={"evidence_turns": [99]}), r"don't exist \[99\]"),
    (reply(discovery={"reason": " "}), "needs a reason"),
    (reply(discovery={"skill": "charisma"}), "unknown skill"),
])
def test_a_bad_reply_is_rejected(bad, why):
    with pytest.raises(BadOutputError, match=why):
        Scorer.parse(bad, TURNS)


def test_a_missing_skill_is_rejected():
    partial = json.dumps({"scores": json.loads(reply())["scores"][:-1]})
    with pytest.raises(BadOutputError, match="missing skills"):
        Scorer.parse(partial, TURNS)


def test_a_skill_scored_twice_is_rejected():
    doubled = json.loads(reply())
    doubled["scores"].append(doubled["scores"][0])
    with pytest.raises(BadOutputError, match="scored twice"):
        Scorer.parse(json.dumps(doubled), TURNS)


# ---- code overrules the judge where the record is clear ---------------------

def test_discovery_is_capped_by_what_the_gate_recorded(dana):
    top = Scorer.parse(reply(discovery={"score": 3}), TURNS)
    none_earned = apply_caps(top, transcript(earned=()), dana)
    one_earned = apply_caps(top, transcript(earned=("budget_frozen_q3",)), dana)
    all_earned = apply_caps(top, transcript(earned=("budget_frozen_q3", "payback_under_6mo")), dana)
    assert [s[0].score for s in (none_earned, one_earned, all_earned)] == [1, 2, 3]
    assert "capped: the gate recorded 0 of 2" in none_earned[0].rationale


def test_next_step_3_needs_the_buyer_to_have_agreed(dana):
    top = Scorer.parse(reply(next_step={"score": 3}), TURNS)
    by_skill = lambda scores: {s.skill: s.score for s in scores}   # noqa: E731
    assert by_skill(apply_caps(top, transcript(Outcome.FOLLOW_UP), dana))["next_step"] == 2
    assert by_skill(apply_caps(top, transcript(Outcome.MEETING_BOOKED), dana))["next_step"] == 3


def test_caps_never_raise_a_score(dana):
    low = Scorer.parse(reply(discovery={"score": 0}), TURNS)
    full = transcript(Outcome.MEETING_BOOKED, earned=("budget_frozen_q3", "payback_under_6mo"))
    assert apply_caps(low, full, dana)[0].score == 0


# ---- what gets scored -------------------------------------------------------

def test_errored_and_leaked_runs_are_not_scored(dana, scenario):
    for status in (RunStatus.ENDED_ERROR, RunStatus.ENDED_LEAK):
        t = transcript(outcome=None, status=status)
        assert not is_scorable(t)
        with pytest.raises(ValueError, match="excluded from scoring"):
            Scorer(FakeLLM([]), scenario).score(t, dana)
    assert is_scorable(transcript(Outcome.NO_DECISION, status=RunStatus.ENDED_TURN_LIMIT))
