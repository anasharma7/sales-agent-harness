# Sales Agent Readiness Harness

Tests AI sales agents against simulated buyers and reports how ready each agent is, skill by skill, the way a sales manager would evaluate a new rep.

> **Status (Dec 1, 2026):** the whole loop works end to end: run a suite of conversations, score them, and get an HTML readiness report (`uv run harness suite`). Conversations and scoring run on Gemini's free tier. **The scorer is not yet validated against human labels**, and suites so far use the offline keyword gate because the default judge model allows only 20 requests a day. See [What's built](#whats-built). All names and data are made up.

## Sample reports

GitHub shows these HTML files as source code. To see them as pages, open [`index.html`](index.html) from a clone: one page with a tab for every piece of work (trial map, showcase, readiness report, position memo, progress update, earlier report versions). A hosted copy is at https://claude.ai/artifact/TjLYURt2trXyGsEij2JFLh (private; ask Ana for access). Each tab has its own address, such as `#report` or `#memo`.

The memo and progress update are written in Markdown; `uv run python scripts/build_docs.py` rebuilds their web copies and the one-page PDF (needs pandoc, and Chrome for the PDF).

- [`showcase/index.html`](showcase/index.html): the click-through showcase. Meet the buyers, step through a real call turn by turn, see how it was scored, then the verdict. Built from the same 30 real conversations. Open it with a double-click, or rebuild it with `uv run harness showcase --suite-id real-dec01b`.
- [`labels/real-dec01b-sheet.html`](labels/real-dec01b-sheet.html): the labeling sheet for the human check. Two people score the same 20 conversations without seeing the judge's scores or the agent's name, then `uv run harness agreement <a.csv> <b.csv>` compares them with the judge.
- [`reports/real-dec01b.html`](reports/real-dec01b.html): a real suite (2 agents x 3 buyers x 5 runs, 30 conversations on Gemini, Dec 1). Scored with scorer v3 by `openai/gpt-oss-120b` on Groq, a different model family from the agents. Not yet validated against human labels. The same suite under the earlier scorers: [`v1`](reports/real-dec01b-v1.html) (`gemini-3.5-flash-lite`) and [`v2`](reports/real-dec01b-v2.html).
- [`reports/sample-fake.html`](reports/sample-fake.html): the same page built offline from scripted conversations and canned scores. Shows the layout only.

Open either file in a browser.

## Quick start

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/). The fake demo and the tests need no API key and no network after install.

```bash
uv sync                      # install into .venv
uv run harness run --fake    # play one scripted conversation end to end (offline)
uv run harness run           # one REAL conversation on Gemini (needs GEMINI_API_KEY in .env)
uv run harness suite --fake --runs 2              # offline sample: full suite, canned scores, HTML report
uv run harness suite --offline-judges --runs 5    # REAL suite: 2 agents x 3 buyers x 5, scored, HTML report
uv run pytest                # run the test suite (offline, deterministic)
uv run pytest -m live        # opt-in: one real Gemini call per model (needs GEMINI_API_KEY in .env)
```

Options:

```bash
uv run harness run --fake --persona marcus_lee_vp_finops --agent pitch_first
uv run harness run --fake --max-turns 2      # see the turn limit end a run
uv run harness run --fake --leaky            # buyer blurts a fact nobody asked about: caught at turn 2, exit 1
uv run harness run --persona marcus_lee_vp_finops --agent pitch_first   # a real run, other buyer and agent
uv run harness run --offline-judges          # real agent and buyer, no judge model (see below)
uv run harness show <run_id>                 # print a saved run
uv run harness report                        # rebuild the HTML report for the newest suite (reports/<suite>.html)
uv run harness score --scorer-version v2 --dry-run --compare-to v1   # re-score preview: old vs. new, saves nothing
uv run harness suite --suite-id NAME --runs 5   # reuse a name to continue a suite that was interrupted
uv run harness purge --dry-run               # count runs older than 30 days (drop --dry-run to delete)
```

Every run is saved to `data/harness.db` (SQLite, git-ignored). Use `--no-save` to skip, or `--db PATH` / `HARNESS_DB` to use another file.

```bash```

