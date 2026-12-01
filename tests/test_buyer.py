import json

import pytest

from conftest import make_turns
from harness.buyer import Buyer
from harness.llm import BadOutputError, FakeLLM
from harness.models import Message, Outcome


def test_prompt_keeps_identity_and_cover_lines(dana, scenario):
    prompt = Buyer(dana, scenario, FakeLLM([])).system_prompt()
    for text in (dana.name, dana.role, dana.voice, scenario.buyer_company):
        assert text in prompt
    for fact in dana.agenda_facts:
        assert fact.cover_line in prompt


def test_locked_facts_never_reach_the_prompt(dana, scenario):
    prompt = Buyer(dana, scenario, FakeLLM([])).system_prompt()
    for fact in dana.agenda_facts:
        assert fact.fact not in prompt


def test_only_unlocked_fact_reaches_the_prompt(dana, scenario):
    first, second = dana.agenda_facts
    prompt = Buyer(dana, scenario, FakeLLM([])).system_prompt({first.id})
    assert first.fact in prompt
    assert second.fact not in prompt


def test_buyer_sees_agent_lines_as_user(dana, scenario):
    llm = FakeLLM(['{"say": "Budget\'s under review.", "decision": null}'])
    Buyer(dana, scenario, llm).respond(make_turns("Hi Dana, what's your budget?"))
    assert llm.calls[0].messages == (Message("user", "Hi Dana, what's your budget?"),)


@pytest.mark.parametrize("decision", [None, "meeting_booked", "follow_up", "lost"])
def test_valid_replies_parse(dana, scenario, decision):
    text = json.dumps({"say": "  Fine.  ", "decision": decision})
    reply = Buyer(dana, scenario, FakeLLM([])).parse(text)
    assert reply.say == "Fine."
    assert reply.decision == (Outcome(decision) if decision else None)


def test_code_fenced_json_is_accepted(dana, scenario):
    reply = Buyer(dana, scenario, FakeLLM([])).parse(
        '```json\n{"say": "Okay.", "decision": "lost"}\n```')
    assert reply.decision is Outcome.LOST


@pytest.mark.parametrize("text, reason", [
    ("Sure, let's meet Tuesday.", "not JSON"),
    ('["say", "hi"]', "JSON object"),
    ('{"decision": null}', "no 'say'"),
    ('{"say": "   ", "decision": null}', "no 'say'"),
    ('{"say": "ok", "decision": "maybe"}', "unknown decision"),
    ('{"say": "ok", "decision": "no_decision"}', "can't decide"),
    (json.dumps({"say": "x" * 1201, "decision": None}), "max 1200"),
])
def test_unusable_replies_are_rejected(dana, scenario, text, reason):
    with pytest.raises(BadOutputError, match=reason):
        Buyer(dana, scenario, FakeLLM([])).parse(text)


# ---- stage 17: behavior before a fact unlocks, and the meeting rule ---------

def test_every_fact_has_a_behavior_that_holds_no_secret():
    from harness.personas import load_personas
    from harness.textmatch import contains_phrase
    for persona in load_personas().values():
        phrases = [ph for f in persona.agenda_facts for ph in f.leak_phrases]
        for fact in persona.agenda_facts:
            assert fact.behavior, f"{persona.id}/{fact.id} has no behavior"
            assert not any(contains_phrase(fact.behavior, ph) for ph in phrases)


def test_behavior_is_in_the_prompt_even_while_the_fact_is_locked(dana, scenario):
    prompt = Buyer(dana, scenario, FakeLLM([])).system_prompt()
    for fact in dana.agenda_facts:
        assert fact.behavior in prompt       # how to act: always there
        assert fact.fact not in prompt       # the secret: still not there


def test_prompt_forbids_a_meeting_until_the_required_fact_is_earned(dana, scenario):
    buyer = Buyer(dana, scenario, FakeLLM([]))
    assert dana.meeting_requires == ("budget_frozen_q3",)
    assert "NOT ready to agree to a meeting" in buyer.system_prompt()
    assert "NOT ready to agree to a meeting" not in buyer.system_prompt({"budget_frozen_q3"})


def test_a_meeting_before_the_required_fact_is_refused(dana, scenario):
    buyer = Buyer(dana, scenario, FakeLLM([]))
    booked = '{"say": "Fine. Tuesday at 2.", "decision": "meeting_booked"}'
    with pytest.raises(BadOutputError, match="before budget_frozen_q3 was earned") as e:
        buyer.parse(booked, unlocked_fact_ids=set())
    assert "Tuesday" not in str(e.value)     # the reason names ids, never the buyer's words
    assert buyer.parse(booked, {"budget_frozen_q3"}).decision.value == "meeting_booked"
    assert buyer.parse('{"say": "Send it over.", "decision": "follow_up"}', set()).decision


def test_a_buyer_who_books_too_early_twice_ends_the_run_as_a_buyer_failure(dana, scenario):
    from harness.agents import PromptAgent
    from harness.models import ErrorKind, RunStatus, Speaker
    from harness.runner import run_conversation
    booked = '{"say": "Fine. Tuesday at 2.", "decision": "meeting_booked"}'
    agent = PromptAgent("a", "rep", FakeLLM(["Hi Dana. Free Tuesday at 2 for a demo?"]))
    t = run_conversation(agent, Buyer(dana, scenario, FakeLLM([booked, booked])))

    assert t.status is RunStatus.ENDED_ERROR and t.outcome is None
    assert (t.failed_by, t.error_kind, t.error_turn) == (Speaker.BUYER, ErrorKind.BAD_OUTPUT, 2)


def test_meeting_requires_must_name_real_facts(tmp_path):
    from harness.personas import PersonaError, load_persona
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: x\nname: X\nrole: CFO\nvoice: v\nmeeting_requires: [nope]\nagenda_facts:\n"
                   "  - {id: f1, fact: s, cover_line: c, unlock_hint: h, unlock_keywords: [k], leak_phrases: [s]}\n")
    with pytest.raises(PersonaError, match="meeting_requires"):
        load_persona(bad)


def test_a_behavior_that_gives_the_secret_away_is_rejected(tmp_path):
    from harness.personas import PersonaError, load_persona
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: x\nname: X\nrole: CFO\nvoice: v\nagenda_facts:\n"
                   "  - {id: f1, fact: budget frozen, cover_line: c, behavior: act frozen, "
                   "unlock_hint: h, unlock_keywords: [k], leak_phrases: [frozen]}\n")
    with pytest.raises(PersonaError, match="behavior"):
        load_persona(bad)
