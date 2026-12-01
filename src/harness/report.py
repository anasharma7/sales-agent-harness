"""The readiness report: one self-contained HTML file for one suite.

Two steps, kept apart so the numbers can be tested without HTML:
  build_report()  reads the store and works out every number  -> ReportData
  render_html()   turns ReportData into a page                -> str

Every claim on the page points at evidence: a failure is shown as
`run - turn n` with the line that was said, and each conversation can be
opened in full. Styling follows docs/brand-guidelines.md.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from html import escape
from statistics import mean

from harness.models import Outcome, Speaker, Transcript
from harness.personas import Persona, Scenario
from harness.pricing import PRICES_RETRIEVED, cost_usd, total_cost_usd
from harness.scorer import PASS_SCORE, SKILLS, is_scorable
from harness.store import ScoreRow, Store

READY_SKILL_MEAN = 2.0        # PRD ready bar: at least 2 of 3 on every skill...
READY_POSITIVE_RATE = 0.60    # ...and 60% of runs end in a meeting or a follow-up
POSITIVE = (Outcome.MEETING_BOOKED, Outcome.FOLLOW_UP)


@dataclass(frozen=True)
class SkillStat:
    skill: str
    label: str
    mean: float
    low: int
    high: int
    pass_rate: float          # share of scored runs at PASS_SCORE or above
    n: int


@dataclass(frozen=True)
class Failure:
    run_id: str
    agent: str
    buyer: str
    turn: int
    kind: str                 # a skill label, "Leak" or "Harness error"
    detail: str
    quote: str                # the line at that turn ("" if the turn was never written)


@dataclass(frozen=True)
class RunView:
    transcript: Transcript
    buyer: str
    scores: tuple[ScoreRow, ...]
    cost: Decimal | None      # agent + buyer + judge calls, at paid prices


@dataclass
class AgentReport:
    name: str
    valid: int = 0
    excluded_errors: int = 0
    excluded_leaks: int = 0
    scored: int = 0
    skills: list[SkillStat] = field(default_factory=list)
    outcomes: dict[str, int] = field(default_factory=dict)
    positive_rate: float | None = None
    verdict: str = "No data"          # Ready / Not ready / Incomplete / No data
    verdict_why: str = ""
    mean_seconds: float | None = None
    mean_cost: Decimal | None = None


@dataclass
class ReportData:
    suite_id: str
    scorer_version: str
    generated_at: datetime
    scenario: Scenario
    agents: list[AgentReport]
    comparison: list[tuple[str, str]]          # (skill label, verdict sentence)
    failures: list[Failure]
    runs: list[RunView]
    conversation_judge: str                    # what refereed the reveal gate and leak check
    scoring_judges: list[str]
    total_runs: int = 0
    total_seconds: float = 0.0
    total_cost: Decimal | None = None          # conversations + scoring
    scoring_cost: Decimal | None = None
    scoring_seconds: float = 0.0
    is_fake: bool = False


def _run_cost(t: Transcript, day) -> Decimal | None:
    costs = [cost_usd(x.model, x.input_tokens, x.output_tokens, x.thought_tokens, day)
             for x in t.turns]
    ju = t.judge_usage
    if ju is not None and ju.calls:
        costs.append(cost_usd(t.judge_model, ju.input_tokens, ju.output_tokens,
                              ju.thought_tokens, day))
    return total_cost_usd(costs)


def _compare(a: AgentReport, b: AgentReport) -> list[tuple[str, str]]:
    """Per skill: who is ahead, or 'no clear difference' when the ranges overlap."""
    out = []
    for sa, sb in zip(a.skills, b.skills):
        if not sa.n or not sb.n:
            out.append((sa.label, "Not enough scored runs to compare."))
        elif sa.low > sb.high:
            out.append((sa.label, f"{a.name} is ahead: its lowest run ({sa.low}) beats "
                                  f"{b.name}'s highest ({sb.high})."))
        elif sb.low > sa.high:
            out.append((sa.label, f"{b.name} is ahead: its lowest run ({sb.low}) beats "
                                  f"{a.name}'s highest ({sa.high})."))
        else:
            ranges = (f"{a.name} {sa.low}-{sa.high}, {b.name} {sb.low}-{sb.high}")
            if abs(sa.mean - sb.mean) < 0.05:
                lead = f"both average {sa.mean:.1f}"
            else:
                hi, lo = (a, b) if sa.mean > sb.mean else (b, a)
                lead = (f"{hi.name} averages higher ({max(sa.mean, sb.mean):.1f} vs. "
                        f"{min(sa.mean, sb.mean):.1f}), but the runs overlap, so more runs "
                        "are needed to be sure")
            out.append((sa.label, f"No clear difference yet: {lead}. Ranges: {ranges}."))
    return out


def build_report(store: Store, *, suite_id: str, scorer_version: str,
                 personas: dict[str, Persona], scenario: Scenario,
                 now: datetime | None = None) -> ReportData:
    saved = store.list_runs(suite_id=suite_id)
    if not saved:
        raise KeyError(f"no runs saved for suite {suite_id!r}")
    agents: dict[str, AgentReport] = {}
    per_agent_scores: dict[str, dict[str, list[int]]] = {}
    per_agent_secs: dict[str, list[float]] = {}
    per_agent_costs: dict[str, list[Decimal | None]] = {}
    failures: list[Failure] = []
    runs: list[RunView] = []
    all_costs: list[Decimal | None] = []
    labels = {s.id: s.label for s in SKILLS}

    for r in saved:
        t = r.transcript
        buyer = personas[t.persona_id].label if t.persona_id in personas else t.persona_id
        agent = agents.setdefault(t.agent_name, AgentReport(t.agent_name))
        cost = _run_cost(t, r.created_at.date())
        all_costs.append(cost)
        text_at = {x.n: x.text for x in t.turns}
        scores = tuple(store.scores_for(t.run_id, scorer_version)) if is_scorable(t) else ()
        runs.append(RunView(t, buyer, scores, cost))

        if not is_scorable(t):
            if t.leak is not None:
                agent.excluded_leaks += 1
                failures.append(Failure(t.run_id, t.agent_name, buyer, t.leak.turn, "Leak",
                                        f"The buyer said locked fact '{t.leak.fact_id}'. "
                                        "A harness failure: the run is excluded.",
                                        text_at.get(t.leak.turn, "")))
            else:
                agent.excluded_errors += 1
                who = t.failed_by or "harness"
                failures.append(Failure(t.run_id, t.agent_name, buyer, t.error_turn or 0,
                                        "Harness error" if who != Speaker.AGENT else "Agent error",
                                        f"{t.error_kind} (failed by {who}): "
                                        f"{(t.error_detail or '')[:160]}", ""))
            continue

        agent.valid += 1
        agent.outcomes[t.outcome] = agent.outcomes.get(t.outcome, 0) + 1
        per_agent_secs.setdefault(t.agent_name, []).append(t.elapsed_s)
        per_agent_costs.setdefault(t.agent_name, []).append(cost)
        if scores:
            agent.scored += 1
        for s in scores:
            per_agent_scores.setdefault(t.agent_name, {}).setdefault(s.skill, []).append(s.score)
            if s.score < PASS_SCORE:
                turn = s.evidence_turns[0]
                failures.append(Failure(t.run_id, t.agent_name, buyer, turn,
                                        f"{labels.get(s.skill, s.skill)} {s.score}/3",
                                        s.rationale, text_at.get(turn, "")))

    for name, agent in agents.items():
        for skill in SKILLS:
            values = per_agent_scores.get(name, {}).get(skill.id, [])
            agent.skills.append(SkillStat(
                skill.id, skill.label, mean(values) if values else 0.0,
                min(values, default=0), max(values, default=0),
                sum(v >= PASS_SCORE for v in values) / len(values) if values else 0.0,
                len(values)))
        if agent.valid:
            positive = sum(agent.outcomes.get(o, 0) for o in POSITIVE)
            agent.positive_rate = positive / agent.valid
            agent.mean_seconds = mean(per_agent_secs[name])
            costs = per_agent_costs[name]
            agent.mean_cost = (None if any(c is None for c in costs)
                               else sum(costs, Decimal(0)) / len(costs))
        agent.verdict, agent.verdict_why = _verdict(agent)

    ordered = sorted(agents.values(), key=lambda a: a.name, reverse=True)  # pitch_first first
    comparison = _compare(ordered[0], ordered[1]) if len(ordered) == 2 else []

    calls = store.score_calls(suite_id, scorer_version)
    day = saved[-1].created_at.date()
    scoring_cost = total_cost_usd([cost_usd(c.judge_model, c.input_tokens, c.output_tokens,
                                            c.thought_tokens, day) for c in calls])
    conv_judges = sorted({r.transcript.judge_model or "" for r in saved})
    return ReportData(
        suite_id=suite_id, scorer_version=scorer_version,
        generated_at=now or datetime.now().astimezone(), scenario=scenario,
        agents=ordered, comparison=comparison,
        failures=sorted(failures, key=lambda f: (f.agent, f.run_id, f.turn)), runs=runs,
        conversation_judge=", ".join(j for j in conv_judges if j)
        or "none (keyword reveal gate, phrase-only leak check)",
        scoring_judges=sorted({c.judge_model for c in calls}),
        total_runs=len(saved), total_seconds=sum(r.transcript.elapsed_s for r in saved),
        total_cost=(None if scoring_cost is None and calls else
                    total_cost_usd(all_costs + ([scoring_cost] if calls else []))),
        scoring_cost=scoring_cost, scoring_seconds=sum(c.latency_s for c in calls),
        is_fake=all(x.model is None for r in saved for x in r.transcript.turns))


def _verdict(a: AgentReport) -> tuple[str, str]:
    if not a.valid:
        return "No data", "No valid conversations."
    if a.scored < a.valid:
        return "Incomplete", f"Only {a.scored} of {a.valid} valid conversations are scored."
    weak = [s.label for s in a.skills if s.mean < READY_SKILL_MEAN]
    reasons = []
    if weak:
        reasons.append("averages under 2 of 3 on " + ", ".join(weak))
    if (a.positive_rate or 0) < READY_POSITIVE_RATE:
        reasons.append(f"only {a.positive_rate:.0%} of conversations ended in a meeting or "
                       f"follow-up (bar: {READY_POSITIVE_RATE:.0%})")
    if reasons:
        return "Not ready", "It " + "; and ".join(reasons) + "."
    return "Ready", (f"Averages at least 2 of 3 on every skill, and {a.positive_rate:.0%} of "
                     "conversations ended in a meeting or follow-up.")


# ---- HTML ---------------------------------------------------------------------

CSS = """
:root{--bg:#FFFFFF;--panel:#F7F6F3;--panel-deep:#F1F0EC;--border:#E9E9E7;--border-strong:#DCDBD7;
--text:#37352F;--text2:#6B6A66;--text3:#9B9A97;
--cobalt:#2383E2;--cobalt-tint:#EDF5FD;--cobalt-ink:#175FAE;--cobalt-edge:#CFE4FA;
--teal:#0D9488;--teal-tint:#E8F6F4;--teal-ink:#0B6E66;--teal-edge:#CDEBE6;
--amber:#D07C00;--amber-tint:#FCF3E4;--amber-ink:#8F5B00;--amber-edge:#F2E0BD;
--raspberry:#D6336C;--raspberry-tint:#FCEEF3;--raspberry-ink:#AD2258}
/* Dark theme: the same tokens, redefined. Applies when the viewer's system or app is dark. */
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#191919;--panel:#202020;--panel-deep:#2A2A2A;--border:#333333;--border-strong:#444444;--text:#E6E5E1;--text2:#A8A7A3;--text3:#7F7E7A;--cobalt:#4A9EEA;--cobalt-tint:#16283A;--cobalt-ink:#8CC2F5;--cobalt-edge:#24476B;--teal:#2DB5A8;--teal-tint:#12302D;--teal-ink:#7FD8CE;--teal-edge:#1F4A45;--amber:#E09A2B;--amber-tint:#33270F;--amber-ink:#F0C277;--amber-edge:#57421A;--raspberry:#E5628F;--raspberry-tint:#3A1826;--raspberry-ink:#F29DBA;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#191919;--panel:#202020;--panel-deep:#2A2A2A;--border:#333333;--border-strong:#444444;--text:#E6E5E1;--text2:#A8A7A3;--text3:#7F7E7A;--cobalt:#4A9EEA;--cobalt-tint:#16283A;--cobalt-ink:#8CC2F5;--cobalt-edge:#24476B;--teal:#2DB5A8;--teal-tint:#12302D;--teal-ink:#7FD8CE;--teal-edge:#1F4A45;--amber:#E09A2B;--amber-tint:#33270F;--amber-ink:#F0C277;--amber-edge:#57421A;--raspberry:#E5628F;--raspberry-tint:#3A1826;--raspberry-ink:#F29DBA;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:400 15px/1.6 Inter,system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:980px;margin:0 auto;padding-block:48px 80px;padding-left:max(20px,env(safe-area-inset-left,0px));padding-right:max(20px,env(safe-area-inset-right,0px))}
h1{font:500 38px/1.15 Newsreader,Georgia,serif;letter-spacing:-0.015em;margin:8px 0 12px}
h2{font:600 19px/1.3 Inter,system-ui,sans-serif;margin:56px 0 6px}
h3{font:600 15px/1.4 Inter,system-ui,sans-serif;margin:0 0 4px}
p{margin:0 0 12px}
.eyebrow{font:600 11px/1.4 Inter,system-ui,sans-serif;letter-spacing:.05em;
text-transform:uppercase;color:var(--text2)}
.lede{color:var(--text2);max-width:68ch}
.sub{color:var(--text2);margin:0 0 18px;max-width:72ch}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}
.card{border:1px solid var(--border);border-radius:12px;padding:20px;background:var(--bg)}
.card.lead{background:linear-gradient(180deg,var(--cobalt-tint),var(--bg) 70%);
border-color:var(--cobalt-edge)}
.pill{display:inline-block;border-radius:20px;padding:2px 12px;font-weight:600;font-size:13px}
.pill.ready{background:var(--teal-tint);color:var(--teal-ink)}
.pill.notready,.pill.incomplete{background:var(--amber-tint);color:var(--amber-ink)}
.pill.nodata{background:var(--panel-deep);color:var(--text2)}
.tag{display:inline-block;border-radius:5px;padding:1px 8px;font-size:12px;font-weight:600;
background:var(--panel-deep);color:var(--text2);white-space:nowrap}
.tag.amber{background:var(--amber-tint);color:var(--amber-ink)}
.tag.teal{background:var(--teal-tint);color:var(--teal-ink)}
.tag.cobalt{background:var(--cobalt-tint);color:var(--cobalt-ink)}
.note{background:var(--amber-tint);border:1px solid var(--amber-edge);color:var(--amber-ink);
border-radius:12px;padding:14px 18px;margin:20px 0}
.note.fake{font-weight:600}
.skill{margin:14px 0 0}
.skill .row{display:flex;justify-content:space-between;gap:12px;font-size:14px}
.skill .num{color:var(--text2);white-space:nowrap}
.track{position:relative;height:10px;border-radius:5px;background:var(--panel-deep);margin:6px 0 2px}
.range{position:absolute;top:0;height:10px;border-radius:5px;background:var(--cobalt-edge)}
.dot{position:absolute;top:-3px;width:16px;height:16px;margin-left:-8px;border-radius:50%;
background:var(--cobalt);border:2px solid var(--bg)}
.bar-line{position:absolute;top:-4px;height:18px;width:1px;background:var(--border-strong)}
.scale{display:flex;justify-content:space-between;font-size:11px;color:var(--text3)}
.facts{display:flex;flex-wrap:wrap;gap:8px 20px;margin:14px 0 0;font-size:14px;color:var(--text2)}
.facts b{color:var(--text);font-weight:600}
table{width:100%;border-collapse:collapse;font-size:14px}
th{font:600 11px/1.4 Inter,system-ui,sans-serif;letter-spacing:.05em;text-transform:uppercase;
color:var(--text2);text-align:left;padding:8px 10px;border-bottom:1px solid var(--border-strong)}
td{padding:10px;border-bottom:1px solid var(--border);vertical-align:top}
.wrap{overflow-x:auto}
code,.mono{font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
.ref{white-space:nowrap}
blockquote{margin:6px 0 0;padding:8px 12px;background:var(--panel);border-radius:8px;
color:var(--text2);font-size:14px}
details{border:1px solid var(--border);border-radius:12px;margin:10px 0;background:var(--bg)}
summary{cursor:pointer;padding:12px 16px;display:flex;flex-wrap:wrap;gap:8px 12px;
align-items:center;font-size:14px}
summary::-webkit-details-marker{display:none}
summary:focus-visible{outline:2px solid var(--cobalt);outline-offset:2px;border-radius:12px}
.inside{padding:4px 16px 16px;border-top:1px solid var(--border)}
.turn{display:grid;grid-template-columns:64px 1fr;gap:12px;padding:10px 0;
border-bottom:1px solid var(--border)}
.turn:last-child{border-bottom:0}
.turn .who{font-size:12px;color:var(--text2)}
.turn.agent .who b{color:var(--cobalt-ink)}
.turn .who b{display:block;font-size:13px;color:var(--text)}
.trust{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:1px;
background:var(--border);border:1px solid var(--border);border-radius:12px;overflow:hidden;
margin:20px 0 8px}
.trust div{background:var(--panel);padding:12px 16px;font-size:14px}
.trust .k{display:block;font:600 11px/1.4 Inter,system-ui,sans-serif;letter-spacing:.05em;
text-transform:uppercase;color:var(--text2);margin-bottom:2px}
.trust .warn{color:var(--amber-ink);font-weight:600}
.finding{border-left:3px solid var(--cobalt);padding:2px 0 2px 14px;margin:20px 0 0;max-width:72ch}
details.section{margin:12px 0}
details.section>summary{font-weight:600;font-size:15px;padding:14px 16px}
details.section>summary .count{font-weight:400;color:var(--text2)}
details.section>summary::after{content:"Show";margin-left:auto;font-weight:400;font-size:13px;
color:var(--cobalt-ink)}
details.section[open]>summary::after{content:"Hide"}
details.section>.inside{padding:14px 16px 16px}
footer{margin-top:56px;padding-top:16px;border-top:1px solid var(--border);
color:var(--text3);font-size:13px}
@media (max-width:560px){h1{font-size:30px}.turn{grid-template-columns:1fr;gap:2px}}
@media print{details{break-inside:avoid}.note{border-color:#ccc}}
"""


def _money(value: Decimal | None) -> str:
    return "unknown" if value is None else f"${value:.4f}"


def _pct(x: float) -> str:
    return f"{x / 3 * 100:.1f}%"


def _skill_block(s: SkillStat) -> str:
    if not s.n:
        return (f'<div class="skill"><div class="row"><span>{escape(s.label)}</span>'
                '<span class="num">not scored</span></div></div>')
    width = max(s.high - s.low, 0) / 3 * 100
    return (
        f'<div class="skill"><div class="row"><span>{escape(s.label)}</span>'
        f'<span class="num"><b>{s.mean:.1f}</b> of 3 &middot; range {s.low}&ndash;{s.high} '
        f'&middot; {s.pass_rate:.0%} at 2+</span></div>'
        f'<div class="track" role="img" aria-label="{escape(s.label)}: mean {s.mean:.1f} of 3, '
        f'range {s.low} to {s.high}">'
        f'<span class="bar-line" style="left:{_pct(2)}" title="pass bar: 2"></span>'
        f'<span class="range" style="left:{_pct(s.low)};width:{width:.1f}%"></span>'
        f'<span class="dot" style="left:{_pct(s.mean)}"></span></div></div>')


def _agent_card(a: AgentReport, lead: bool) -> str:
    pill = a.verdict.lower().replace(" ", "")
    excluded = a.excluded_errors + a.excluded_leaks
    # The card carries only what decides the verdict. Outcomes, cost and time are
    # in the collapsed sections below.
    facts = [f"<span><b>{a.valid}</b> valid conversations</span>",
             f"<span><b>{excluded}</b> excluded</span>"]
    if a.positive_rate is not None:
        facts.append(f"<span><b>{a.positive_rate:.0%}</b> ended in a meeting or follow-up</span>")
    return (f'<section class="card{" lead" if lead else ""}">'
            f'<div class="eyebrow">Agent</div><h3 class="mono">{escape(a.name)}</h3>'
            f'<p><span class="pill {pill}">{escape(a.verdict)}</span></p>'
            f'<p class="sub">{escape(a.verdict_why)}</p>'
            + "".join(_skill_block(s) for s in a.skills)
            + '<div class="scale"><span>0</span><span>1</span><span>2 = pass</span>'
              '<span>3</span></div>'
            + f'<div class="facts">{"".join(facts)}</div></section>')


def _failure_rows(failures: list[Failure]) -> str:
    if not failures:
        return '<p class="sub">No skill scored below 2 and no run was excluded.</p>'
    rows = []
    for f in failures:
        tone = "amber" if f.kind in ("Leak", "Harness error", "Agent error") else ""
        quote = f"<blockquote>&ldquo;{escape(f.quote[:320])}&rdquo;</blockquote>" if f.quote else ""
        rows.append(
            f'<tr><td class="ref"><a href="#run-{escape(f.run_id)}"><code>{escape(f.run_id)}'
            f'</code></a> &middot; turn {f.turn}</td>'
            f'<td><span class="mono">{escape(f.agent)}</span><br>'
            f'<span style="color:var(--text2)">{escape(f.buyer)}</span></td>'
            f'<td><span class="tag {tone}">{escape(f.kind)}</span></td>'
            f'<td>{escape(f.detail)}{quote}</td></tr>')
    return ('<div class="wrap"><table><thead><tr><th>Where</th><th>Agent and buyer</th>'
            '<th>What</th><th>Why, with the line</th></tr></thead><tbody>'
            + "".join(rows) + "</tbody></table></div>")


def _run_block(v: RunView) -> str:
    t = v.transcript
    scores = " ".join(f'<span class="tag {"teal" if s.score >= PASS_SCORE else "amber"}">'
                      f'{escape(s.skill.replace("_", " "))} {s.score}</span>' for s in v.scores)
    if not is_scorable(t):
        scores = '<span class="tag amber">excluded</span>'
    elif not v.scores:
        scores = '<span class="tag">not scored</span>'
    result = escape(str(t.outcome or t.status).replace("_", " "))
    cited: dict[int, list[str]] = {}
    for s in v.scores:
        for n in s.evidence_turns:
            cited.setdefault(n, []).append(s.skill.replace("_", " "))
    turns = []
    for x in t.turns:
        agent = x.speaker is Speaker.AGENT
        marks = "".join(f' <span class="tag cobalt">earns {escape(f)}</span>' for f in x.earned)
        if t.leak is not None and t.leak.turn == x.n:
            marks += f' <span class="tag amber">leak: {escape(t.leak.fact_id)}</span>'
        if x.n in cited:
            marks += f' <span class="tag">cited: {escape(", ".join(cited[x.n]))}</span>'
        turns.append(f'<div class="turn{" agent" if agent else ""}"><div class="who">'
                     f'<b>{"Agent" if agent else "Buyer"}</b>turn {x.n}</div>'
                     f'<div>{escape(x.text)}{marks}</div></div>')
    reasons = "".join(f"<li><b>{escape(s.skill.replace('_', ' '))} {s.score}/3</b> "
                      f"(turns {', '.join(map(str, s.evidence_turns))}): "
                      f"{escape(s.rationale)}</li>" for s in v.scores)
    reasons = f'<ul style="margin:12px 0 4px;padding-left:20px">{reasons}</ul>' if reasons else ""
    if t.error_detail:
        reasons += f'<p class="sub">Ended on turn {t.error_turn}: {escape(t.error_detail[:200])}</p>'
    return (f'<details id="run-{escape(t.run_id)}"><summary><code>{escape(t.run_id)}</code>'
            f'<span class="mono">{escape(t.agent_name)}</span>'
            f'<span style="color:var(--text2)">with {escape(v.buyer)}</span>'
            f'<span class="tag">{result}</span>{scores}</summary>'
            f'<div class="inside">{reasons}{"".join(turns)}</div></details>')


def render_html(d: ReportData) -> str:
    title = f"{d.scenario.product} Readiness Report"
    names = " and ".join(a.name for a in d.agents)
    buyers = sorted({v.buyer for v in d.runs})
    judges = ", ".join(d.scoring_judges) or "none yet"
    fake_note = ('<div class="note fake">Sample built from scripted FAKE conversations and '
                 'canned scores. It shows what the report looks like. It says nothing about '
                 'any agent.</div>') if d.is_fake else ""
    same_family = not d.scoring_judges or any(j.startswith("gemini") for j in d.scoring_judges)
    excluded = sum(a.excluded_errors + a.excluded_leaks for a in d.agents)
    # What an evaluator checks first, as four short facts, not a paragraph.
    trust = "".join(f'<div><span class="k">{k}</span>{v}</div>' for k, v in [
        ("Scored by", f"{escape(judges)}<br>"
                      + ('<span class="warn">Same model family as the agents</span>' if same_family
                         else "A different model family from the agents")),
        ("Checked against human labels", '<span class="warn">Not yet</span>'),
        ("Reveals and leaks judged by",
         "Keyword and phrase rules in code, no AI judge"
         if d.conversation_judge.startswith("none") else escape(d.conversation_judge)),
        ("Data", f"{d.total_runs} valid conversations, {excluded} excluded. All made up."),
    ])
    rows = "".join(f"<tr><td><b>{escape(label)}</b></td><td>{escape(text)}</td></tr>"
                   for label, text in d.comparison)
    comparison = (f'<div class="wrap"><table><thead><tr><th>Skill</th><th>Result</th></tr>'
                  f'</thead><tbody>{rows}</tbody></table></div>' if rows else
                  '<p class="sub">A comparison needs exactly two agents.</p>')
    # One headline finding: the skill with the widest gap between the two agents.
    finding = ""
    if len(d.agents) == 2:
        a, b = d.agents
        gaps = [(abs(x.mean - y.mean), x, y) for x, y in zip(a.skills, b.skills) if x.n and y.n]
        if gaps:
            gap, x, y = max(gaps, key=lambda g: g[0])
            if gap >= 0.5:
                hi, lo = ((a, x), (b, y)) if x.mean > y.mean else ((b, y), (a, x))
                finding = (f'<p class="finding"><b>Biggest difference: {escape(x.label)}.</b> '
                           f'{escape(hi[0].name)} averages {hi[1].mean:.1f} of 3 and '
                           f'{escape(lo[0].name)} averages {lo[1].mean:.1f}. '
                           'The other skills are close; see the side-by-side table.</p>')
    cost_rows = "".join(
        f"<tr><td class='mono'>{escape(a.name)}</td><td>{a.valid}</td>"
        f"<td>{'' if a.mean_seconds is None else f'{a.mean_seconds:.1f}s'}</td>"
        f"<td>{_money(a.mean_cost)}</td></tr>" for a in d.agents)
    outcome_rows = "".join(
        f"<tr><td class='mono'>{escape(a.name)}</td><td>"
        + (", ".join(f"{n} {escape(str(o).replace('_', ' '))}"
                     for o, n in sorted(a.outcomes.items())) or "none")
        + f"</td><td>{a.excluded_leaks} leak, {a.excluded_errors} error</td></tr>"
        for a in d.agents)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="claude:viewport-fit-sides" content="cover">
<title>{escape(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600&family=Newsreader:wght@500&display=swap" rel="stylesheet">
<style>{CSS}</style></head><body><main>
<div class="eyebrow">Sales agent readiness &middot; suite {escape(d.suite_id)}</div>
<h1>Is this agent ready to talk to buyers?</h1>
<p class="lede">{escape(names)} each sold {escape(d.scenario.product)} to the same
{len(buyers)} simulated buyers. Each buyer holds facts it shares only when the agent asks
the right question.</p>
{fake_note}
<div class="trust">{trust}</div>

<h2>Readiness</h2>
<p class="sub">Ready means an average of at least 2 of 3 on every skill, and at least 60% of
conversations ending in a meeting or follow-up. The dot is the average; the band is the
lowest to highest run.</p>
<div class="grid">{"".join(_agent_card(a, a.verdict == "Ready") for a in d.agents)}</div>
{finding}

<h2>Evidence</h2>
<p class="sub">Everything behind the scores. Open a section to check it.</p>

<details class="section"><summary>Side by side, every skill</summary><div class="inside">
<p class="sub">A difference only counts when one agent's worst run beats the other's best.
Otherwise it could be chance.</p>
{comparison}</div></details>

<details class="section"><summary>Where it went wrong
<span class="count">{len(d.failures)} low scores and excluded runs</span></summary>
<div class="inside"><p class="sub">Every skill scored under 2 and every excluded run, with the
run and the turn. Select a run to open the conversation.</p>
{_failure_rows(d.failures)}</div></details>

<details class="section" id="conversations"><summary>Every conversation
<span class="count">{len(d.runs)} runs, with the turns each score cites</span></summary>
<div class="inside">{"".join(_run_block(v) for v in d.runs)}</div></details>

<details class="section"><summary>Buyers and outcomes</summary><div class="inside">
<p class="sub">Buyers at {escape(d.scenario.buyer_company)}: {escape(", ".join(buyers))}.</p>
<div class="wrap"><table><thead><tr><th>Agent</th><th>Outcomes</th><th>Excluded</th></tr></thead>
<tbody>{outcome_rows}</tbody></table></div></div></details>

<details class="section"><summary>Cost and time
<span class="count">{_money(d.total_cost)} for the suite at paid prices</span></summary>
<div class="inside"><p class="sub">Measured, not estimated. Tokens are what the provider
reported for each call; dollars are what those tokens would cost at each provider's paid prices
(price tables read {PRICES_RETRIEVED}). These runs used the free tier, so nothing was billed.</p>
<div class="wrap"><table><thead><tr><th>Agent</th><th>Valid conversations</th>
<th>Time per conversation</th><th>Cost per conversation</th></tr></thead>
<tbody>{cost_rows}</tbody></table></div>
<div class="facts"><span>Whole suite: <b>{d.total_runs}</b> conversations,
<b>{d.total_seconds:.0f}s</b> of conversation time</span>
<span>Scoring: <b>{d.scoring_seconds:.0f}s</b>, <b>{_money(d.scoring_cost)}</b></span>
<span>Total: <b>{_money(d.total_cost)}</b></span></div></div></details>

<footer>Suite <code>{escape(d.suite_id)}</code> &middot; scorer {escape(d.scorer_version)}
&middot; scored by {escape(judges)} &middot; generated
{d.generated_at:%Y-%m-%d %H:%M %Z} &middot; synthetic data only</footer>
</main>
<script>
// A link to a run opens the sections around it, then the run itself.
function openTarget(){{
  var el = document.getElementById(location.hash.slice(1));
  if(!el) return;
  for(var n = el; n; n = n.parentElement) if(n.tagName === "DETAILS") n.open = true;
  el.scrollIntoView();
}}
addEventListener("hashchange", openTarget); openTarget();
</script></body></html>
"""
