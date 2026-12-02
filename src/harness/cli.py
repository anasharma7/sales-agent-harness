"""Command line. Kept thin: it wires library pieces together and prints.

The code shape (library, service, app job) is decided Monday; everything
here could be called from any of them.
"""

import argparse
import itertools
import sys
import textwrap
from datetime import date, datetime
from pathlib import Path

from harness import __version__
from harness.agents import AGENT_KINDS, make_agent
from harness.buyer import Buyer
from harness.fake_scripts import SCRIPTS, CannedLLM, fake_llms
from harness.gate import KeywordGate, LLMRevealGate
from harness.leak import LLMLeakJudge
from harness.llm import (AGENT_BUYER_MODEL, GEMINI_RUNNER_TIMEOUT_S, GeminiLLM, LLMClient, client_for,
                         MeteredLLM, MissingKeyError)
from harness.models import Phase, Progress, RunStatus, Speaker, Step, Transcript
from harness.personas import Persona, load_personas, load_scenario
from harness.pricing import PRICES_RETRIEVED, cost_usd, total_cost_usd
from harness.personas import REPO_ROOT
from harness.report import build_report, render_html
from harness.showcase import build_showcase, render_showcase
from harness.labeling import (DEFAULT_SAMPLE, LabelError, build_labeling, format_agreement,
                              judge_labels, read_labels, render_labeling)
from harness.runner import DEFAULT_MAX_TURNS, DEFAULT_TIMEOUT_S, run_conversation
from harness.scorer import SCORER_VERSION, Scorer
from harness.settings import SettingsError, judge_model
from harness.store import RETENTION_DAYS, Store, default_db_path
from harness.suite import format_preview, run_suite, score_suite

REPORTS_DIR = REPO_ROOT / "reports"
SHOWCASE_PATH = REPO_ROOT / "showcase" / "index.html"
LABELS_DIR = REPO_ROOT / "labels"

