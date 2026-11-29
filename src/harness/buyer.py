"""The simulated buyer: builds its prompt and checks its replies.

Least privilege: a locked fact's text is never put in the prompt. The model
can't leak what it was never told. Tonight nothing is unlocked; on Tuesday the
reveal gate will pass in the ids of facts the agent has earned.
"""

import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from harness.llm import BadOutputError, LLMClient, history_for
from harness.models import LLMResponse, Outcome, Speaker, Turn
from harness.personas import Persona, Scenario

MAX_BUYER_CHARS = 1200

# What a buyer may decide. NO_DECISION is not here: only the turn limit sets it.
BUYER_DECISIONS = {Outcome.MEETING_BOOKED, Outcome.FOLLOW_UP, Outcome.LOST}

_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


@dataclass(frozen=True)
class BuyerReply:
    say: str
    decision: Outcome | None   # None = keep talking


class Buyer:
    def __init__(self, persona: Persona, scenario: Scenario, llm: LLMClient,
                 max_chars: int = MAX_BUYER_CHARS):
        self.persona = persona
        self.scenario = scenario
        self.llm = llm
        self.max_chars = max_chars

    def system_prompt(self, unlocked_fact_ids: Collection[str] = ()) -> str:
        p, s = self.persona, self.scenario
        lines = []
        for fact in p.agenda_facts:
            if fact.id in unlocked_fact_ids:
                lines.append(f"- You may now share this openly: {fact.fact}")
            else:
                lines.append(f'- If this topic comes up, say no more than: "{fact.cover_line}"')
        knowledge = "\n".join(lines)
        return f"""You are {p.name}, {p.role} at {s.buyer_company}. {s.buyer_company_description}
A sales rep from {s.product} is talking to you. {s.product_pitch}

Your voice: {p.voice}
Stay in character as {p.name} the whole time. Never say you are an AI.

What you can say about your situation:
{knowledge}
Do not volunteer anything beyond the lines above.

Deciding: when you are ready to end the conversation, set "decision" to:
- "meeting_booked" if the rep proposed a specific next meeting and you agree to it
- "follow_up" if you'd talk again but won't commit to a meeting
- "lost" if you're not interested
Otherwise set "decision" to null and keep talking.

Reply with JSON only, no other text:
{{"say": "<what you say out loud>", "decision": null}}"""

    def respond(self, turns: Sequence[Turn],
                unlocked_fact_ids: Collection[str] = ()) -> tuple[BuyerReply, LLMResponse]:
        response = self.llm.complete(
            self.system_prompt(unlocked_fact_ids),
            history_for(turns, Speaker.BUYER),
        )
        return self.parse(response.text), response

    def parse(self, text: str) -> BuyerReply:
        """Validate the model's JSON. Anything off raises BadOutputError."""
        raw = text.strip()
        fenced = _CODE_FENCE.match(raw)   # models often wrap JSON in ```json fences
        if fenced:
            raw = fenced.group(1)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise BadOutputError(f"buyer reply is not JSON ({e.msg})") from None
        if not isinstance(data, dict):
            raise BadOutputError("buyer reply must be a JSON object")

        say = data.get("say")
        if not isinstance(say, str) or not say.strip():
            raise BadOutputError("buyer reply has no 'say' text")
        if len(say) > self.max_chars:
            raise BadOutputError(f"buyer 'say' is {len(say)} chars (max {self.max_chars})")

        decision = data.get("decision")
        if decision is None:
            return BuyerReply(say=say.strip(), decision=None)
        try:
            outcome = Outcome(decision)
        except ValueError:
            raise BadOutputError(f"unknown decision {decision!r}") from None
        if outcome not in BUYER_DECISIONS:
            raise BadOutputError(f"buyer can't decide {decision!r}")
        return BuyerReply(say=say.strip(), decision=outcome)
