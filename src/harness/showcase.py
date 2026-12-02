"""The showcase: one self-contained page that walks a viewer through a suite.

The report (report.py) is for someone checking the evaluation. The showcase is
for someone seeing the idea for the first time: meet the buyers, watch a real
call unfold turn by turn, see how it was scored, then the verdict.

Same split as the report, so the data can be tested without a browser:
  build_showcase()   reads the store -> a plain dict (JSON-ready)
  render_showcase()  drops that dict into showcase_template.html -> str

Everything shown comes from saved runs. Python writes no HTML here: the page
is a static template, and its script builds the screen from the data.
"""

import json
from pathlib import Path

from harness.models import Speaker
from harness.personas import Persona, Scenario
from harness.report import READY_POSITIVE_RATE, READY_SKILL_MEAN, build_report
from harness.scorer import SKILLS, is_scorable
from harness.store import Store

TEMPLATE = Path(__file__).with_name("showcase_template.html")
DATA_MARK = "__SHOWCASE_DATA__"

# One line per agent, in plain words. An agent without an entry shows its name only.
AGENT_BLURBS = {
    "pitch_first": "Opens with the product and asks for the meeting.",
    "discovery_first": "Asks about the buyer's situation before it pitches.",
}


def build_showcase(store: Store, *, suite_id: str, scorer_version: str,
                   personas: dict[str, Persona], scenario: Scenario) -> dict:
    report = build_report(store, suite_id=suite_id, scorer_version=scorer_version,
                          personas=personas, scenario=scenario)
    labels = {s.id: s.label for s in SKILLS}
    order = {s.id: i for i, s in enumerate(SKILLS)}

    runs = []
    for view in report.runs:
        t = view.transcript
        if not is_scorable(t) or not view.scores:
            continue                      # excluded or unscored runs stay in the report only
        scores = sorted(view.scores, key=lambda s: order.get(s.skill, 99))
        runs.append({
            "id": t.run_id, "agent": t.agent_name, "buyer": t.persona_id,
            "outcome": str(t.outcome or t.status),
            "turns": [{"n": x.n, "who": "agent" if x.speaker is Speaker.AGENT else "buyer",
                       "text": x.text, "earned": list(x.earned)} for x in t.turns],
            "scores": [{"skill": s.skill, "label": labels.get(s.skill, s.skill),
                        "score": s.score, "turns": list(s.evidence_turns),
                        "why": s.rationale} for s in scores],
        })

    def interest(run: dict) -> tuple[int, int]:
        """Most facts earned first, then highest total score: the clearest call to open on."""
        earned = sum(len(turn["earned"]) for turn in run["turns"])
        return (-earned, -sum(s["score"] for s in run["scores"]))

    runs.sort(key=interest)   # Python idiom: sort by a computed key, like a Comparator in Java

    used = {r["buyer"] for r in runs}
    buyers = []
    for p in personas.values():
        if p.id not in used:
            continue
        earned_ever = any(f in turn["earned"] for r in runs if r["buyer"] == p.id
                          for turn in r["turns"] for f in turn["earned"])
        buyers.append({
            "id": p.id, "name": p.name, "role": p.role, "voice": p.voice,
            "never_earned": not earned_ever,
            "facts": [{"id": f.id, "fact": f.fact, "cover": f.cover_line,
                       "unlock": f.unlock_hint} for f in p.agenda_facts],
        })

    judges = report.scoring_judges
    return {
        "suite_id": suite_id, "scorer_version": scorer_version,
        "generated": f"{report.generated_at:%Y-%m-%d}",
        "is_fake": report.is_fake,
        "product": scenario.product, "pitch": " ".join(scenario.product_pitch.split()),
        "company": scenario.buyer_company,
        "buyers": buyers,
        "agents": [{
            "name": a.name, "blurb": AGENT_BLURBS.get(a.name, ""),
            "verdict": a.verdict, "why": a.verdict_why, "valid": a.valid,
            "positive_rate": a.positive_rate,
            "skills": [{"label": s.label, "mean": round(s.mean, 2), "low": s.low,
                        "high": s.high, "n": s.n} for s in a.skills],
        } for a in report.agents],
        "runs": runs,
        "start": {"buyer": runs[0]["buyer"], "agent": runs[0]["agent"]} if runs else None,
        "ready_bar": {"skill_mean": READY_SKILL_MEAN, "positive_rate": READY_POSITIVE_RATE},
        "trust": {
            "judges": judges,
            "same_family": not judges or any(j.startswith("gemini") for j in judges),
            "ai_gate": not report.conversation_judge.startswith("none"),
            "conversations": len(runs),
        },
    }


def render_showcase(data: dict) -> str:
    """The template with the data dropped in as JSON.

    `</` is escaped so no conversation text can close the script tag early;
    the page's script only ever writes model text with textContent.
    """
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(DATA_MARK) != 1:
        raise ValueError(f"{TEMPLATE.name} must contain {DATA_MARK} exactly once")
    return template.replace(DATA_MARK, payload)