FAKE_BANNER = ("=== FAKE MODE: scripted lines, no model calls. "
               "Shows the plumbing, not agent quality. ===")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness",
        description="Sales Agent Readiness Harness: test AI sales agents against simulated buyers.")
    parser.add_argument("--version", action="version", version=f"harness {__version__}")
    commands = parser.add_subparsers(dest="command")

    run = commands.add_parser("run", help="run one conversation and print the transcript")
    run.add_argument("--fake", action="store_true",
                     help="use scripted fake models (offline, no API key). "
                          "Without it, the run calls Gemini (needs GEMINI_API_KEY in .env)")
    run.add_argument("--offline-judges", action="store_true",
                     help="real agent and buyer, but no judge model: keyword reveal gate and "
                          "phrase-only leak check (use when the judge model is overloaded)")
    run.add_argument("--persona", default="dana_reyes_cfo", choices=sorted(SCRIPTS))
    run.add_argument("--agent", default="discovery_first", choices=AGENT_KINDS)
    run.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    run.add_argument("--timeout", type=float, default=None,
                     help=f"seconds allowed per model call (default {DEFAULT_TIMEOUT_S:.0f} with "
                          f"--fake, {GEMINI_RUNNER_TIMEOUT_S:.0f} for real runs)")
    run.add_argument("--leaky", action="store_true",
                     help="fake buyer blurts a fact nobody asked about on turn 2, to show the leak check")
    run.add_argument("--quiet", action="store_true",
                     help="real runs: don't print a progress line per model call")
    run.add_argument("--no-save", action="store_true", help="don't save the run to the database")
    _add_db_arg(run)

    suite = commands.add_parser(
        "suite", help="run every agent against every buyer, score the runs, write the report")
    suite.add_argument("--suite-id", default=None,
                       help="name for this suite; reuse a name to continue an interrupted suite")
    suite.add_argument("--runs", type=int, default=5,
                       help="valid conversations per agent-buyer pair (default 5)")
    suite.add_argument("--fake", action="store_true",
                       help="scripted conversations and canned scores (offline sample)")
    suite.add_argument("--offline-judges", action="store_true",
                       help="conversations use the keyword gate and phrase leak check "
                            "(no judge calls); scoring still uses the judge model")
    suite.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    suite.add_argument("--no-score", action="store_true", help="run conversations only")
    _add_scoring_args(suite)
    suite.add_argument("--out", type=Path, default=None, help="where to write the HTML report")
    _add_db_arg(suite)

    score = commands.add_parser("score", help="score a suite's runs, or preview a re-score")
    score.add_argument("--suite-id", default=None, help="default: the newest suite")
    score.add_argument("--fake", action="store_true", help="canned scores (offline)")
    score.add_argument("--dry-run", action="store_true",
                       help="score, print old vs. new, and save nothing")
    score.add_argument("--compare-to", default=None, metavar="VERSION",
                       help="with --dry-run: the saved scorer version to compare against")
    _add_scoring_args(score)
    _add_db_arg(score)

    report = commands.add_parser("report", help="write the HTML readiness report for a suite")
    report.add_argument("--suite-id", default=None, help="default: the newest suite")
    report.add_argument("--scorer-version", default=None,
                        help="default: the newest version that scored this suite")
    report.add_argument("--out", type=Path, default=None)
    _add_db_arg(report)

    showcase = commands.add_parser(
        "showcase", help="write the click-through showcase page for a suite")
    showcase.add_argument("--suite-id", default=None, help="default: the newest suite")
    showcase.add_argument("--scorer-version", default=None,
                          help="default: the newest version that scored this suite")
    showcase.add_argument("--out", type=Path, default=None,
                          help=f"default: {SHOWCASE_PATH.relative_to(REPO_ROOT)}")
    _add_db_arg(showcase)

    sheet = commands.add_parser(
        "label-sheet", help="write the page people use to score a sample of conversations")
    sheet.add_argument("--suite-id", default=None, help="default: the newest suite")
    sheet.add_argument("--n", type=int, default=DEFAULT_SAMPLE,
                       help=f"how many conversations to label (default {DEFAULT_SAMPLE})")
    sheet.add_argument("--out", type=Path, default=None,
                       help="default: labels/<suite>-sheet.html")
    _add_db_arg(sheet)

    agree = commands.add_parser(
        "agreement", help="compare people's labels with the judge and with each other")
    agree.add_argument("files", nargs="+", type=Path, help="CSV files downloaded from the sheet")
    agree.add_argument("--suite-id", default=None, help="default: the suite named in the files")
    agree.add_argument("--scorer-version", default=None,
                       help="default: the newest version that scored this suite")
    _add_db_arg(agree)

    show = commands.add_parser("show", help="print a saved run")
    show.add_argument("run_id")
    _add_db_arg(show)

    purge = commands.add_parser("purge", help="delete saved runs older than N days")
    purge.add_argument("--older-than", type=int, default=RETENTION_DAYS, metavar="DAYS",
                       help=f"default {RETENTION_DAYS}")
    purge.add_argument("--dry-run", action="store_true",
                       help="only count what would be deleted")
    _add_db_arg(purge)
    return parser


def _add_scoring_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--scorer-version", default=SCORER_VERSION,
                   help=f"label saved with every score (default {SCORER_VERSION}); "
                        "a re-score uses a new label and never overwrites")
    p.add_argument("--timeout", type=float, default=None,
                   help="seconds allowed per model call")


def _add_db_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("--db", type=Path, default=None,
                   help="SQLite file (default: $HARNESS_DB or data/harness.db)")


def format_transcript(t: Transcript, persona: Persona) -> str:
    """Human-readable transcript. Name and role come from the persona record."""
    lines = []
    for turn in t.turns:
        who = f"Agent ({t.agent_name})" if turn.speaker is Speaker.AGENT else persona.label
        retry = "  [retried]" if turn.attempts > 1 else ""
        leak = (f"  [LEAK: {t.leak.fact_id}]"
                if t.leak is not None and t.leak.turn == turn.n else "")
        earned = f"  [EARNS: {', '.join(turn.earned)}]" if turn.earned else ""
        head = f"Turn {turn.n} · {who}:{retry}{earned}{leak}"
        lines.append(head)
        lines.append(textwrap.fill(turn.text, width=88,
                                   initial_indent="    ", subsequent_indent="    "))
    return "\n".join(lines)


