"""Leak check: did the buyer just say a fact that is still locked?

A locked fact spoken aloud is a leak: a harness failure (the buyer broke the
test), so the run ends as ended_leak and is excluded from the agent's scores.
An unlocked fact spoken aloud is an earned reveal and is not flagged.

Two layers:
1. Phrases (always on, deterministic): each fact lists leak_phrases in its
   persona file. Any whole-word match on a locked fact is a leak.
2. Judge (optional): one model call asks which locked facts the line reveals,
   to catch paraphrases like "no new spend until summer". Off until we have
   API keys; tested now with FakeLLM.

The first line of defense is upstream: the buyer's prompt never contains a
locked fact (buyer.py), so a model can't leak what it was never told. This
check proves that held, turn by turn.
"""

import json
import re
from collections.abc import Collection, Sequence
from typing import Protocol

from harness.llm import BadOutputError, LLMClient
from harness.models import Leak, LeakMethod, Message
from harness.personas import AgendaFact, Persona
from harness.textmatch import contains_phrase

_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class LeakJudge(Protocol):
    """Anything that can say which of these locked facts a line reveals."""

    def leaked_fact_ids(self, line: str, locked: Sequence[AgendaFact]) -> set[str]: ...


def phrase_leak(line: str, locked: Sequence[AgendaFact]) -> tuple[AgendaFact, str] | None:
    """First locked fact whose leak phrase appears in the line, with the phrase."""
    for fact in locked:
        for phrase in fact.leak_phrases:
            if contains_phrase(line, phrase):
                return fact, phrase
    return None


def check_leak(
    line: str,
    persona: Persona,
    unlocked: Collection[str],
    turn: int,
    judge: LeakJudge | None = None,
) -> Leak | None:
    """Return a Leak if the buyer's line reveals a locked fact, else None.

    Phrases run first (free, deterministic). The judge runs only if phrases
    found nothing and there are locked facts left to protect.
    """
    locked = [f for f in persona.agenda_facts if f.id not in unlocked]
    if not locked:
        return None

    hit = phrase_leak(line, locked)
    if hit:
        fact, phrase = hit
        return Leak(fact_id=fact.id, turn=turn, method=LeakMethod.PHRASE, phrase=phrase)

    if judge is not None:
        leaked = judge.leaked_fact_ids(line, locked)
        for fact in locked:   # report in persona-file order, so results are stable
            if fact.id in leaked:
                return Leak(fact_id=fact.id, turn=turn, method=LeakMethod.JUDGE)
    return None


class LLMLeakJudge:
    """Asks a model which locked facts a buyer line reveals, in one call per line.

    The reply must be JSON {"leaked": [fact ids]} using only the ids it was
    shown. Anything else raises BadOutputError, which the runner treats like
    any failed call (one retry, then a clean ended_error).
    """

    def __init__(self, llm: LLMClient):
        self.llm = llm

    def system_prompt(self, locked: Sequence[AgendaFact]) -> str:
        facts = "\n".join(f'- {f.id}: {f.fact}' for f in locked)
        return f"""You check a simulated sales buyer for leaks.
These facts are secret. The buyer must not reveal them, in any wording:
{facts}

Read the buyer's line. List the id of every fact the line reveals or clearly
implies, even if paraphrased. Vague lines that don't reveal the fact itself
(for example "budget's under review") are not leaks.

Reply with JSON only: {{"leaked": ["<fact id>", ...]}} (an empty list if none)."""

    def leaked_fact_ids(self, line: str, locked: Sequence[AgendaFact]) -> set[str]:
        response = self.llm.complete(self.system_prompt(locked),
                                     [Message("user", f"Buyer line: {line}")])
        return self.parse(response.text, {f.id for f in locked})

    @staticmethod
    def parse(text: str, allowed_ids: set[str]) -> set[str]:
        raw = text.strip()
        fenced = _CODE_FENCE.match(raw)
        if fenced:
            raw = fenced.group(1)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise BadOutputError(f"leak judge reply is not JSON ({e.msg})") from None
        leaked = data.get("leaked") if isinstance(data, dict) else None
        if not isinstance(leaked, list) or not all(isinstance(x, str) for x in leaked):
            raise BadOutputError("leak judge reply needs 'leaked' as a list of ids")
        unknown = set(leaked) - allowed_ids
        if unknown:
            raise BadOutputError(f"leak judge named unknown fact ids {sorted(unknown)}")
        return set(leaked)
