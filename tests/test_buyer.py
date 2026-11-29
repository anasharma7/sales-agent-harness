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