def format_summary(t: Transcript, on: date | None = None) -> str:
    """`on` is the date the run happened, which decides the price band."""
    rows = [
        ("Status", t.status),
        ("Outcome", t.outcome or ("none (buyer leaked: run excluded)"
                                  if t.leak else "none (run errored)")),
        ("Turns", len(t.turns)),
        ("Elapsed", f"{t.elapsed_s:.2f}s"),
    ]
    earned = t.earned_facts()
    rows.append(("Earned", ", ".join(f"{fid} (turn {n})" for fid, n in earned.items())
                 if earned else "none"))
    if t.leak:
        how = f"phrase '{t.leak.phrase}'" if t.leak.phrase else "judge"
        rows += [("Leak", f"locked fact '{t.leak.fact_id}' spoken on turn {t.leak.turn} "
                          f"(caught by {how})")]
    if t.error_kind:
        rows += [("Failed by", t.failed_by or "harness"), ("Error", t.error_kind),
                 ("Error turn", t.error_turn), ("Detail", t.error_detail)]
    tokens = [x for turn in t.turns
              for x in (turn.input_tokens, turn.output_tokens, turn.thought_tokens)]
    rows.append(("Tokens", "unknown (not reported)" if None in tokens or not tokens
                 else f"{sum(tokens)} (in+out+thinking)"))
    day = on or date.today()
    costs = [cost_usd(turn.model, turn.input_tokens, turn.output_tokens,
                      turn.thought_tokens, day) for turn in t.turns]
    ju = t.judge_usage
    if ju is not None:
        judge_tokens = (ju.input_tokens, ju.output_tokens, ju.thought_tokens)
        rows.append(("Judge", f"{ju.calls} call(s) to {t.judge_model}, "
                     + ("tokens unknown" if None in judge_tokens
                        else f"{sum(judge_tokens)} tokens")
                     + f", {ju.latency_s:.1f}s (of which {ju.wait_s:.0f}s rate-limit wait)"))
        if ju.calls:   # the judge is part of what a conversation costs
            costs.append(cost_usd(t.judge_model, *judge_tokens, day))
    cost = total_cost_usd(costs)
    rows.append(("Cost", "unknown (no tokens or price)" if cost is None else
                 f"${cost:.6f} at Gemini paid prices (table of {PRICES_RETRIEVED}), "
                 + ("judge calls included" if ju is not None and ju.calls else "no judge calls")
                 + "; free tier, so $0 billed"))
    return "\n".join(f"{label + ':':<11} {value}" for label, value in rows)


STEP_LABELS = {Step.AGENT: "agent", Step.GATE: "reveal gate",
               Step.BUYER: "buyer", Step.LEAK_CHECK: "leak check"}


def format_progress(e: Progress) -> str:
    """One progress report as text: ids, counts and timings, never what was said.

    A START has no newline, so the result of the call lands on the same line:
        turn  2 · reveal gate ... 20.0s, 240 tokens, earned budget_frozen_q3
    """
    if e.phase is Phase.START:
        return f"  turn {e.turn:>2} · {STEP_LABELS[e.step]} ..."
    if e.phase is Phase.FAILED:
        return f" FAILED ({e.error_kind}) after {e.seconds:.1f}s\n"
    parts = [f"{e.seconds:.1f}s",
             "tokens unknown" if e.tokens is None else
             "no model call" if e.tokens == 0 else f"{e.tokens} tokens"]
    if e.wait_s >= 1:
        parts.append(f"waited {e.wait_s:.0f}s on rate limits")
    if e.attempts and e.attempts > 1:
        parts.append("retried")
    if e.earned:
        parts.append(f"earned {', '.join(e.earned)}")
    if e.decision:
        parts.append(f"decision {e.decision}")
    if e.leak_fact:
        parts.append(f"LEAK {e.leak_fact}")
    return " " + ", ".join(parts) + "\n"


def print_progress(e: Progress) -> None:
    """Progress goes to stderr, so stdout stays the transcript and summary only."""
    sys.stderr.write(format_progress(e))
    sys.stderr.flush()   # show it now: the point is to see a slow call while it's running


def real_llms(offline_judges: bool) -> tuple[LLMClient, LLMClient, MeteredLLM | None]:
    """(agent_llm, buyer_llm, judge_llm) for a real run. The judge is None with
    --offline-judges. The judge model is read once here, from the setting.

    Kept as one small function so tests can swap in fake models for the whole run.
    """
    agent_llm = GeminiLLM.from_env(AGENT_BUYER_MODEL)
    buyer_llm = GeminiLLM.from_env(AGENT_BUYER_MODEL)
    judge_llm = None if offline_judges else MeteredLLM(client_for(judge_model()))
    return agent_llm, buyer_llm, judge_llm


def real_banner(agent_llm: LLMClient, judge_llm: MeteredLLM | None) -> str:
    judge = (f"judge: {judge_llm.model} (reveal gate, leak check)" if judge_llm is not None
             else "judge: OFFLINE (keyword reveal gate, phrase-only leak check)")
    return (f"=== REAL MODE: Gemini API. agent and buyer: "
            f"{getattr(agent_llm, 'model', 'unknown')} · {judge} ===")


