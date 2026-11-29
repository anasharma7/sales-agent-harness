import pytest

from conftest import make_turns
from harness.agents import AGENT_KINDS, KICKOFF, Agent, PromptAgent, make_agent
from harness.llm import BadOutputError, FakeLLM
from harness.models import Message


def build(kind, scenario, llm):
    return make_agent(kind, scenario, llm, buyer_name="Dana Reyes", buyer_role="CFO")


def test_two_prd_agents_exist_with_different_prompts(scenario):
    assert AGENT_KINDS == ("pitch_first", "discovery_first")
    a, b = (build(k, scenario, FakeLLM([])) for k in AGENT_KINDS)
    assert isinstance(a, Agent) and isinstance(b, Agent)
    assert a.system_prompt != b.system_prompt
    for agent in (a, b):
        assert "Ledgerline" in agent.system_prompt
        assert "Dana Reyes" in agent.system_prompt


def test_agent_never_sees_hidden_facts(scenario, dana):
    for kind in AGENT_KINDS:
        prompt = build(kind, scenario, FakeLLM([])).system_prompt
        for fact in dana.agenda_facts:
            assert fact.fact not in prompt
            assert fact.cover_line not in prompt


def test_unknown_agent_kind_is_rejected(scenario):
    with pytest.raises(ValueError, match="unknown agent"):
        build("closer_bot", scenario, FakeLLM([]))


def test_first_turn_gets_kickoff_cue(scenario):
    llm = FakeLLM(["Hi Dana, thanks for making time."])
    text, response = build("discovery_first", scenario, llm).respond([])
    assert text == "Hi Dana, thanks for making time."
    assert llm.calls[0].messages == (Message("user", KICKOFF),)


def test_agent_sees_its_own_lines_as_assistant(scenario):
    llm = FakeLLM(["What's your timeline?"])
    build("discovery_first", scenario, llm).respond(make_turns("Hi Dana.", "Budget's under review."))
    assert llm.calls[0].messages == (
        Message("assistant", "Hi Dana."),
        Message("user", "Budget's under review."),
    )


@pytest.mark.parametrize("reply, reason", [("", "empty"), ("   \n", "empty"), ("x" * 1201, "max 1200")])
def test_unusable_agent_replies_are_rejected(reply, reason):
    agent = PromptAgent("test", "sys", FakeLLM([reply]))
    with pytest.raises(BadOutputError, match=reason):
        agent.respond([])
