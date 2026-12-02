"""Checking the judge against people: a labeling sheet and an agreement report.

Two steps, both offline:
  1. `harness label-sheet`  picks a sample of saved conversations and writes one
     HTML page. A person scores each conversation 0-3 per skill and downloads
     their labels as a CSV file.
  2. `harness agreement a.csv b.csv`  compares each person with the judge, and
     the people with each other, skill by skill.

A labeler sees what the judge saw (the transcript, the rubric, the rules, the
product facts and what the harness recorded) and nothing the judge didn't.
They do not see the judge's scores or which agent was on the call.
"""

import csv
import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from harness.models import Speaker
from harness.personas import Persona, Scenario
from harness.scorer import PASS_SCORE, SKILL_IDS, SKILLS, is_scorable
from harness.store import Store, StoredRun

TEMPLATE = Path(__file__).with_name("labeling_template.html")
DATA_MARK = "__LABELING_DATA__"
DEFAULT_SAMPLE = 20
CSV_COLUMNS = ("labeler", "suite_id", "run_id", "skill", "score", "note")

# The same rules the judge is given (scorer.py), in a person's words.
RULES = (
    "Score only the rep, never the buyer.",
    "Judge what the rep did, not how the call ended.",
    "An objection is any pushback, hesitation or stated constraint from the buyer. "
    "If the buyer raised none at all, score Objection handling 2.",
    "If the call ends on a buyer line, the rep had no turn to answer it. "
    "Don't count an objection in that final line.",
)


class LabelError(ValueError):
    """A labels file can't be used: wrong columns, an unknown run or skill, or a bad score."""


# ---- the sample ----------------------------------------------------------
def _shuffle_key(run_id: str) -> str:
    """A fixed, arbitrary order: the same sample every time, with the agents mixed up."""
    return hashlib.sha256(run_id.encode()).hexdigest()


def judge_disagreements(store: Store, run_id: str, versions: list[str]) -> int:
    """How many skills got different scores from different scorer versions."""
    by_skill = defaultdict(set)
    for version in versions:
        for row in store.scores_for(run_id, version):
            by_skill[row.skill].add(row.score)
    return sum(len(scores) > 1 for scores in by_skill.values())


def pick_sample(store: Store, suite_id: str, n: int = DEFAULT_SAMPLE) -> list[StoredRun]:
    """Choose n scorable conversations, balanced and weighted to the hard cases.

    Runs are grouped by (agent, buyer). Inside a group, the conversations the
    judges disagreed on most come first. Then one is taken from each group in
    turn until there are n. The result is shown in a fixed shuffled order.
    No randomness: the same suite always gives the same sample.
    """
    versions = store.scorer_versions(suite_id)
    groups: dict[tuple[str, str], list[tuple[int, str, StoredRun]]] = defaultdict(list)
    for run in store.list_runs(suite_id=suite_id):
        t = run.transcript
        if is_scorable(t):
            hard = judge_disagreements(store, t.run_id, versions)
            groups[(t.agent_name, t.persona_id)].append((-hard, _shuffle_key(t.run_id), run))
    queues = [sorted(g, key=lambda item: item[:2]) for _, g in sorted(groups.items())]

    picked: list[StoredRun] = []
    while len(picked) < n and any(queues):
        # Each round, the groups whose next conversation is hardest go first.
        for queue in sorted((q for q in queues if q), key=lambda q: q[0][:2]):
            if len(picked) < n:
                picked.append(queue.pop(0)[2])
    return sorted(picked, key=lambda run: _shuffle_key(run.transcript.run_id))


# ---- the page ------------------------------------------------------------
def build_labeling(store: Store, *, suite_id: str, personas: dict[str, Persona],
                   scenario: Scenario, n: int = DEFAULT_SAMPLE) -> dict:
    items = []
    for run in pick_sample(store, suite_id, n):
        t = run.transcript
        persona = personas[t.persona_id]
        earned = t.earned_facts()
        items.append({
            "run_id": t.run_id,
            "buyer": persona.name, "role": persona.role,
            "decision": str(t.outcome or "none"),
            "facts": [{"id": f.id, "earned_turn": earned.get(f.id)} for f in persona.agenda_facts],
            # "Rep", never the agent's name: the labeler must not know which agent this is.
            "turns": [{"n": x.n, "who": "rep" if x.speaker is Speaker.AGENT else "buyer",
                       "text": x.text} for x in t.turns],
        })
    return {
        "suite_id": suite_id,
        "product": scenario.product,
        "pitch": " ".join(scenario.product_pitch.split()),
        "product_facts": list(scenario.product_facts),
        "company": scenario.buyer_company,
        "rules": list(RULES),
        "skills": [{"id": s.id, "label": s.label, "anchors": list(s.anchors)} for s in SKILLS],
        "columns": list(CSV_COLUMNS),
        "items": items,
    }


def render_labeling(data: dict) -> str:
    """The template with the data dropped in as JSON (same safety rule as the showcase:
    `</` is escaped, and the page only ever writes text with textContent)."""
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(DATA_MARK) != 1:
        raise ValueError(f"{TEMPLATE.name} must contain {DATA_MARK} exactly once")
    return template.replace(DATA_MARK, payload)


# ---- reading labels ------------------------------------------------------
@dataclass(frozen=True)
class Labels:
    name: str
    suite_id: str | None
    scores: dict[tuple[str, str], int]      # (run_id, skill) -> 0-3
    notes: dict[tuple[str, str], str]