Personas: `dana_reyes_cfo`, `marcus_lee_vp_finops`, `jordan_kim_ap_manager`. Agents: `pitch_first`, `discovery_first`.

**Real mode** (no `--fake`) uses `gemini-3.5-flash-lite` for the agent and the buyer, and the judge model for the reveal gate and the leak check. Calls run one at a time and each may wait up to 270 s on rate limits, so one conversation can take minutes. The summary shows the judge's calls, tokens and waiting time, and the cost includes them. If the key is missing or the judge setting has no price, the command says what to fix and exits with code 2 before any call.

**`--offline-judges`** is the fallback for when the judge model is overloaded: the agent and buyer are still real, but the reveal gate is the keyword rule and the leak check is phrases only, so no judge model is called. The run records no judge model. Never mix such runs into a suite that used a judge.

**Progress lines.** A real run prints one line per model call to stderr while it runs (`turn  2 · reveal gate ... 20.0s, 240 tokens, earned budget_frozen_q3`): timings, tokens and fact ids, never what was said. `--quiet` turns them off. The transcript and summary still print to stdout at the end.

**Fake mode** replays a hand-written conversation through the real runner, reveal gate and leak check. It proves the plumbing works, not how good an agent is: the lines are fixed whichever `--agent` you pick. Each buyer reveals a fact only right after the agent's question earned it.

## How a conversation runs

Plain code runs the conversation; models only write lines.

1. **The agent opens** (turn 1). Every line is a turn: odd turns are the agent, even turns are the buyer.
2. **The buyer replies in JSON:** `{"say": "...", "decision": null | "meeting_booked" | "follow_up" | "lost"}`. The outcome comes from the buyer's decision, never from the agent's claim.
3. The run ends when the buyer decides (`completed`), or at **turn 16** (`ended_turn_limit`, outcome `no_decision`).
4. Every model call has a **timeout** and **one retry**. If it fails again, the run ends cleanly as `ended_error`, recording **who** failed (agent or buyer), **how** (`timeout`, `bad_output`, `exception`) and **which turn**. A bug in the harness itself is caught too (`failed_by: harness`). The runner never raises and never hangs.
5. **Before each buyer turn, the reveal gate** reads the agent's latest line and decides which locked facts it earned. Earned facts stay unlocked for the rest of the run, are recorded on the agent turn that earned them (`[EARNS: budget_frozen_q3]`), and only then reach the buyer's prompt.
6. **Every buyer line is leak-checked** before its decision counts. A locked fact spoken aloud ends the run as `ended_leak`: a harness failure, blamed on the buyer, outcome `None`, so it's excluded from the agent's scores and re-run. The record holds the fact id, the turn and how it was caught, never the line itself.

**Least privilege:** a buyer's prompt contains only the **cover lines** for its secrets (for example, "Budget's under review."), never a locked fact. The agent gets only public buyer details (name, role, company) and never sees the rubric.

**Reveal gate** (`gate.py`) decides topic only (did the agent ask about this area?); question quality is the scorer's job.
- **`KeywordGate` (default, offline):** the line must be a question and name one of the fact's `unlock_keywords`. Deterministic, used in fake mode and tests. Easy to game by spraying topic questions, which is why real runs should use the LLM gate.
- **`LLMRevealGate` (real runs, the default without `--fake`):** one model call per buyer turn returns `{"unlocked": [fact ids]}`. It sees each locked fact's id and `unlock_hint`, never the secret. If it fails twice, the run ends as a harness `ended_error`.

