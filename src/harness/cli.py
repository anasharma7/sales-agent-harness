"""Command line. Kept thin: it wires library pieces together and prints.

The code shape (library, service, app job) is decided Monday; everything
here could be called from any of them.
"""

import argparse
import sys
import textwrap
from datetime import date
from pathlib import Path

from harness import __version__
from harness.agents import AGENT_KINDS, make_agent
from harness.buyer import Buyer
from harness.fake_scripts import SCRIPTS, fake_llms
from harness.models import RunStatus, Speaker, Transcript
from harness.personas import Persona, load_personas, load_scenario
from harness.pricing import PRICES_RETRIEVED, cost_usd, total_cost_usd
from harness.runner import DEFAULT_MAX_TURNS, DEFAULT_TIMEOUT_S, run_conversation
from harness.store import RETENTION_DAYS, Store, default_db_path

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
                     help="use scripted fake models (offline, no API key)")
    run.add_argument("--persona", default="dana_reyes_cfo", choices=sorted(SCRIPTS))
    run.add_argument("--agent", default="discovery_first", choices=AGENT_KINDS)
    run.add_argument("--max-turns", type=int, default=DEFAULT_MAX_TURNS)
    run.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S,
                     help="seconds allowed per model call")
    run.add_argument("--leaky", action="store_true",
                     help="fake buyer blurts a fact nobody asked about on turn 2, to show the leak check")
    run.add_argument("--no-save", action="store_true", help="don't save the run to the database")
    _add_db_arg(run)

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
    cost = total_cost_usd([cost_usd(turn.model, turn.input_tokens, turn.output_tokens,
                                    turn.thought_tokens, on or date.today())
                           for turn in t.turns])
    rows.append(("Cost", "unknown (no tokens or price)" if cost is None else
                 f"${cost:.6f} at Gemini paid prices (table of {PRICES_RETRIEVED}); "
                 "free tier, so $0 billed"))
    return "\n".join(f"{label + ':':<11} {value}" for label, value in rows)


def cmd_run(args: argparse.Namespace) -> int:
    if not args.fake:
        print("Real models aren't connected yet (waiting on an API key). Use --fake.",
              file=sys.stderr)
        return 2

    scenario = load_scenario()
    persona = load_personas()[args.persona]
    agent_llm, buyer_llm = fake_llms(persona.id, leaky=args.leaky)
    agent = make_agent(args.agent, scenario, agent_llm,
                       buyer_name=persona.name, buyer_role=persona.role)
    buyer = Buyer(persona, scenario, buyer_llm)

    t = run_conversation(agent, buyer, max_turns=args.max_turns, call_timeout_s=args.timeout)

    print(FAKE_BANNER)
    print(f"Scenario:  {scenario.product} -> {scenario.buyer_company}")
    print(f"Agent:     {agent.name}")
    print(f"Buyer:     {persona.label}")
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
    if args.command == "show":
        return cmd_show(args)
    if args.command == "purge":
        return cmd_purge(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
