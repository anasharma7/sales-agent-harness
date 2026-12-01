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


# ---- stage 18: the agent is told what's true about the product --------------

def test_agent_prompt_lists_the_product_facts_and_forbids_inventing(scenario):
    from harness.agents import AGENT_KINDS, make_agent
    from harness.llm import FakeLLM
    assert len(scenario.product_facts) >= 3
    for kind in AGENT_KINDS:
        prompt = make_agent(kind, scenario, FakeLLM([]), buyer_name="Dana Reyes",
                            buyer_role="CFO").system_prompt
        for fact in scenario.product_facts:
            assert fact in prompt
        assert "Never state a number, price, timeline, customer or guarantee" in prompt


def test_both_agents_get_the_same_facts(scenario):
    # The two agents must differ only in approach, or the comparison isn't fair.
    from harness.agents import PROMPTS, _SHARED
    assert all(p.startswith(_SHARED) for p in PROMPTS.values())
