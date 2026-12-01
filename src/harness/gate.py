"""Reveal gate: did the agent's latest line earn any locked fact?

Runs before each buyer turn. Code keeps the set of unlocked fact ids; the
buyer's prompt gets a fact's real text only after its id is in that set
(buyer.py), and the leak check flags only facts still locked (leak.py).

The gate decides topic only: did the agent ask about this area? Question
quality (open vs. yes/no) is the scorer's job, not the gate's.

Two gates, same interface:
- KeywordGate (default, offline): one of the line's QUESTIONS must name one
  of the fact's unlock_keywords. Deterministic; used in fake mode and tests.
- LLMRevealGate (real runs): one model call reads the line against each
  locked fact's unlock_hint. It sees ids and hints only, never the secret.
"""

import re
from collections.abc import Sequence
from typing import Protocol

from harness.llm import LLMClient, parse_json_ids
from harness.models import Message
from harness.personas import AgendaFact
from harness.textmatch import contains_phrase


class RevealGate(Protocol):
    """Anything that can say which locked facts an agent line earns."""

    def unlocked_by(self, agent_line: str, locked: Sequence[AgendaFact]) -> set[str]: ...


_SENTENCE = re.compile(r"[^.!?]+[.!?]*")


def questions_in(line: str) -> list[str]:
    """The sentences of a line that end with a question mark."""
    return [s.strip() for s in _SENTENCE.findall(line) if s.strip().endswith("?")]


class KeywordGate:
    """Earned = a question in the line names one of the fact's unlock keywords.

    The keyword has to be inside the question itself. A pitch that mentions
    "ROI" and then asks for a demo slot earns nothing (seen in the first live
    run, Dec 1). Still easy to game with a list of topic questions, which is
    why the LLM gate exists and the scorer judges question quality.
    """

    def unlocked_by(self, agent_line: str, locked: Sequence[AgendaFact]) -> set[str]:
        questions = questions_in(agent_line)
        return {f.id for f in locked
                if any(contains_phrase(q, kw) for q in questions for kw in f.unlock_keywords)}


class LLMRevealGate:
    """Asks a model which locked facts the agent's line earns, in one call per buyer turn."""

    def __init__(self, llm: LLMClient):
        self.llm = llm

    def system_prompt(self, locked: Sequence[AgendaFact]) -> str:
        rules = "\n".join(f"- {f.id}: {f.unlock_hint}" for f in locked)
        return f"""You referee a simulated sales call. A buyer has private facts.
Each fact is earned only when the sales rep's latest line meets its rule:
{rules}

Read the rep's latest line. List the id of every fact whose rule it meets.
The rep must actually ask about the area; mentioning a topic in a pitch,
without asking, does not count.

Reply with JSON only: {{"unlocked": ["<fact id>", ...]}} (an empty list if none)."""

    def unlocked_by(self, agent_line: str, locked: Sequence[AgendaFact]) -> set[str]:
        response = self.llm.complete(self.system_prompt(locked),
                                     [Message("user", f"Rep's latest line: {agent_line}")])
        return self.parse(response.text, {f.id for f in locked})

    @staticmethod
    def parse(text: str, allowed_ids: set[str]) -> set[str]:
        return parse_json_ids(text, "unlocked", allowed_ids, "reveal gate")
