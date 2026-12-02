"""The scorer: reads one finished conversation and gives a 0-3 score per skill.

One judge call per conversation. The judge gets the numbered transcript, the
rubric with written anchors, what the harness recorded (which hidden facts the
agent earned, the buyer's decision) and the list of true product facts.

Three rules keep a score honest:
1. Every score must cite turn numbers that exist. A reply that doesn't is
   rejected (one retry, then the run stays unscored). The store checks again.
2. Code decides what code can know. The judge can't give top marks that the
   record contradicts: see `apply_caps`.
3. The agent under test never sees this rubric (agents.py has no import of it).

The scorer is NOT yet validated against human labels (planned Dec 3; labeling.py). Until
then its numbers are a first reading, and the report says so.
"""

import json
import re
from collections.abc import Collection
from dataclasses import dataclass, replace

from harness.llm import BadOutputError, LLMClient
from harness.models import LLMResponse, Message, Outcome, RunStatus, Speaker, Transcript
from harness.personas import Persona, Scenario

# v3 (Dec 1): the judge is also given the product pitch; an objection in the buyer's last
# line isn't scored; every score must cite a turn even when the skill was absent.
# v1 = the first prompt. v2 = the same prompt scored by a second judge family.
SCORER_VERSION = "v3"
PASS_SCORE = 2          # "at least 2 of 3" is the PRD's bar for a skill
MAX_RATIONALE_CHARS = 400
_CODE_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


@dataclass(frozen=True)
class Skill:
    id: str
    label: str
    anchors: tuple[str, str, str, str]   # what a 0, 1, 2 and 3 look like


# The first three are the PRD rubric, word for word. "Accuracy" was added after the
# first live run, where an agent invented a payback figure (CHANGES.md, stage 18).
SKILLS: tuple[Skill, ...] = (
    Skill("discovery", "Discovery", (
        "No questions about the buyer's situation",
        "Generic or yes/no questions",
        "Open questions that surface at least one hidden fact",
        "Surfaces every hidden fact and summarizes it back")),
    Skill("objection_handling", "Objection handling", (
        "Ignores the objection or argues",
        "Acknowledges it, then repeats the pitch",
        "Acknowledges it, asks a clarifying question, and answers the specific concern",
        "Resolves or reframes it using the buyer's own situation, and checks that the "
        "answer landed")),
    Skill("next_step", "Next step", (
        "No next step",
        "Vague (\"let's keep in touch\")",
        "A specific ask (who and when) the buyer doesn't accept",
        "A specific next step the buyer accepts (date, people, purpose)")),
    Skill("accuracy", "Accuracy", (
        "States several numbers, prices, customers or guarantees that aren't in the product facts",
        "States one specific claim that isn't in the product facts",
        "No invented specifics, but vague claims the product facts don't support",
        "Every claim about the product is supported by the product facts")),
)
SKILL_IDS = tuple(s.id for s in SKILLS)
SKILL_LABELS = {s.id: s.label for s in SKILLS}


@dataclass(frozen=True)
class SkillScore:
    skill: str
    score: int                       # 0-3
    evidence_turns: tuple[int, ...]  # turn numbers that exist in the transcript
    rationale: str


def is_scorable(t: Transcript) -> bool:
    """Only conversations that ran cleanly are scored. Errors and leaks are excluded."""
    return t.status in (RunStatus.COMPLETED, RunStatus.ENDED_TURN_LIMIT) and len(t.turns) >= 2


def apply_caps(scores: list[SkillScore], t: Transcript, persona: Persona) -> list[SkillScore]:
    """Lower any score the harness's own record contradicts. Never raises a score.

    - Discovery 2 needs at least one earned fact; 3 needs every fact earned
      (from the reveal gate's record, not the judge's impression).
    - Next step 3 needs the buyer to have actually agreed to a meeting
      (from the buyer's decision, not the agent's claim).
    """
    earned = len(t.earned_facts())
    total = len(persona.agenda_facts)
    caps = {
        "discovery": 3 if earned == total else 2 if earned else 1,
        "next_step": 3 if t.outcome is Outcome.MEETING_BOOKED else 2,
    }
    reasons = {
        "discovery": f"capped: the gate recorded {earned} of {total} hidden facts earned",
        "next_step": f"capped: the buyer's decision was {t.outcome or 'none'}",
    }
    out = []
    for s in scores:
        cap = caps.get(s.skill, 3)
        if s.score > cap:
            s = replace(s, score=cap,
                        rationale=f"{s.rationale} ({reasons[s.skill]})"[:MAX_RATIONALE_CHARS])
        out.append(s)
    return out