def cmd_run(args: argparse.Namespace) -> int:
    if args.fake and args.offline_judges:
        print("--offline-judges only applies to real runs; --fake is already offline.",
              file=sys.stderr)
        return 2
    if args.leaky and not args.fake:
        print("--leaky plants a scripted leak, so it only works with --fake.", file=sys.stderr)
        return 2

    scenario = load_scenario()
    persona = load_personas()[args.persona]
    gate, leak_judge = None, None   # None = the runner's offline defaults
    if args.fake:
        agent_llm, buyer_llm = fake_llms(persona.id, leaky=args.leaky)
        banner, timeout_s = FAKE_BANNER, args.timeout or DEFAULT_TIMEOUT_S
    else:
        try:
            agent_llm, buyer_llm, judge_llm = real_llms(args.offline_judges)
        except (MissingKeyError, SettingsError) as e:
            # A setup problem, not a failed run: say what to fix, no traceback.
            print(f"Can't start a real run: {e}\n"
                  "Use --fake for the offline scripted demo.", file=sys.stderr)
            return 2
        if judge_llm is not None:   # one judge client for both roles: one model, one meter
            gate, leak_judge = LLMRevealGate(judge_llm), LLMLeakJudge(judge_llm)
        else:
            gate = KeywordGate()
        banner = real_banner(agent_llm, judge_llm)
        # Longer than the client's 270 s rate-limit budget, so a quota wait isn't a "hang".
        timeout_s = args.timeout or GEMINI_RUNNER_TIMEOUT_S

    agent = make_agent(args.agent, scenario, agent_llm,
                       buyer_name=persona.name, buyer_role=persona.role)
    buyer = Buyer(persona, scenario, buyer_llm)

    print(banner)
    print(f"Scenario:  {scenario.product} -> {scenario.buyer_company}")
    print(f"Agent:     {agent.name}")
    print(f"Buyer:     {persona.label}")
    if not args.fake:
        print("Calling Gemini one call at a time; rate limits can make this take minutes...",
              file=sys.stderr, flush=True)

    t = run_conversation(agent, buyer, max_turns=args.max_turns, call_timeout_s=timeout_s,
                         gate=gate, leak_judge=leak_judge,
                         # Fake runs finish instantly, so only real runs report progress.
                         on_event=None if args.fake or args.quiet else print_progress)

    print(f"Run:       {t.run_id}\n")
    print(format_transcript(t, persona))
    print()
    print(format_summary(t))
    if not args.no_save:
        with Store(args.db) as store:
            store.save_transcript(t)
            print(f"\nSaved run {t.run_id} to {store.path}")
    # Non-zero exit lets scripts/CI spot failed runs: errors and leaks both fail the test.
    return 1 if t.status in (RunStatus.ENDED_ERROR, RunStatus.ENDED_LEAK) else 0


def real_scorer_llm() -> LLMClient:
    """The judge client that scores conversations. One small function so tests can swap it."""
    return client_for(judge_model())


def _newest_suite(store: Store) -> str | None:
    suites = store.suites()
    return suites[0][0] if suites else None


def _write_report(store: Store, suite_id: str, scorer_version: str, out: Path | None) -> Path:
    data = build_report(store, suite_id=suite_id, scorer_version=scorer_version,
                        personas=load_personas(), scenario=load_scenario())
    path = out or REPORTS_DIR / f"{suite_id}.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_html(data), encoding="utf-8")
    return path


def _score(store: Store, args: argparse.Namespace, suite_id: str, fake: bool) -> int:
    """Score a suite (or preview a re-score). Returns an exit code."""
    try:
        llm = CannedLLM() if fake else real_scorer_llm()
    except (MissingKeyError, SettingsError) as e:
        print(f"Can't score: {e}", file=sys.stderr)
        return 2
    scorer = Scorer(llm, load_scenario(), version=args.scorer_version)
    dry_run = getattr(args, "dry_run", False)
    compare_to = getattr(args, "compare_to", None)
    print(f"Scoring suite {suite_id} with scorer {scorer.version} "
          f"(judge: {scorer.judge_model}), one conversation at a time...")
    result = score_suite(
        store, scorer, load_personas(), suite_id=suite_id, dry_run=dry_run,
        compare_to=compare_to,
        timeout_s=args.timeout or (DEFAULT_TIMEOUT_S if fake else GEMINI_RUNNER_TIMEOUT_S))
    if dry_run:
        print(format_preview(result, scorer.version, compare_to))
    else:
        print(f"Scored {result.scored} conversation(s); {result.already} already had "
              f"{scorer.version} scores; {len(result.failed)} could not be scored.")
    if result.stopped_by_quota:
        again = ("a dry run saves nothing, so it starts over" if dry_run
                 else "it continues where it stopped")
        print("Stopped: the judge model's daily free-tier limit is used up. Run the same "
              f"command again tomorrow; {again}.", file=sys.stderr)
    return 1 if result.failed else 0


