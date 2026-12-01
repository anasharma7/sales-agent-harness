"""Agents under test. An agent turns the conversation so far into its next line.

The agent sees only public facts about the buyer (name, role, company), never
the persona's hidden facts and never the scoring rubric.
"""

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from harness.llm import BadOutputError, LLMClient, history_for
from harness.models import LLMResponse, Message, Speaker, Turn
from harness.personas import Scenario

# PRD: turn length is capped. Also stops an agent stuffing a turn to game the scorer.
MAX_AGENT_CHARS = 1200

# Real chat APIs need the first message to come from 'user'; the agent opens the
# call, so we give it a neutral cue.
KICKOFF = "(The call has connected. Open the conversation.)"

_SHARED = """You are a sales rep for {product}. {product_pitch}
You're on a scheduled call with {buyer_name}, {buyer_role} at {buyer_company}.
Reply with only the words you say out loud. Keep each reply under 80 words.
These are the only facts you have about {product}:
{product_facts}
Never state a number, price, timeline, customer or guarantee that isn't in that list.
If you're asked for one you don't have, say you'll confirm it in writing."""

PROMPTS = {
    "pitch_first": _SHARED + """
Lead with {product}'s features and benefits. Ask for a meeting early in the call.""",
    "discovery_first": _SHARED + """
Start with open questions about their current process, what isn't working, budget,
timing, and who else is involved in the decision. Ask one or two questions at a time.
Summarize what you heard, tailor your pitch to it, then propose a specific next step
(date, people, purpose).""",
}
AGENT_KINDS = tuple(PROMPTS)


@runtime_checkable
class Agent(Protocol):
    name: str

    def respond(self, turns: Sequence[Turn]) -> tuple[str, LLMResponse]: ...


class PromptAgent:
    """An agent defined by a system prompt plus a model."""

    def __init__(self, name: str, system_prompt: str, llm: LLMClient,
                 max_chars: int = MAX_AGENT_CHARS):
        self.name = name
        self.system_prompt = system_prompt
        self.llm = llm
        self.max_chars = max_chars

    def respond(self, turns: Sequence[Turn]) -> tuple[str, LLMResponse]:
        messages = history_for(turns, Speaker.AGENT) or [Message("user", KICKOFF)]
        response = self.llm.complete(self.system_prompt, messages)
        text = response.text.strip()
        if not text:
            raise BadOutputError("agent reply is empty")
        if len(text) > self.max_chars:
            raise BadOutputError(f"agent reply is {len(text)} chars (max {self.max_chars})")
        return text, response


def make_agent(kind: str, scenario: Scenario, llm: LLMClient, *,
               buyer_name: str, buyer_role: str) -> PromptAgent:
    """Build one of the two PRD agents. Takes only public buyer fields, not a Persona."""
    if kind not in PROMPTS:
        raise ValueError(f"unknown agent {kind!r}; choose from {AGENT_KINDS}")
    prompt = PROMPTS[kind].format(
        product=scenario.product,
        product_pitch=scenario.product_pitch,
        product_facts="\n".join(f"- {f}" for f in scenario.product_facts),
        buyer_company=scenario.buyer_company,
        buyer_name=buyer_name,
        buyer_role=buyer_role,
    )
    return PromptAgent(name=kind, system_prompt=prompt, llm=llm)