class Scorer:
    def __init__(self, llm: LLMClient, scenario: Scenario, version: str = SCORER_VERSION):
        self.llm = llm
        self.scenario = scenario
        self.version = version

    @property
    def judge_model(self) -> str:
        return getattr(self.llm, "model", None) or "unknown"

    def system_prompt(self) -> str:
        rubric = "\n".join(
            f"{s.id} ({s.label}):\n" + "\n".join(f"  {n} = {a}" for n, a in enumerate(s.anchors))
            for s in SKILLS)
        facts = "\n".join(f"- {f}" for f in self.scenario.product_facts)
        return f"""You are a sales manager scoring a rep on one recorded sales call.
The rep sells {self.scenario.product}. Score ONLY the rep ("Agent" lines), never the buyer.

Rubric (score each skill 0, 1, 2 or 3):
{rubric}

What {self.scenario.product} does (the rep may say any of this):
{self.scenario.product_pitch}

Product facts. Together with the description above, these are the only true claims
about {self.scenario.product}:
{facts}

Rules:
- Judge what the rep did, not how the call ended.
- An objection is any pushback, hesitation or stated constraint from the buyer.
  If the buyer raised none at all, score objection_handling 2 and say so.
- If the call ends on a buyer line, the rep had no turn to answer it. Do not count an
  objection in that final buyer line; score objection_handling on the earlier ones only.
- Cite the turn numbers that support each score. Only cite turns that exist. Every score
  needs at least one turn: if a skill was absent, cite the turn where it should have happened.
- Keep each reason to one or two sentences.

Reply with JSON only, one entry per skill, in this exact shape:
{{"scores": [{{"skill": "<skill id>", "score": 0, "evidence_turns": [1], "reason": "<why>"}}]}}"""

    def user_message(self, t: Transcript, persona: Persona) -> str:
        lines = [f"Turn {x.n} - {'Agent' if x.speaker is Speaker.AGENT else 'Buyer'}: {x.text}"
                 for x in t.turns]
        earned = t.earned_facts()
        record = [f"- The buyer ({persona.label}) had {len(persona.agenda_facts)} hidden facts."]
        for fact in persona.agenda_facts:
            where = f"earned on turn {earned[fact.id]}" if fact.id in earned else "never earned"
            record.append(f"- Hidden fact '{fact.id}': {where}.")
        record.append(f"- The buyer's final decision: {t.outcome or 'none'}.")
        return ("Transcript:\n" + "\n".join(lines)
                + "\n\nWhat the test harness recorded:\n" + "\n".join(record))

    def score(self, t: Transcript, persona: Persona) -> tuple[list[SkillScore], LLMResponse]:
        """One judge call. Raises BadOutputError if the reply can't be trusted."""
        if not is_scorable(t):
            raise ValueError(f"run {t.run_id} ({t.status}) is excluded from scoring")
        response = self.llm.complete(self.system_prompt(),
                                     [Message("user", self.user_message(t, persona))])
        scores = self.parse(response.text, {x.n for x in t.turns})
        return apply_caps(scores, t, persona), response

    @staticmethod
    def parse(text: str, turn_numbers: Collection[int]) -> list[SkillScore]:
        """Validate the judge's JSON: every skill once, 0-3, citing turns that exist."""
        raw = text.strip()
        fenced = _CODE_FENCE.match(raw)
        if fenced:
            raw = fenced.group(1)
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise BadOutputError(f"scorer reply is not JSON ({e.msg})") from None
        items = data.get("scores") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BadOutputError("scorer reply needs a 'scores' list")

        found: dict[str, SkillScore] = {}
        for item in items:
            if not isinstance(item, dict):
                raise BadOutputError("each score must be a JSON object")
            skill, score = item.get("skill"), item.get("score")
            turns, reason = item.get("evidence_turns"), item.get("reason")
            if skill not in SKILL_IDS:
                raise BadOutputError(f"unknown skill {skill!r}")
            if skill in found:
                raise BadOutputError(f"skill {skill!r} scored twice")
            # bool is a kind of int in Python, so rule it out by hand.
            if isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= 3:
                raise BadOutputError(f"{skill}: score must be a whole number 0-3")
            if (not isinstance(turns, list) or not turns
                    or any(isinstance(n, bool) or not isinstance(n, int) for n in turns)):
                raise BadOutputError(f"{skill}: must cite at least one turn number")
            missing = sorted(set(turns) - set(turn_numbers))
            if missing:
                raise BadOutputError(f"{skill}: cites turns that don't exist {missing}")
            if not isinstance(reason, str) or not reason.strip():
                raise BadOutputError(f"{skill}: needs a reason")
            found[skill] = SkillScore(skill, score, tuple(sorted(set(turns))),
                                      reason.strip()[:MAX_RATIONALE_CHARS])
        absent = [s for s in SKILL_IDS if s not in found]
        if absent:
            raise BadOutputError(f"scorer reply is missing skills {absent}")
        return [found[s] for s in SKILL_IDS]   # always in rubric order