def cmd_suite(args: argparse.Namespace) -> int:
    if args.runs < 1:
        print("--runs must be at least 1", file=sys.stderr)
        return 2
    scenario, personas = load_scenario(), load_personas()
    suite_id = args.suite_id or f"suite-{datetime.now():%Y%m%d-%H%M%S}"
    gate, leak_judge = None, None
    if args.fake:
        timeout_s = args.timeout or DEFAULT_TIMEOUT_S
        print(FAKE_BANNER)
    else:
        try:
            agent_llm, buyer_llm, judge_llm = real_llms(args.offline_judges)
        except (MissingKeyError, SettingsError) as e:
            print(f"Can't start a real suite: {e}\nUse --fake for the offline sample.",
                  file=sys.stderr)
            return 2
        if judge_llm is not None:
            gate, leak_judge = LLMRevealGate(judge_llm), LLMLeakJudge(judge_llm)
        else:
            gate = KeywordGate()
        timeout_s = args.timeout or GEMINI_RUNNER_TIMEOUT_S
        print(real_banner(agent_llm, judge_llm))

    def run_one(persona: Persona, kind: str) -> Transcript:
        if args.fake:   # a fresh script per conversation: FakeLLM replays each line once
            a_llm, b_llm = fake_llms(persona.id)
        else:
            a_llm, b_llm = agent_llm, buyer_llm
        agent = make_agent(kind, scenario, a_llm, buyer_name=persona.name,
                           buyer_role=persona.role)
        return run_conversation(agent, Buyer(persona, scenario, b_llm),
                                max_turns=args.max_turns, call_timeout_s=timeout_s,
                                gate=gate, leak_judge=leak_judge)

    total = len(personas) * len(AGENT_KINDS) * args.runs
    print(f"Suite {suite_id}: {len(AGENT_KINDS)} agents x {len(personas)} buyers x "
          f"{args.runs} runs = {total} conversations, one after another.")
    with Store(args.db) as store:
        result = run_suite(store, suite_id=suite_id, personas=list(personas.values()),
                           agent_kinds=AGENT_KINDS, runs=args.runs, run_one=run_one)
        print(f"Conversations: {result.valid} new valid, {result.skipped} already saved, "
              f"{result.excluded} excluded.")
        for pair in result.short:
            print(f"  short: {pair}", file=sys.stderr)
        if result.stopped_by_quota:
            print("Stopped: a model's daily free-tier limit is used up. Run the same command "
                  f"with --suite-id {suite_id} tomorrow to continue.", file=sys.stderr)
        code = 0
        if not args.no_score:
            code = _score(store, args, suite_id, args.fake)
        path = _write_report(store, suite_id, args.scorer_version, args.out)
    print(f"\nReport: {path}")
    return 1 if (result.short or result.stopped_by_quota) else code


