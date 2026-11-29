# Sales Agent Readiness Harness

Tests AI sales agents against simulated buyers and reports how ready each agent is, skill by skill, the way a sales manager would evaluate a new rep.

> **Status: walking skeleton (Nov 29, 2026).** The conversation runner, buyers, agents and a fake-model demo work and are tested. Real models, the reveal gate, the leak check, scoring and the report are next. See [What's built](#whats-built). All names and data are made up.

## Quick start

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/). No API key and no network after install.

```bash
uv sync                      # install into .venv
uv run harness run --fake    # play one scripted conversation end to end
uv run pytest                # run the test suite (offline, deterministic)
```

Options:

```bash
uv run harness run --fake --persona marcus_lee_vp_finops --agent pitch_first
uv run harness run --fake --max-turns 2      # see the turn limit end a run
```

Personas: `dana_reyes_cfo`, `marcus_lee_vp_finops`, `jordan_kim_ap_manager`. Agents: `pitch_first`, `discovery_first`.

**Fake mode** replays a hand-written conversation through the real runner. It proves the plumbing works, not how good an agent is: the lines are fixed whichever `--agent` you pick.

## How a conversation runs

Plain code runs the conversation; models only write lines.

1. **The agent opens** (turn 1). Every line is a turn: odd turns are the agent, even turns are the buyer.
2. **The buyer replies in JSON:** `{"say": "...", "decision": null | "meeting_booked" | "follow_up" | "lost"}`. The outcome comes from the buyer's decision, never from the agent's claim.
3. The run ends when the buyer decides (`completed`), or at **turn 16** (`ended_turn_limit`, outcome `no_decision`).
4. Every model call has a **timeout** and **one retry**. If it fails again, the run ends cleanly as `ended_error`, recording **who** failed (agent or buyer), **how** (`timeout`, `bad_output`, `exception`) and **which turn**. A bug in the harness itself is caught too (`failed_by: harness`). The runner never raises and never hangs.

**Least privilege:** a buyer's prompt contains only the **cover lines** for its secrets (for example, "Budget's under review."), never a locked fact. The agent gets only public buyer details (name, role, company) and never sees the rubric.

## Scenario and buyers

The agent sells *Ledgerline* (invoice automation) to *Northbeam Freight* (a mid-size logistics company).

| Buyer | Voice | Hidden facts (2 each) |
|---|---|---|
| Dana Reyes, CFO | Brief, numbers-first | Budget frozen until Q3; payback must be under 6 months |
| Marcus Lee, VP Finance Ops | Friendly, detail-oriented | Piloting Tallyforge, which renews in 60 days; unhappy with how it handles exceptions |
| Jordan Kim, AP Manager | Enthusiastic, chatty | No budget authority; the real blocker is an IT security review |

Each buyer is a YAML file in `personas/`. Edit the wording there; the loader validates it.

## Code map

```
scenario.yaml          the shared sales situation
personas/*.yaml        one file per buyer: identity, voice, facts + cover lines + unlock hints
src/harness/
  models.py            data shapes: Turn, Transcript, RunStatus, Outcome, ErrorKind
  llm.py               the single doorway for model calls: LLMClient, FakeLLM, history_for
  personas.py          load and validate personas and the scenario
  buyer.py             buyer prompt (cover lines only) + JSON reply validation
  agents.py            Agent interface, PromptAgent, the two PRD agent prompts
  runner.py            run_conversation(): turns, limit, timeout, retry, clean failure
  fake_scripts.py      scripted FAKE conversations, one per buyer
  cli.py               `harness` command (thin wrapper)
tests/                 63 tests, all with FakeLLM
CHANGES.md             decision log: what, why, how verified, per stage
```

## What's built

| PRD requirement | Status |
|---|---|
| 1. Buyers keep secrets and identity | **Partly:** personas, cover-line-only prompts and a single identity source are tested. Reveal gate and leak check: Tuesday |
| 2. Pluggable agent, two versions | **Partly:** `Agent` interface + `pitch_first` / `discovery_first`. `HttpAgent`: later |
| 3. Code owns the conversation, never hangs | **Done:** normal end, turn limit, model error, timeout and garbage-output tests |
| 4. Per-skill scores + outcome | Outcome from the buyer's decision: done. Scorer: Wednesday |
| 5. Report | Not started |
| 6. Re-scoring with a dry run | Not started |
| 7. Cost and time | Latency per call and elapsed time per run are recorded. Tokens are `None` until real providers report them; no price table yet |
| 8. Safe logging | Not started (no logging yet). `error_detail` never holds transcript text |
| 9. Deterministic tests | **Done:** 63 tests, offline, no API key |

Real model providers aren't connected yet: `harness run` without `--fake` says so and exits with code 2.

## Exit codes

`0` clean run · `1` run ended in `ended_error` · `2` usage error.

## Design decisions

Every decision, with the alternative we rejected and how it was verified, is in [`CHANGES.md`](CHANGES.md). The product spec is the PRD (kept outside this repo).
