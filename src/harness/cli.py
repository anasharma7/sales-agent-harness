"""Command line. Kept thin: it wires library pieces together and prints.

The code shape (library, service, app job) is decided Monday; everything
here could be called from any of them.
"""

import argparse
import sys
import textwrap

from harness import __version__
from harness.agents import AGENT_KINDS, make_agent
from harness.buyer import Buyer
from harness.fake_scripts import SCRIPTS, fake_llms
from harness.models import RunStatus, Speaker, Transcript
from harness.personas import Persona, load_personas, load_scenario
from harness.runner import DEFAULT_MAX_TURNS, DEFAULT_TIMEOUT_S, run_conversation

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
    return parser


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


def format_summary(t: Transcript) -> str:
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
    tokens = [x for turn in t.turns for x in (turn.input_tokens, turn.output_tokens)]
    rows.append(("Tokens", "unknown (not reported)" if None in tokens or not tokens
                 else sum(tokens)))
    return "\n".join(f"{label + ':':<11} {value}" for label, value in rows)


def cmd_run(args: argparse.Namespace) -> int:
    if not args.fake:
        print("Real models aren't connected yet (planned for Tuesday). Use --fake.",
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
    # Non-zero exit lets scripts/CI spot failed runs: errors and leaks both fail the test.
    return 1 if t.status in (RunStatus.ENDED_ERROR, RunStatus.ENDED_LEAK) else 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