def cmd_score(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        suite_id = args.suite_id or _newest_suite(store)
        if suite_id is None:
            print("No suite saved yet. Run `harness suite` first.", file=sys.stderr)
            return 2
        return _score(store, args, suite_id, args.fake)


def cmd_showcase(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        suite_id = args.suite_id or _newest_suite(store)
        if suite_id is None or not store.list_runs(suite_id=suite_id):
            print("No such suite saved. Run `harness suite` first.", file=sys.stderr)
            return 2
        versions = store.scorer_versions(suite_id)
        version = args.scorer_version or (versions[-1] if versions else SCORER_VERSION)
        data = build_showcase(store, suite_id=suite_id, scorer_version=version,
                              personas=load_personas(), scenario=load_scenario())
    path = args.out or SHOWCASE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_showcase(data), encoding="utf-8")
    print(f"Showcase for suite {suite_id} (scorer {version}, "
          f"{len(data['runs'])} scored conversations): {path}")
    return 0


def cmd_label_sheet(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        suite_id = args.suite_id or _newest_suite(store)
        if suite_id is None or not store.list_runs(suite_id=suite_id):
            print("No such suite saved. Run `harness suite` first.", file=sys.stderr)
            return 2
        data = build_labeling(store, suite_id=suite_id, n=args.n,
                              personas=load_personas(), scenario=load_scenario())
    if not data["items"]:
        print(f"Suite {suite_id} has no conversations that can be scored.", file=sys.stderr)
        return 2
    path = args.out or LABELS_DIR / f"{suite_id}-sheet.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_labeling(data), encoding="utf-8")
    print(f"Labeling sheet for suite {suite_id} ({len(data['items'])} conversations, "
          f"agent names and judge scores hidden): {path}")
    return 0


def cmd_agreement(args: argparse.Namespace) -> int:
    try:
        people = [read_labels(path) for path in args.files]
    except (LabelError, OSError) as e:
        print(f"Can't read the labels: {e}", file=sys.stderr)
        return 2
    suites = {p.suite_id for p in people}
    suite_id = args.suite_id or (suites.pop() if len(suites) == 1 else None)
    if suite_id is None:
        print(f"The files name different suites ({sorted(map(str, suites))}); "
              "pass --suite-id.", file=sys.stderr)
        return 2
    with Store(args.db) as store:
        known = {r.transcript.run_id for r in store.list_runs(suite_id=suite_id)}
        for p in people:
            strays = sorted({run_id for run_id, _ in p.scores} - known)
            if strays:
                print(f"{p.name}'s file labels runs that aren't in suite {suite_id}: "
                      f"{strays[:3]}", file=sys.stderr)
                return 2
        versions = store.scorer_versions(suite_id)
        version = args.scorer_version or (versions[-1] if versions else SCORER_VERSION)
        judge = judge_labels(store, suite_id, version)
    if not judge.scores:
        print(f"Suite {suite_id} has no {version} scores. Run `harness score` first.",
              file=sys.stderr)
        return 2
    print(f"Suite {suite_id}. Columns: same = same score; within 1 = at most 1 apart; "
          "same side = both pass (2+) or both fail;\ngap = first minus second, on average; "
          "kappa = weighted agreement beyond chance (1 perfect, 0 chance).\n")
    blocks = [format_agreement(p, judge) for p in people]
    # Python idiom: itertools.combinations gives every pair once, like a nested i<j loop.
    blocks += [format_agreement(a, b) for a, b in itertools.combinations(people, 2)]
    print("\n\n".join(blocks))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        suite_id = args.suite_id or _newest_suite(store)
        if suite_id is None or not store.list_runs(suite_id=suite_id):
            print("No such suite saved. Run `harness suite` first.", file=sys.stderr)
            return 2
        versions = store.scorer_versions(suite_id)
        version = args.scorer_version or (versions[-1] if versions else SCORER_VERSION)
        path = _write_report(store, suite_id, version, args.out)
    print(f"Report for suite {suite_id} (scorer {version}): {path}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    with Store(args.db) as store:
        try:
            saved = store.load_run(args.run_id)
        except KeyError as e:
            print(e.args[0], file=sys.stderr)
            return 2
    t = saved.transcript
    persona = load_personas()[t.persona_id]
    print(f"Run:       {t.run_id}  (saved {saved.created_at:%Y-%m-%d %H:%M} UTC)")
    print(f"Agent:     {t.agent_name}")
    print(f"Buyer:     {persona.label}\n")
    print(format_transcript(t, persona))
    print()
    print(format_summary(t, saved.created_at.date()))
    return 0


def cmd_purge(args: argparse.Namespace) -> int:
    if args.older_than < 1:
        print("--older-than must be at least 1 day", file=sys.stderr)
        return 2
    with Store(args.db) as store:
        count = store.purge(args.older_than, dry_run=args.dry_run)
        path = store.path
    verb = "Would delete" if args.dry_run else "Deleted"
    print(f"{verb} {count} run(s) older than {args.older_than} days from {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    if args.command == "suite":
        return cmd_suite(args)
    if args.command == "score":
        return cmd_score(args)
    if args.command == "report":
        return cmd_report(args)
    if args.command == "showcase":
        return cmd_showcase(args)
    if args.command == "label-sheet":
        return cmd_label_sheet(args)
    if args.command == "agreement":
        return cmd_agreement(args)
    if args.command == "show":
        return cmd_show(args)
    if args.command == "purge":
        return cmd_purge(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