def read_labels(path: Path) -> Labels:
    """Read one person's downloaded CSV. Strict: a bad row stops the read with its line number."""
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = set(CSV_COLUMNS) - set(reader.fieldnames or ())
        if missing:
            raise LabelError(f"{path.name}: missing column(s) {sorted(missing)}")
        names, suites, scores, notes = set(), set(), {}, {}
        for line, row in enumerate(reader, start=2):
            key = (row["run_id"].strip(), row["skill"].strip())
            if key[1] not in SKILL_IDS:
                raise LabelError(f"{path.name} line {line}: unknown skill {key[1]!r}")
            if row["score"].strip() not in ("0", "1", "2", "3"):
                raise LabelError(f"{path.name} line {line}: score must be 0-3, "
                                 f"got {row['score']!r}")
            if key in scores:
                raise LabelError(f"{path.name} line {line}: {key[0]} {key[1]} is labeled twice")
            scores[key] = int(row["score"])
            if row["note"].strip():
                notes[key] = row["note"].strip()
            names.add(row["labeler"].strip())
            suites.add(row["suite_id"].strip())
    if not scores:
        raise LabelError(f"{path.name}: no labels in the file")
    if len(names) != 1 or len(suites) != 1:
        raise LabelError(f"{path.name}: expected one labeler and one suite, "
                         f"got {sorted(names)} and {sorted(suites)}")
    return Labels(names.pop() or path.stem, suites.pop() or None, scores, notes)


def judge_labels(store: Store, suite_id: str, scorer_version: str) -> Labels:
    """The judge's saved scores, in the same shape as a person's labels."""
    scores, notes = {}, {}
    for run in store.list_runs(suite_id=suite_id):
        for row in store.scores_for(run.transcript.run_id, scorer_version):
            scores[(row.run_id, row.skill)] = row.score
            notes[(row.run_id, row.skill)] = row.rationale
    return Labels(f"judge {scorer_version}", suite_id, scores, notes)


# ---- agreement -----------------------------------------------------------
@dataclass(frozen=True)
class Agreement:
    """How two raters compare on one skill, over the conversations both scored."""
    skill: str
    n: int
    exact: int          # same score
    within_one: int     # scores at most 1 apart
    same_side: int      # both pass (>= 2) or both fail
    mean_gap: float     # mean of (a - b): above 0 means a scores higher
    kappa: float | None # weighted kappa; None when it can't be computed


def weighted_kappa(pairs: list[tuple[int, int]], levels: int = 4) -> float | None:
    """Cohen's kappa with quadratic weights: agreement beyond chance, for ordered scores.

    1 = perfect, 0 = what chance would give. A miss by 2 costs four times a miss
    by 1. None when both raters gave every conversation the same single score
    (chance agreement is then total, and the ratio is 0/0).
    """
    n = len(pairs)
    if n == 0:
        return None
    left = [sum(a == k for a, _ in pairs) / n for k in range(levels)]
    right = [sum(b == k for _, b in pairs) / n for k in range(levels)]
    observed = sum((a - b) ** 2 for a, b in pairs) / n
    expected = sum((i - j) ** 2 * left[i] * right[j]
                   for i in range(levels) for j in range(levels))
    return None if expected == 0 else 1 - observed / expected


def agreement(a: Labels, b: Labels) -> list[Agreement]:
    out = []
    for skill in SKILL_IDS:
        pairs = [(a.scores[k], b.scores[k]) for k in sorted(a.scores)
                 if k[1] == skill and k in b.scores]
        if not pairs:
            continue
        out.append(Agreement(
            skill=skill, n=len(pairs),
            exact=sum(x == y for x, y in pairs),
            within_one=sum(abs(x - y) <= 1 for x, y in pairs),
            same_side=sum((x >= PASS_SCORE) == (y >= PASS_SCORE) for x, y in pairs),
            mean_gap=sum(x - y for x, y in pairs) / len(pairs),
            kappa=weighted_kappa(pairs)))
    return out


def far_apart(a: Labels, b: Labels, gap: int = 2) -> list[tuple[str, str, int, int]]:
    """(run_id, skill, a's score, b's score) wherever the two are `gap` or more apart."""
    return [(run_id, skill, a.scores[(run_id, skill)], b.scores[(run_id, skill)])
            for (run_id, skill) in sorted(a.scores)
            if (run_id, skill) in b.scores
            and abs(a.scores[(run_id, skill)] - b.scores[(run_id, skill)]) >= gap]


def format_agreement(a: Labels, b: Labels) -> str:
    labels = {s.id: s.label for s in SKILLS}
    lines = [f"{a.name}  vs  {b.name}",
             f"  {'skill':<20}{'n':>4}{'same':>7}{'within 1':>10}{'same side':>11}"
             f"{'gap':>7}{'kappa':>7}"]
    for r in agreement(a, b):
        kappa = "  n/a" if r.kappa is None else f"{r.kappa:.2f}"
        lines.append(f"  {labels[r.skill]:<20}{r.n:>4}{r.exact:>7}{r.within_one:>10}"
                     f"{r.same_side:>11}{r.mean_gap:>+7.2f}{kappa:>7}")
    if len(lines) == 2:
        lines.append("  no conversations in common")
    apart = far_apart(a, b)
    if apart:
        lines.append("  2 or more apart (read these together):")
        lines += [f"    {run_id}  {labels[skill]}: {x} vs {y}" for run_id, skill, x, y in apart]
    return "\n".join(lines)