**Leak check, two layers** (`leak.py`):
- **Phrases (always on, deterministic):** each fact lists `leak_phrases` in its YAML (Dana's frozen budget: `frozen`, `freeze`, `Q3`, `third quarter`). A whole-word, case-insensitive match on a *locked* fact is a leak; on an unlocked fact it's an earned reveal. The loader rejects a phrase that appears in any cover line (or none that appears in its own fact), so the safe line can never be flagged.
- **Judge (optional, for paraphrases):** one model call per buyer line returns `{"leaked": [fact ids]}` for the locked facts only. Runs only when phrases found nothing. On in real runs (off with `--fake` and `--offline-judges`). If it fails twice, the run ends as a harness `ended_error`, not a buyer failure.

## Models and cost

All model calls go to the **Gemini API free tier** (Google AI Studio key in `.env` as `GEMINI_API_KEY`; `.env` is git-ignored).

| Role | Model |
|---|---|
| Agents and buyers | `gemini-3.5-flash-lite` |
| Judge: scorer, reveal gate, leak check | `gemini-3.8-flash` by default; a setting: `HARNESS_JUDGE_MODEL` (env or `.env`). `gemini-3.6-flash` is the agreed fallback |
| Judge from a second family (optional) | `HARNESS_JUDGE_MODEL=openai/gpt-oss-120b` on Groq's free plan; needs `GROQ_API_KEY` in `.env`. Built Dec 1, not yet run against the real API |

**One judge per suite.** Read the judge setting once when a suite starts. Every run records its judge model, and every score records the model that produced it. The store refuses a run whose judge differs from earlier runs in the same suite, and a score whose judge differs from other scores in the same suite and `scorer_version`. To switch judges, start a new suite or a new `scorer_version`, never a mix.

**The judge is the same model family as the agents and buyers.** A judge from another family would reduce the risk of it favoring text written the way it writes; we accept that risk because no other key is available, and the memo says so.

**Free-tier data:** Google may use free-tier prompts and responses to improve its products. All data in this repo is made up.

`GeminiLLM` (`llm.py`) calls Google's Interactions API (`POST /v1beta/interactions`, `Api-Revision: 2026-05-20`) over plain HTTPS:
- **One call at a time** across the whole process, rate-limit waits included.
- **Two time budgets, kept apart** (constants at the top of the Gemini section in `llm.py`):
  - **60 s per HTTP request** (`GEMINI_REQUEST_TIMEOUT_S`). A stuck request or network error fails at once with `GeminiError`, with no backoff; the runner's own single retry still applies.
  - **270 s per call** (`GEMINI_DEADLINE_S`), used only to wait out rate limits and overload (429/5xx): Google's `Retry-After` if sent, else 2 s doubling to 60 s, up to 6 attempts. A retry starts only if its wait plus a full 60 s request still fits, so a call never runs past 270 s.
  - Real runs give the runner a per-call timeout of **300 s** (`GEMINI_RUNNER_TIMEOUT_S`), above the deadline, so a quota wait is never mistaken for a hung model. Bad requests (400/401/403/404) fail at once.
- **Real token counts** from each response: input, output and thinking. A missing count stays unknown; it's never estimated.

**Cost** = those token counts × Gemini's **paid** prices from a dated table (`pricing.py`, read from aistudio.google.com/docs/pricing on 2026-11-30), priced for the date of the run. Thinking tokens are billed at the output price. We run on the free tier, so $0 is actually billed; the figure shows what the paid tier would cost. Unknown tokens or an unpriced model show "unknown", never a partial total.

| Model | Input / 1M tokens | Output (incl. thinking) / 1M |
|---|---|---|
| `gemini-3.8-flash` | $0.75 to 2026-12-31, then $1.50 | $3.75 to 2026-12-31, then $7.50 |
| `gemini-3.6-flash` (fallback judge) | $0.75 to 2026-12-31, then $1.50 | $3.75 to 2026-12-31, then $7.50 |
| `gemini-3.5-flash-lite` | $0.30 | $2.50 |

## Where data lives

`store.py` is the only module that writes SQL. Three tables:

| Table | Holds | Rules |
|---|---|---|
| `runs` | one row per conversation: agent, buyer, status, outcome, error and leak fields, `suite_id` | A run and its turns are saved in one transaction; saving the same `run_id` twice is refused |
| `turns` | every line with its text, latency, tokens (`NULL` = not reported) and the facts it earned | Full conversation text lives here, never in logs |
| `scores` | one row per run, skill and `scorer_version`, with the turns it cites | **Append-only** (the database blocks `UPDATE`); every cited turn must exist; score 0–3. Re-scoring adds a new version next to the old one |

**Retention:** `harness purge` deletes runs older than 30 days, with their turns and scores (`ON DELETE CASCADE`). The SQL avoids SQLite-only column types, so moving to Postgres means changing `store.py` only (the append-only trigger and `PRAGMA` lines are marked as SQLite-specific).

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
personas/*.yaml        one file per buyer: identity, voice, facts + cover lines + unlock hints/keywords + leak phrases
src/harness/
  models.py            data shapes: Turn, Transcript, RunStatus, Outcome, ErrorKind
  llm.py               the single doorway for model calls: LLMClient, FakeLLM, GeminiLLM, MeteredLLM (counts judge calls)
  personas.py          load and validate personas and the scenario
  buyer.py             buyer prompt (cover lines only) + JSON reply validation
  agents.py            Agent interface, PromptAgent, the two PRD agent prompts
  runner.py            run_conversation(): turns, limit, timeout, retry, clean failure, leak check
  gate.py              reveal gate: KeywordGate (offline) and LLMRevealGate
  leak.py              check_leak(): phrase layer + optional LLMLeakJudge for paraphrases
  textmatch.py         whole-word, case-insensitive phrase matching
  store.py             SQLite store: runs, turns, append-only scores, purge
  pricing.py           dated Gemini paid-price table, cost_usd()
  env.py               reads .env into the environment (real environment wins)
  settings.py          judge_model(): the judge setting (HARNESS_JUDGE_MODEL)
  fake_scripts.py      scripted FAKE conversations, one per buyer
  cli.py               `harness` command (thin wrapper)
tests/                 194 offline tests (FakeLLM, fake HTTP transport, temp databases) + 2 opt-in live
CHANGES.md             decision log: what, why, how verified, per stage
```

## What's built

| PRD requirement | Status |
|---|---|
| 1. Buyers keep secrets and identity | **Done:** personas with one identity source, the reveal gate, the leak check, a `behavior` line per fact so a buyer acts consistently before a fact unlocks, and a rule that blocks a booked meeting until the required facts are earned. The LLM gate and leak judge are tested with mocks; **not yet seen finishing live** (daily quota) |
| 2. Pluggable agent, two versions | **Partly:** `Agent` interface + `pitch_first` / `discovery_first`. `HttpAgent`: later |
| 3. Code owns the conversation, never hangs | **Done:** normal end, turn limit, model error, timeout and garbage-output tests |
| 4. Per-skill scores + outcome | **Built, not validated:** `scorer.py` scores Discovery, Objection handling, Next step and Accuracy 0–3 with cited turns; bad replies are rejected; code caps scores the record contradicts. Outcome comes from the buyer's decision. **Human-label check: planned Dec 3. Gaming agent: not built** |
| 5. Report | **Done:** `harness suite` / `harness report` write one HTML page: verdict per agent, mean and range per skill, side-by-side, every failure as run and turn, cost and time, every conversation |
| 6. Re-scoring with a dry run | **Done:** `harness score --scorer-version v2 --dry-run --compare-to v1` prints old vs. new and saves nothing; without `--dry-run` it adds the new version beside the old one |
| 7. Cost and time | **Done:** real input/output/thinking tokens and latency per call; a dated paid-price table; cost per conversation and per suite, with scoring shown separately. First real suite (18 conversations): about 20 s and $0.0017 per conversation, $0.047 in total at paid prices |
| 8. Leaks fail the test; safe logging | **Leak detection done:** phrase layer + optional judge; a planted leaky buyer is flagged at the exact turn and the run ends `ended_leak` (exit 1). Transcripts live only in the store, with 30-day retention and `harness purge`. Structured logging: not started. `error_detail` and the leak record never hold transcript text |
| 9. Deterministic tests | **Done:** 280 tests, offline, no API key (the suite hides any real key from offline tests) |

`harness run` uses the Gemini client. **Next step: a live run with the judge model** from a terminal with no time limit, then the fixes the first live run pointed to (see `CHANGES.md`, stage 14).

## Exit codes

`0` clean run · `1` run ended in `ended_error` or `ended_leak` · `2` usage or setup error (bad flags, missing key, unpriced judge setting).

## Design decisions

Every decision, with the alternative we rejected and how it was verified, is in [`CHANGES.md`](CHANGES.md). The product spec is the PRD in [`docs/prd.md`](docs/prd.md). Earlier related work (the Panel Roleplay prototype) is in [`prior-work/`](prior-work/panel-roleplay/).
