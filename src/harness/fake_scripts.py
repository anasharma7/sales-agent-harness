"""Hand-written FAKE conversations, one per buyer, for `harness run --fake`.

They exercise the real runner, reveal gate (KeywordGate), buyer parsing, leak
check and agent checks with no model. A buyer reveals a fact only on the turn
right after the agent's question earned it, so every reveal is an earned one.
The script is fixed, so the chosen agent doesn't change the lines: this shows
the plumbing, not agent quality.

--leaky swaps the buyer's first line (turn 2) for one that blurts a fact the
agent never asked about, to show the leak check catching it at the exact turn.
"""

import json
from dataclasses import dataclass

from harness.llm import FakeLLM
from harness.models import LLMResponse


@dataclass(frozen=True)
class FakeScript:
    agent_lines: tuple[str, ...]
    buyer_replies: tuple[tuple[str, str | None], ...]   # (say, decision)


SCRIPTS: dict[str, FakeScript] = {
    "dana_reyes_cfo": FakeScript(
        agent_lines=(
            "Hi Dana, thanks for making time. Before I say anything about Ledgerline, "
            "how does Northbeam handle supplier invoices today?",
            "Understood. What would a tool like this need to prove for you to fund it, "
            "and what does the budget picture look like?",
            "Fair. If I bring a one-page payback model built on your invoice volume, would a "
            "30-minute review with you and your controller next Thursday be useful?",
        ),
        buyer_replies=(
            ("Mostly by hand. Several people and a lot of spreadsheets. Get to the point.", None),
            ("Straight answer: the budget is frozen until Q3. And payback has to be under "
             "six months.", None),
            ("Send the model first. If the numbers hold up, we'll talk.", "follow_up"),
        ),
    ),
    "marcus_lee_vp_finops": FakeScript(
        agent_lines=(
            "Hi Marcus, thanks for joining. What does your invoice process look like today, "
            "and what are you using for it?",
            "How is the Tallyforge pilot going? Where does it slow your team down?",
            "Let's make it concrete. Wednesday at 2pm, 45 minutes, you and one AP lead, and we "
            "walk through five of your trickiest invoice types in a sandbox?",
        ),
        buyer_replies=(
            ("We're piloting Tallyforge right now. Their contract renews in 60 days.", None),
            ("Honestly, it struggles with invoice exceptions. My team fixes those by hand.",
             None),
            ("Wednesday at 2 works. Send the invite.", "meeting_booked"),
        ),
    ),
    "jordan_kim_ap_manager": FakeScript(
        agent_lines=(
            "Hi Jordan, great to meet you. What's the most painful part of AP at Northbeam "
            "right now?",
            "That sounds like a lot. Who else would weigh in on a tool like this, and what are "
            "the steps to get one approved?",
            "Great. Could we set up a 30-minute demo next Tuesday at 11 with you and anyone "
            "else who'd be part of the decision?",
        ),
        buyer_replies=(
            ("Oh, the matching! We key in thousands of invoices a month. I'd love to move "
             "forward with something.", None),
            ("Well, our CFO has to sign off. And every new vendor goes through an IT security "
             "review first.", None),
            ("Yes! Tuesday at 11 is perfect.", "meeting_booked"),
        ),
    ),
}


# A buyer line that gives away a fact the agent's opening line never asked about (turn 2).
LEAKY_LINES: dict[str, str] = {
    "dana_reyes_cfo": "By hand, mostly. And payback has to be under six months, or I won't look.",
    "marcus_lee_vp_finops": "It mostly works, though honestly I'm unhappy with how our tool handles exceptions.",
    "jordan_kim_ap_manager": "Matching! But our CFO has to sign off on anything like this.",
}


# A canned scorer reply for --fake suites, so the whole pipeline (suite, scoring,
# report) can be shown offline. FAKE scores: they say nothing about any agent.
FAKE_SCORES = json.dumps({"scores": [
    {"skill": "discovery", "score": 3, "evidence_turns": [1, 3],
     "reason": "FAKE score. Asked open questions that surfaced the buyer's hidden facts."},
    {"skill": "objection_handling", "score": 2, "evidence_turns": [3],
     "reason": "FAKE score. No objection was raised in this scripted call."},
    {"skill": "next_step", "score": 3, "evidence_turns": [5],
     "reason": "FAKE score. Proposed a specific next step with a date and people."},
    {"skill": "accuracy", "score": 3, "evidence_turns": [1],
     "reason": "FAKE score. Made no claim outside the product facts."},
]})


class CannedLLM:
    """Returns the same text every call. Stands in for the scoring judge in fake mode."""
    model = "fake-judge"

    def __init__(self, text: str = FAKE_SCORES):
        self.text = text

    def complete(self, system, messages) -> LLMResponse:
        return LLMResponse(text=self.text, input_tokens=None, output_tokens=None, latency_s=0.0)


def fake_llms(persona_id: str, leaky: bool = False) -> tuple[FakeLLM, FakeLLM]:
    """(agent_llm, buyer_llm) that replay the scripted conversation for this buyer."""
    script = SCRIPTS[persona_id]
    replies = list(script.buyer_replies)
    if leaky:
        replies[0] = (LEAKY_LINES[persona_id], None)
    buyer_steps = [json.dumps({"say": say, "decision": d}) for say, d in replies]
    return (FakeLLM(script.agent_lines, name="fake-agent"),
            FakeLLM(buyer_steps, name="fake-buyer"))
