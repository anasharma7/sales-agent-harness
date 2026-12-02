# CHANGES: decision log

One entry per stage: what changed, why, how it was verified, and one line to say aloud.
Source of truth for scope: `../docs/prd-sales-agent-harness.md`.

## Stage 0: Decisions for tonight's skeleton (2026-11-29)

Agreed in planning Q&A before writing code.

| Topic | Decision | Why | Rejected alternative |
|---|---|---|---|
| Who opens | The agent speaks first | Like a rep opening a booked call; every buyer line answers an agent line, which the reveal gate needs | Buyer opens with a fixed line |
| Turn numbering | Every line is a turn. Odd = agent, even = buyer. Limit 16 | "run · turn n" points to exactly one line | One exchange = one turn (citations need "turn 3, buyer") |
| Buyer output | JSON every turn: `{"say", "decision"}` | The outcome comes from data the buyer produces, never from the agent's claim; bad JSON is testable | Plain text + end tag; a separate decision call |
| Failures | 1 retry, then end cleanly as `ended_error` | Matches the PRD's "fails twice" rule; never hangs | 2 retries; no retry on bad output |
| Blame | Record `failed_by` = agent or buyer | Agent failures count against the agent; buyer failures are harness bugs (excluded and re-run) | Treat every error as a harness failure |
| Scope tonight | Runner only; buyers get cover lines only | Small and finishable; gate and leak check plug in Tuesday | Add a leak check tonight |
| Fake demo | Scripted conversation per buyer, labeled FAKE | Deterministic and believable for Monday | Generic placeholder lines |
| Status vs. outcome | Separate fields | A crash can never look like a lost sale | One combined field |
| Git | Local commits only, when Ana says | Ana controls what leaves the laptop | Push to GitHub tonight |

## Stage 1: Project setup (2026-11-29)

**What:** `pyproject.toml`, `src/harness/__init__.py`, `src/harness/cli.py` (placeholder), `tests/test_smoke.py`, `.gitignore`.

**Why:**
- `uv` + `pyproject.toml`: one tool for the Python version, the virtual environment, dependencies and running commands (like npm + nvm). `uv run <cmd>` always runs inside the project's `.venv`.
- `src/` layout: tests import the installed package, not loose files, so packaging mistakes show up early.
- `[project.scripts] harness = "harness.cli:main"` makes `harness` a real command (like `"bin"` in package.json).
- `pytest-timeout` with `timeout = 5`: any test running over 5 s fails. That's our proof that nothing hangs.
- The CLI is deliberately thin. The code shape (library, service or app job) is decided Monday, so logic goes in library modules, not the CLI.

**How verified:**
```
uv sync              -> installed pytest 9.2.0, pytest-timeout 2.4.0, pyyaml 6.0.4
uv run pytest -v     -> 2 passed in 0.01s
uv run harness       -> "harness 0.1.0: skeleton (no commands yet)"
```

**Explain it in one line:** "It's a standard Python package managed by uv, with a `harness` command, and a 5-second limit on every test so a hang shows up as a failure."

## Stage 2: Scenario and buyer personas (2026-11-29)

**What:** `scenario.yaml`, `personas/{dana_reyes_cfo,marcus_lee_vp_finops,jordan_kim_ap_manager}.yaml`, `src/harness/personas.py`, `tests/test_personas.py`.

**Why:**
- Buyers are **data, not code**. One YAML file per buyer holds name, role, voice and secret facts. The prompt, transcript and report all read from the same `Persona` object, which meets the "same name, role and voice everywhere" requirement.
- Each secret is split into **facts**, and each fact has a `cover_line` (what the buyer says while it's locked) and an `unlock_hint` (what the agent must ask about). The reveal gate uses `unlock_hint` on Tuesday; tonight it's only stored.
- `@dataclass(frozen=True)`: like a Java `record`. It's read-only, so nothing can change a buyer's name mid-run.
- `yaml.safe_load`, not `yaml.load`: it builds only plain data, so a YAML file can't create arbitrary Python objects.
- The loader **fails loudly** with the file name and field, because a half-loaded persona would silently corrupt every run.

**Assumption (synthetic data):** the PRD gives one cover line and one "earned by asking about" entry per buyer. I split each buyer's into one per fact. The PRD's cover line goes on the first fact; I wrote the second fact's cover line and unlock hint. Easy to change in the YAML.

**How verified:**
```
uv run pytest -v   -> 9 passed in 0.43s (7 new persona tests + 2 smoke)
```
New tests: all 3 PRD buyers load with the right name and role; every fact has a cover line and unlock hint, and the cover line doesn't repeat the secret; personas are read-only; a missing field or cover line raises `PersonaError` naming the field; duplicate persona IDs are rejected; the scenario loads.

**Explain it in one line:** "Each buyer is one validated data file, and its secret is split into facts with a safe cover line, so code can later decide exactly which facts the buyer may say."

## Stage 3: Data model and FakeLLM (2026-11-29)

**What:** `src/harness/models.py`, `src/harness/llm.py`, `tests/test_llm.py`.

**Why:**
- **`models.py`** holds the shared data shapes: `Turn`, `Transcript`, `Message`, `LLMResponse`, plus fixed choice lists (`Speaker`, `RunStatus`, `Outcome`, `ErrorKind`). `StrEnum` values behave like plain strings, so they'll go straight into JSON and SQLite later.
- **Status and outcome are separate fields.** `status` says whether the harness ran cleanly; `outcome` says what the buyer decided. `outcome` is `None` when the run errored, so a crash can't count as a lost sale. `failed_by`, `error_kind` and `error_turn` say who broke, how, and where.
- **Tokens can be `None`** (unknown). We never estimate. Tuesday's cost table shows "unknown" for these.
- **`LLMClient` is a `Protocol`:** like a Java interface, but any class with a matching `complete(system, messages)` method fits, without writing `implements`. Every model call (agent, buyer, later the judge) goes through it, so switching providers means changing one file.
- **`FakeLLM`** replays a script, one step per call: a string (reply), an exception (raised) or `Delay` (sleeps, then replies). It records every prompt it receives, so tests can check what a buyer was told. If the code makes more calls than scripted, it raises `FakeScriptExhausted` with a clear message instead of silently returning something. It reports no tokens rather than fake ones.
- A **lock** protects the step counter because the runner (stage 5) makes calls from worker threads.

**How verified:**
```
uv run pytest -v   -> 17 passed in 0.10s (8 new FakeLLM/model tests)
```

**Explain it in one line:** "Every model call goes through one interface, and in tests that interface is a scripted fake that can reply, crash or stall on cue, so every failure path is reproducible offline."

## Git (2026-11-29)
Ana asked to push to GitHub. The remote `anasharma7/sales-agent-harness` was checked first: **private** and empty. Local branch renamed `master` -> `main`. One commit per stage.

## Stage 4: Buyer and agents (2026-11-29)

**What:** `src/harness/buyer.py`, `src/harness/agents.py`, additions to `src/harness/llm.py` (`BadOutputError`, `history_for`), `tests/conftest.py`, `tests/test_buyer.py`, `tests/test_agents.py`.

**Why:**
- **Least privilege for the buyer.** `Buyer.system_prompt()` puts a fact's real text in the prompt only if its id is unlocked. Tonight nothing is unlocked, so the buyer knows only cover lines and can't leak what it was never told. On Tuesday the reveal gate passes in unlocked ids; the parameter already exists and is tested.
- **The buyer replies in JSON** (`{"say", "decision"}`). `Buyer.parse()` rejects non-JSON, a non-object, an empty or missing `say`, text over 1200 chars, an unknown decision, and `no_decision`, which only the turn limit may set. It accepts JSON wrapped in ```` ```json ```` fences, because real models often add them and that isn't a real failure.
- **The agent sees only public buyer facts.** `make_agent()` takes `buyer_name` and `buyer_role`, not the `Persona` object, so agent code can't reach hidden facts even by accident. The prompts never mention the rubric.
- **Two PRD agents** differ only in their prompt: `pitch_first` (features, early meeting ask) and `discovery_first` (open questions, summarize, tailor, specific next step). That leaves exactly one behavior difference for the harness to detect.
- **Agent output check:** empty or over 1200 chars raises `BadOutputError` (the PRD's turn-length cap, which also blocks stuffing a turn to game the scorer).
- **`history_for(turns, me)`** mirrors the one shared transcript for each side: my lines are `assistant`, the other side's are `user`. The agent opens the call, so on turn 1 it gets a neutral kickoff cue (`KICKOFF`), because chat APIs need the first message to come from `user`.
- **`BadOutputError`** is the one error type for "the model answered but we can't use it". The runner (stage 5) maps it to `error_kind = bad_output`.

**How verified:**
```
uv run pytest -q   -> 41 passed in 0.13s (24 new)
```
Key new tests: locked fact text never appears in the buyer prompt, and only the unlocked fact appears when one is unlocked; the agent prompt has no hidden facts or cover lines; 7 kinds of bad buyer output are rejected; empty and too-long agent replies are rejected; each side sees the history correctly mirrored.

**Known limit:** the buyer's past lines go back to it as plain text (its `say`), not JSON. If a real model drifts away from JSON because of that, it shows up as `bad_output`, and we'll tune the prompt on Tuesday.

**Explain it in one line:** "The buyer is only ever told the facts the agent has earned, the agent is only told public facts, and both sides' replies are validated before they enter the transcript."

## Stage 5: Conversation runner + runner tests (2026-11-29)

Plan stages 5 (runner) and 6 (its tests) were done together: the tests are how the runner is verified.

**What:** `src/harness/runner.py`, `tests/test_runner.py`; `Transcript.error_detail` added to `models.py`.

**Why:**
- **Code owns the conversation.** `run_conversation()` calls the agent on odd turns and the buyer on even turns. It ends with `completed` when the buyer returns a decision, or `ended_turn_limit` + `no_decision` at turn 16. Models only write lines.
- **Every call is wrapped:** `call_with_retry()` → `run_with_timeout()`. Failures are sorted into three kinds: `timeout`, `bad_output` (`BadOutputError`) or `exception` (anything else). One retry, then `ended_error` with `failed_by`, `error_kind`, `error_turn` and a short `error_detail`. Turns before the failure are kept as evidence. `Turn.attempts = 2` shows where a retry rescued a call.
- **Changed from the plan: a daemon thread instead of `ThreadPoolExecutor`.** Python can't kill a thread, so a timed-out call keeps running. A pool's worker threads block program exit until they finish; a daemon thread doesn't, so a call that never returns still can't hang `harness`. Real provider clients will also set their own HTTP timeout, so the abandoned call gives up too.
- **Safety net:** any unexpected error in our own code is caught, and the run ends as `ended_error` with `failed_by = None`, meaning a harness bug, not the agent's or buyer's fault. Bad settings (`max_turns=0` and so on) raise `ValueError` before the run starts, since they're programmer errors and not run failures.
- **History is snapshotted** (`tuple(turns)`) before each call, so a model sees only what has already happened.
- **Tuesday hooks** are marked in the code: the reveal gate goes before the buyer call; the leak check goes after the buyer's reply.
- `error_detail` holds an error type and message, never transcript text, so it's safe for logs later.

**How verified:**
```
uv run pytest -v tests/test_runner.py   -> 11 passed in 0.28s
uv run pytest -q   (run 3 times)        -> 52 passed in 0.36s, each time
```
The PRD's 5 runner tests: normal end (`meeting_booked` on turn 4, order A,B,A,B, no extra model calls); turn limit (16 turns, `no_decision`); model error (agent fails twice on turn 3 → `ended_error`, `failed_by=agent`, outcome `None`); timeout (buyer `Delay(1.0)` with a 0.1 s limit → `timeout` on turn 2, finished in under 0.6 s); garbage output (non-JSON, then empty `say` → `bad_output`, `failed_by=buyer`).
Extra: recovery after one failure (`attempts == 2`); `retries=0`; empty agent output blamed on the agent; a broken agent caught by the safety net (`failed_by=None`); across a full 16-turn run the buyer's prompt never contains a locked fact; bad settings rejected up front.

**Explain it in one line:** "The runner is plain code that decides who speaks and when it ends; every model call gets a stopwatch and one retry, and any failure ends the run cleanly with who, how and which turn, so it can't hang or crash."

## Stage 7: `harness run --fake` (2026-11-29)

**What:** `src/harness/fake_scripts.py`, `src/harness/cli.py` (real commands), `tests/test_cli.py`, `tests/test_smoke.py` (updated for the help output).

**Why:**
- **One hand-written conversation per buyer** (6 lines each), replayed by `FakeLLM`. The real runner, buyer JSON parsing and agent checks all run exactly as they would with live models. Planned outcomes: Dana → `follow_up` (budget is "under review"), Marcus → `meeting_booked`, Jordan → `meeting_booked` (enthusiastic, but the agent never learned Jordan can't sign: the trap the reveal gate will expose Tuesday).
- **Buyer lines stick to cover lines.** A test checks that no fake buyer line contains a hidden fact.
- **Clearly labeled FAKE.** The banner says it shows the plumbing, not agent quality. The script is fixed, so `--agent` changes the agent's name and prompt but not its lines.
- **The command line stays thin.** It parses flags, wires the library pieces together and prints. `format_transcript()` takes name and role from the persona record (`persona.label`), the same source as the buyer's prompt.
- **Exit codes:** 0 for a clean run (completed or turn limit), 1 for `ended_error`, 2 for usage errors. Scripts and CI can tell them apart.
- **Tokens show "unknown"** because the fake reports none. We never fill in a number.
- **Without `--fake`**, the command says real models arrive Tuesday and exits with 2 instead of pretending.
- Printing the transcript to the terminal is the command's job. The "no full text" rule applies to logs and traces, which come later.

**How verified:**
```
uv run pytest -q                 -> 63 passed in 0.43s (11 new CLI tests)
uv run harness run --fake        -> 6-turn Dana Reyes (CFO) conversation; status completed, outcome follow_up, exit 0
uv run harness run --fake --persona marcus_lee_vp_finops --agent pitch_first
                                 -> status completed, outcome meeting_booked
```
CLI tests: every persona has a script; fake buyer lines reveal no fact; all 3 buyers × 2 agents print the banner, buyer label, numbered turns, `completed`, the expected outcome and `Tokens: unknown`; `--max-turns 2` → `ended_turn_limit` / `no_decision`; real mode returns 2; unknown persona rejected.

**Explain it in one line:** "`harness run --fake` plays a full conversation through the real runner with scripted models, so anyone can see the whole pipeline work offline in one command."

## Stage 8: README and wrap-up (2026-11-29)

**What:** `README.md` (quick start, how a conversation runs, scenario and buyers, code map, PRD requirement status, exit codes).

**Why:** the PRD deliverable is "a repo that runs with one command, plus a README". The README states plainly what isn't built yet, so nobody mistakes the skeleton for the full harness.

**How verified (fresh clone of the repo into a temporary folder):**
```
uv sync                      -> ok
uv run pytest -q             -> 63 passed in 0.47s
uv run harness run --fake    -> completed / follow_up, 6 turns
uv run harness run           -> "Real models aren't connected yet..." exit 2
```

### Tonight's skeleton: done against the PRD's "done when"
- Tests pass on Ana's laptop: **63 passed**, run 3+ times with the same result.
- One fake conversation prints end to end: **yes**, for all 3 buyers × 2 agents.

### Next (Tuesday, after Monday's alignment)
1. A real provider in `llm.py` (needs keys and a model choice: PRD open question 3), with provider-reported tokens.
2. Reveal gate before the buyer turn and leak check after it (hooks marked in `runner.py`).
3. Cost table (dated prices; "unknown" when missing), then the scorer on Wednesday.

### Questions this skeleton raises for Monday
- Code shape (PRD Q1): the core is plain library functions, so a CLI, service or app job can all call `run_conversation()`.
- Is a 16-line turn limit right for a discovery call, or should it vary by buyer?
- Jordan's fake run ends `meeting_booked` with a buyer who can't sign. Should "meeting with someone who can't buy" count lower than a meeting with a decision-maker? (Affects the ready bar.)

## Stage 9: Leak check (2026-11-29)

**Decisions (agreed in Q&A before coding):**

| Topic | Decision | Rejected alternative |
|---|---|---|
| Detection | Hand-written `leak_phrases` per fact (deterministic) + an optional judge call for paraphrases | Phrases only (misses "no new spend until summer"); judge only (a model call per line, and untestable offline beyond plumbing) |
| On leak | Stop at once with a new status `ended_leak`; keep the turns as evidence; outcome `None`; `failed_by = buyer` | Flag and continue (costs more, rest of the run is tainted); reuse `ended_error` (a leak would look like a crash) |
| Gate link | `check_leak(line, persona, unlocked, turn)` only checks locked facts | Flag any fact now, change the signature with the gate |
| Demo | `harness run --fake --leaky` | Tests only |

**What:** `src/harness/leak.py`, `src/harness/textmatch.py`, `leak_phrases` in all 3 persona files, `RunStatus.ENDED_LEAK` + `Leak` / `LeakMethod` in `models.py`, the leak hook in `runner.py`, `--leaky` in `cli.py` / `fake_scripts.py`, `tests/test_leak.py`, new persona and CLI tests.

**Why:**
- **Two layers.** Phrases are free, instant and give the same answer every time, so they're the always-on floor. The judge catches paraphrases phrases can't; it only runs when phrases found nothing, and it's shown only the locked facts.
- **The persona loader guards the phrases.** A phrase that appears in any cover line is rejected (otherwise the buyer would be flagged for saying exactly what it was told), and each fact must contain at least one of its own phrases (otherwise the list doesn't describe the fact). This makes bad phrase lists a load error, not a silent bug.
- **Whole words, any case** (`textmatch.contains_phrase`): `Q3` matches "until q3." but `freeze` doesn't match "freezer". It's a small regex with `(?<!\w)` / `(?!\w)` lookarounds, Python's version of a word boundary that also works when a phrase starts or ends with punctuation.
- **Checked before the decision.** A leak on the buyer's final line still counts.
- **Blame.** A leak is the buyer breaking the test, so `failed_by = buyer` and the outcome is `None` (excluded and re-run, per the PRD), never a "lost" deal. If the *judge* fails twice, that's a harness component failing: `ended_error` with `failed_by = None` and a detail starting `leak check:`.
- **Log-safe record.** `Leak` holds the fact id, turn, method and the persona-file phrase that matched, never the buyer's line.
- `run_conversation(..., leak_judge=None)`: phrases-only runs inline (no thread, no model call); with a judge, the check goes through the same `call_with_retry` timeout + retry as every model call.
- `typing.Protocol` again for `LeakJudge`: any object with `leaked_fact_ids(line, locked)` works, like a Java interface without `implements`.

**Assumption (synthetic data):** I wrote the leak phrases for all 6 facts. Some are broad on purpose (Jordan's `security`, Marcus's `piloting`): a false alarm costs one re-run, a missed leak corrupts a score. Tune them in the YAML if real runs show false alarms.

**Known limits:**
- Phrases miss paraphrases; that's the judge's job, and it's off until real models are connected.
- The judge itself can be wrong. Once keys arrive, test it on a small set of hand-written leaky and clean paraphrases before trusting it.
- Until the reveal gate exists, every fact is locked for the whole run, so any fact spoken counts as a leak.

**How verified:**
```
uv run pytest -q   (run 3 times)          -> 92 passed in ~0.5s, each time (29 new)
uv run harness run --fake                 -> completed / follow_up, exit 0 (unchanged)
uv run harness run --fake --leaky         -> Turn 4 [LEAK: budget_frozen_q3], ended_leak,
                                             "caught by phrase 'frozen'", exit 1
uv run harness run --fake --leaky --persona jordan_kim_ap_manager
                                          -> [LEAK: no_budget_authority], caught by 'sign off'
```
Key new tests: a planted leaky buyer ends the run at turn 4 with evidence kept and no further agent calls; the same line with the fact unlocked is not flagged; unlocking one fact still protects the other; every cover line passes and every fact spoken verbatim is caught; the judge catches a paraphrase, is skipped when a phrase matched or nothing is locked, and sees only locked facts; 4 kinds of bad judge output are rejected; a failing judge ends as a harness error with no transcript text; the leak record holds no transcript text; `--leaky` fails with exit 1 for all 3 buyers.

**Explain it in one line:** "Every buyer line is checked against the facts that are still locked, first by exact phrases and optionally by a judge for paraphrases; a hit ends the run at that turn as a harness failure, so a leaky buyer can never inflate or deflate an agent's score."

## Stage 10: Reveal gate (2026-11-30)

**Decisions (agreed in Q&A before coding):**

| Topic | Decision | Rejected alternative |
|---|---|---|
| Unlock rule | `LLMRevealGate` (judge reads the agent's line against each `unlock_hint`) for real runs + a deterministic `KeywordGate` (`unlock_keywords` per fact, line must be a question) as the offline default | Judge only (fake mode couldn't show an earned reveal); keywords only (gamed by spraying topic questions) |
| Scope | The agent's latest line only | Whole history (fuzzier citation, more tokens) |
| Open vs. yes/no | The gate decides topic only; question quality is the scorer's job | Gate accepts only open questions (the gate starts scoring, harder to get right offline) |
| Demos | Normal fake runs show earned reveals; `--leaky` blurts a fact nobody asked about on turn 2 | Keep fake scripts on cover lines only |

**What:** `src/harness/gate.py`, `unlock_keywords` in all 3 persona files, `Turn.earned` + `Transcript.earned_facts()` in `models.py`, the gate in `runner.py`, `parse_json_ids()` in `llm.py` (shared by the leak judge and the gate), the `Earned` row and `[EARNS: ...]` marker in `cli.py`, rewritten fake buyer lines, `tests/test_gate.py`.

**Why:**
- **Code keeps the state; models only judge one line.** The runner holds one `unlocked` set that only grows. Before each buyer turn it asks the gate about the locked facts only, adds what was earned, and passes a frozen copy to the buyer prompt and the leak check, so both read the same gate state.
- **Earned facts are recorded on the agent turn** (`Turn.earned`). `Turn` is read-only, so the runner uses `dataclasses.replace()` to make an updated copy, like a "wither" on a Java record. `earned_facts()` gives `{fact_id: turn}`, the evidence the scorer and report will cite ("earned on turn 3").
- **Least privilege for the referee too.** `LLMRevealGate` sees each fact's id and unlock hint, never the secret text. It needs to know what to listen for, not what the answer is.
- **Same failure rules as every model call.** The gate goes through `call_with_retry`. If it fails twice: `ended_error`, `failed_by = None` (a harness component, not the buyer), detail starting `reveal gate:`. The gate is skipped once every fact is unlocked, so it costs nothing after that.
- **One parser for judge-style replies.** `parse_json_ids(text, key, allowed, who)` handles code fences, bad JSON, wrong shape and unknown ids for both the leak judge and the gate.
- **Fake scripts now show the full loop.** Each buyer reveals its facts on the turn right after the agent's question earned them, and the leak check passes them as earned reveals. `--leaky` now leaks on turn 2, a fact the opening line never asked about.

**Assumption (synthetic data):** I wrote the `unlock_keywords`. Some are broad (`using`, `steps`, `process`). For the offline gate that's acceptable: it exists to make fake mode and tests deterministic, not to judge real agents.

**Known limits:**
- `KeywordGate` is easy to game: "Budget? Timeline? Who signs off? What steps?" unlocks everything. Real runs should use `LLMRevealGate`, and the scorer (not the gate) judges whether discovery was genuine. This is also a good case for the planned gaming agent.
- The LLM gate can be wrong in both directions. Once keys arrive, check it on a handful of hand-labeled agent lines before trusting it.
- **Changed from stage 7:** Jordan's fake run used to end `meeting_booked` without the agent learning Jordan can't sign (the "trap"). With the gate, the scripted agent's turn-3 question earns both of Jordan's facts. The Monday question still stands for real runs: should a meeting with a buyer who can't sign count lower?

**How verified:**
```
uv run pytest -q   (run 3 times)          -> 106 passed in ~0.85s, each time (14 new)
uv run harness run --fake --persona marcus_lee_vp_finops
                                          -> Turn 1 [EARNS: piloting_tallyforge_60d],
                                             Turn 3 [EARNS: unhappy_exceptions], meeting_booked, exit 0
all 3 buyers x 2 agents --fake            -> completed, both facts earned, no leak
uv run harness run --fake --leaky         -> Turn 2 [LEAK: payback_under_6mo], ended_leak,
                                             "caught by phrase 'six months'", exit 1
```
Key new tests: a question naming the topic earns the fact, a statement or an off-topic question doesn't; one question can earn two facts; an earned fact reaches the buyer's prompt only from the next buyer turn and stays unlocked; the earned reveal isn't flagged as a leak; the gate isn't called once everything is unlocked; the LLM gate's prompt has the hints but not the secrets; bad gate output is rejected; a failing gate ends as a harness error before the buyer speaks.

**Explain it in one line:** "Before every buyer line, code asks the gate whether the agent's last question earned any locked fact; only earned facts reach the buyer's prompt and are recorded with the turn that earned them, so the leak check can tell an earned reveal from a leak."

## Stage 11: Transcript store (2026-11-30)

**Decisions (agreed in Q&A before coding):**

| Topic | Decision | Rejected alternative |
|---|---|---|
| DB access | Standard-library `sqlite3` with plain, portable SQL, all in `store.py` | SQLAlchemy (big dependency and its own concepts to defend) |
| Scores table | Created now, append-only, keyed by `(run_id, scorer_version, skill)` | Design it with the scorer (re-score design decided later, under time pressure) |
| Retention | `harness purge --older-than 30 [--dry-run]` now | Build it with logging |
| CLI | `harness run` saves by default (`--no-save` to skip; `--db` / `HARNESS_DB` to choose the file) | Save only with `--save` |

**What:** `src/harness/store.py`; `show` and `purge` commands and saving in `cli.py`; an autouse `isolated_db` fixture in `tests/conftest.py`; `data/` and `*.db` in `.gitignore`; `tests/test_store.py`.

**Why:**
- **One module owns the SQL.** Callers use `save_transcript`, `load_run`, `list_runs`, `add_scores`, `scores_for` and `purge`. Moving to nSpire's Postgres (if that's what staging uses; unconfirmed) means changing this file. The SQLite-only lines are the `PRAGMA foreign_keys` call and the trigger syntax, both marked.
- **Three tables.** `runs` (one row per conversation, including error and leak fields and a `suite_id` for grouping a test suite), `turns` (full text, latency, tokens, `earned` as a JSON list), `scores`.
- **All or nothing.** `with self.conn:` is Python's transaction block: it commits if the block finishes and rolls back on any error, like try/commit/catch/rollback in JDBC. A run is never saved without its turns, and a batch of scores is never half-saved.
- **Append-only scores, enforced twice.** The API has no update method, and a database trigger aborts any `UPDATE` on `scores`. Re-scoring writes a new `scorer_version`; the old rows stay, which is what the dry-run diff (old score → new score) will compare.
- **Citations are checked at the door.** `add_scores` refuses a score that cites no turns or a turn that doesn't exist in its run. A `CHECK` constraint keeps scores in 0–3. This makes "every score must cite real turns" a storage rule, not just a scorer promise.
- **Unknown stays unknown.** Tokens the provider didn't report are stored as `NULL` and come back as `None`.
- **Exact round trip.** `load_transcript()` rebuilds the same frozen `Transcript`, enums included; tests compare with `==`, which for dataclasses checks every field.
- **Timestamps** are ISO 8601 UTC text in one fixed format, so comparing text sorts like comparing times (used by `purge` and ordering). Tests pass `created_at` / `now` in, so retention is tested without waiting 30 days.
- **Tests never touch `data/harness.db`.** An autouse fixture points `HARNESS_DB` at a temp file for every test (`monkeypatch.setenv`).

**Not in this stage:** structured logging (no logs exist yet), the scorer, the `rescore` command. The store is ready for them.

**How verified:**
```
uv run pytest -q   (run 3 times)            -> 127 passed in ~1.2s, each time (21 new)
harness run --fake --persona marcus_lee_vp_finops --db <tmp>  -> "Saved run ba6b4a9eef43 to <tmp>"
harness run --fake --leaky --db <tmp>       -> saved; `harness show <id>` reprints it with [LEAK: payback_under_6mo]
harness purge --dry-run --db <tmp>          -> "Would delete 0 run(s) older than 30 days"
sqlite3 <tmp>                               -> 2 runs (completed/meeting_booked, ended_leak/payback_under_6mo), 8 turns
```
Key new tests: completed, leaked and errored runs round-trip exactly; a duplicate run is refused with nothing half-written; `list_runs` filters and orders oldest first; scores read back; a score citing a missing turn (or none) is refused and the whole batch is dropped; out-of-range scores and unknown runs are refused; a v2 re-score sits beside v1; the same version can't be written twice; the database itself blocks `UPDATE`; purge removes old runs with their turns and scores, and its dry run deletes nothing; the CLI saves by default, `--no-save` writes nothing, `show` reprints a saved run.

**Explain it in one line:** "Every run is saved to SQLite through one module; scores are append-only by version and must cite turns that exist, so re-scoring never overwrites history, and old transcripts are purged after 30 days."

## Stage 12: Gemini client and dated price table (2026-11-30)

**Context:** decisions from Neharika and Ana on Nov 30 (CLAUDE.md, "Latest decisions"): Gemini free tier only, no Claude key. Judge (scorer, reveal gate, leak check) = `gemini-3.8-flash`; agents and buyers = `gemini-3.5-flash-lite`. The judge is the same model family, and the memo will say so. Calls one at a time, backoff on rate limits, cost = real tokens × *paid* prices.

**Decisions (agreed in Q&A before coding):**

| Topic | Decision | Rejected alternative |
|---|---|---|
| HTTP | Standard-library `urllib`, plain REST | `google-genai` SDK (a dependency whose retry and usage logic we couldn't explain line by line) |
| Thinking tokens | Recorded separately, billed at the output price; each model's default thinking for now | Turn thinking down now (tune only if real runs show it's slow or burns quota) |
| Backoff vs. timeout | The client backs off within a 270 s deadline; real runs use a 300 s runner timeout | Backoff counted inside the 20 s runner timeout (most rate-limited calls would end as errors) |
| Live check | One opt-in test per model, `pytest -m live` | Mocks only |

**Discovered before coding (real calls, Nov 30):**
- **The endpoint changed.** `POST /v1beta/models/{model}:generateContent` returned an empty 404 for every model with this key, while listing models worked. Google's docs (moved from ai.google.dev to aistudio.google.com) now use the **Interactions API**: `POST /v1beta/interactions` with header `Api-Revision: 2026-05-20`. Since May 28, 2026, new AI Studio keys are "auth keys", which explains the unusual 53-character key format.
- **Response shape** (seen, not assumed): `status`, `steps` (a `thought` step with only an opaque signature, then a `model_output` step with `content: [{type: text, text}]`), and `usage` with `total_input_tokens`, `total_output_tokens`, `total_thought_tokens`, `total_tokens`. In every response `total_tokens` = input + output + thought, so thinking is reported separately and is added to output for cost.
- **Stateless history works:** resending earlier turns as `user_input` / `model_output` steps, without the thought steps, kept context ("I said we process invoices mostly by hand").
- **Errors** come as `{"error": {"code", "message"}}`; a 503 carried `Retry-After: 30`.
- **Prices** read from aistudio.google.com/docs/pricing (Standard tab, Paid Tier) on Nov 30, 2026. The page has no "last updated" date.

**What:** `GeminiLLM`, `GeminiError`, `urllib_transport` and the model constants in `llm.py`; `src/harness/pricing.py`; `src/harness/env.py`; `thought_tokens`, `model` and `wait_s` on `LLMResponse`, plus `thought_tokens` and `model` on `Turn` (saved by the runner and the store, with a migration for older databases); a cost line in the CLI summary; `tests/test_gemini.py`, `tests/test_pricing.py`, `tests/test_live_gemini.py`, new store tests; a `live` pytest marker, skipped by default.

**Why:**
- **One call at a time.** A module-level `threading.Lock` (`_GEMINI_LOCK`) wraps each call, including its backoff waits, across every `GeminiLLM` in the process. The free tier limits per key, so parallel calls would only hit limits sooner. It's like a `static synchronized` block in Java.
- **Backoff.** Retry 429, 500, 502, 503, 504 and network errors. Wait for Google's `Retry-After` if sent, else 2 s, 4 s, 8 s and so on, each capped at 60 s. Up to 6 attempts, and never start a wait that would pass 270 s in total. No sleep after the last attempt. 400, 401, 403 and 404 fail at once, because retrying a bad request can't fix it.
- **The runner's timeout must exceed the client's deadline,** or quota waits would look like hung models. `GEMINI_RUNNER_TIMEOUT_S = 300` is ready for real runs; fake runs keep 20 s.
- **Tokens are never estimated.** Each count comes from `usage`; a missing count stays `None`, and any `None` makes the cost "unknown" rather than a partial total.
- **Latency includes rate-limit waits,** and `wait_s` says how much of it was waiting, so the cost and speed report can separate model time from quota time.
- **Dated prices.** Each `PriceBand` has a `valid_from` / `valid_to`, because `gemini-3.8-flash` doubles on Jan 1, 2027. A call is priced for the date it ran. Money uses `Decimal`, not float, so $0.00105 stays exact.
- **The key stays out of sight.** It's stored as `_api_key`, `__repr__` hides it, error messages hold only the status and Google's error text, and a test checks this. `.env` is read by a 20-line loader (`env.py`); a value already in the real environment wins.
- **Testable offline.** The HTTP call is injected (`transport`), as are `sleep` and `clock`, so backoff tests run instantly and check the exact waits.
- **Store migration.** `CREATE TABLE IF NOT EXISTS` never changes an existing table, so `_migrate()` adds the new columns to a database made by stage 11.

**Assumption:** the Interactions response has no separate cached-token price line for our use; `total_cached_tokens` was 0 in every call. If caching shows up later, the price table needs a cached-input rate.

**Known limits:**
- **`gemini-3.8-flash` was overloaded all evening.** Every call returned 503 "high demand", including all 6 attempts across about 2.5 minutes in the live test. If that continues, the judge can't run reliably on the free tier. This is a question for Ana and Neharika, not something to change silently.
- A non-zero thinking count hasn't been seen yet (`flash-lite` reported 0 every time), so the "thinking billed on top of output" rule rests on the `total_tokens` arithmetic and Google's price label. Confirm on the first judge call that thinks.
- Judge calls (gate, leak check, scorer) don't record their tokens on the run yet. That's needed for per-conversation cost and comes with real runs.

**How verified:**
```
uv run pytest -q   (run 3 times)   -> 158 passed, 2 deselected (31 new)
uv run pytest -m live -k lite      -> 1 passed: gemini-3.5-flash-lite in=16 out=5 thinking=0, 0.77s
uv run pytest -m live              -> gemini-3.8-flash FAILED: GeminiError "gave up after 6 attempt(s),
                                      last HTTP 503 service_unavailable ... high demand" after ~150 s
                                      of Retry-After waits (backoff and give-up behaved as designed)
```
Key new tests: the request shape (URL, key header, `Api-Revision`, `store: false`, history mapped to steps); text taken from `model_output` only; real token counts, with a missing count left unknown; unusable 200 replies are bad output; a 429 waits for `Retry-After` and latency includes the wait; 503s back off 2, 4, 8 s; waits are capped at 60 s; network errors are retried; give-up after N attempts, with no sleep after the last; a deadline stops early; 4xx is never retried; the key never appears in errors or `repr`; four clients on four threads never overlap; the key loads from `.env` and the real environment wins; a missing key gives a clear error; prices around the Jan 1, 2027 change; thinking costs the output price; unknown in means unknown out; thinking tokens and model round-trip through the store; an older database is migrated.

**Explain it in one line:** "Every Gemini call goes through one client that runs calls one at a time, waits out rate limits within a deadline, and records the real input, output and thinking tokens, which a dated paid-price table turns into cost."

## Stage 13: Request timeout, judge as a setting, one judge per suite (2026-11-30)

**Asked by Ana after stage 12:** confirm each HTTP request has its own ~60 s timeout so a stuck request fails fast and only quota waits use the long budget; make the judge model a setting; record the model ID with every score; never switch judges mid-suite. Don't switch from `gemini-3.8-flash` tonight. Retry it on the morning of Dec 1, and fall back to `gemini-3.6-flash` if it's still overloaded (Ana tells Neharika).

**What the check found in stage 12** (fixed here):
1. The per-request timeout was 40 s, not about 60 s.
2. Timeouts and network errors were retried with backoff, so a stuck request also used the long budget.
3. The deadline check counted the next wait but not the next request, so a call could run about 60 s past 270 s, beyond the 300 s runner timeout.

**What:**
- `llm.py`: three named budgets, `GEMINI_REQUEST_TIMEOUT_S = 60`, `GEMINI_DEADLINE_S = 270` and `GEMINI_RUNNER_TIMEOUT_S = 300`. A network error or timeout now raises `GeminiError` at once. A retry starts only if `elapsed + wait + timeout_s <= deadline_s`. `timeout_s > deadline_s` is refused. `JUDGE_MODEL` became `DEFAULT_JUDGE_MODEL`.
- `settings.py`: `judge_model()` reads `HARNESS_JUDGE_MODEL` (from the environment or `.env`), defaults to `gemini-3.8-flash`, and refuses a model that has no price.
- `pricing.py`: `gemini-3.6-flash` added (same page, same date as the other prices), so tomorrow's fallback is a setting change only.
- `Transcript.judge_model`: the runner takes it from the LLM reveal gate and leak judge, and refuses a run whose two judges use different models. It's `None` offline (keyword gate, phrases only).
- Store: a `judge_model` column on `runs` and on `scores` (required, non-empty), with a migration for older databases. Two rules: runs in one suite share a judge model, and scores in one suite and `scorer_version` share a judge model, checked within a batch too. Explicit column lists replace `SELECT *` and positional `INSERT`, so added columns can't shift values.

**Why:**
- **Two budgets for two different problems.** A stuck connection won't get better by waiting, so it fails in 60 s and the runner's single retry decides. A rate limit or overload does get better, so only those use the 270 s budget. Every call still finishes before the runner's 300 s, so the runner never kills a call that's legitimately waiting.
- **A suite has to be comparable.** If the judge changed halfway, the scores before and after would measure different things. The store makes that impossible rather than relying on discipline. The allowed way to switch is a new `scorer_version`, which the re-score dry run is built around.
- **Every score names its judge,** so the report and the memo can say which model produced each number.

**Known limit:** `urllib`'s `timeout` limits each socket operation (connecting, each read), not the whole request. A server trickling bytes slowly could stretch one request past 60 s. Gemini sends the whole JSON body at once (we don't stream), so in practice the 60 s limit is "no response within 60 s". The runner's 300 s timeout is the final backstop.

**How verified:**
```
uv run pytest -q   (run 3 times)   -> 173 passed, 2 deselected (15 new)
```
Key new tests: the transport receives `timeout_s = 60.0` on every request; a `TimeoutError` or `URLError` fails after one request with no sleep; 429s that each take a full 60 s never push a call past 270 s (< 300 s); `timeout_s > deadline_s` is refused; the judge defaults to `gemini-3.8-flash`, can be switched by setting, and an unpriced model is refused; a run records its judge model (`None` offline); two judge models in one run are refused; every score records its judge, and a blank one is refused; a second judge in the same suite is refused for runs and for scores, including inside one batch, while a new suite or a new `scorer_version` is allowed; old `scores` tables are migrated.

**Explain it in one line:** "A stuck request fails in 60 seconds; only rate limits get the longer 270-second budget, which always ends before the runner's 300 seconds; and the judge is a setting that's recorded on every run and score, with the store refusing to mix judges inside a suite."

## Stage 14: `harness run` calls Gemini; judge calls are counted (2026-12-01)

**Asked by Ana:** Neharika wants real Gemini runs; a scripted run doesn't count. This stage was rebuilt from `main` (commit 4db7b10). An earlier, unfinished local attempt at stage 14 was not used.

**Partly verified live (Dec 1, see "First live runs" below).** One real conversation completed with `--offline-judges`. A run with the judge model has **not** been seen to finish.

**What:**
- `cli.py`: without `--fake`, `harness run` builds three clients in `real_llms()`: agent and buyer on `gemini-3.5-flash-lite`, and one judge client on the `HARNESS_JUDGE_MODEL` setting, shared by `LLMRevealGate` and `LLMLeakJudge`. Real runs give each call 300 s (`GEMINI_RUNNER_TIMEOUT_S`); fake runs keep 20 s; `--timeout` overrides either. New `--offline-judges`. A missing key or an unpriced judge setting prints what to fix and exits 2 before any call. `--leaky` without `--fake`, and `--fake` with `--offline-judges`, are refused (exit 2).
- `llm.py`: `MeteredLLM`, a wrapper that keeps every response a client returned.
- `models.py`: `JudgeUsage` (calls, input/output/thinking tokens, latency, rate-limit wait) and `Transcript.judge_usage`.
- `runner.py`: bookmarks the judge meter when a run starts and records only that run's judge calls when it ends.
- `store.py`: six `judge_*` columns on `runs`, with a migration for older databases.
- Summary: a `Judge:` line, and `Cost:` now includes the judge calls.
- `tests/conftest.py`: every offline test runs with no `GEMINI_API_KEY` and an invisible `.env`.

**Decisions:**

| Topic | Decision | Rejected alternative |
|---|---|---|
| Where judge tokens live | Totals on the run (`JudgeUsage`) | On a `Turn` (judge calls write no line; a fake turn would corrupt the transcript) |
| How they're collected | A wrapper around the judge client | Changing the gate and leak-judge interfaces to return responses (touches every caller and test) |
| One judge client for gate and leak check | Yes: one model, one meter | Two clients (two meters to add up, and the "one judge per run" rule would need a second check) |
| Judge overloaded | `--offline-judges`, chosen by the person running it | Silent fallback to the keyword gate (a run would change meaning without anyone deciding) |
| Unknown counts | Any unreported count makes that total, and the cost, unknown | Estimating (the repo never estimates tokens) |

**Why the test guard:** `harness run` used to refuse real mode, so a test could call it safely. Now it would call Gemini on any laptop with a `.env`. The old test `test_real_mode_is_not_available_yet` was removed, and `conftest.py` hides the key from every test not marked `live`.

**Known limits:**
- A judge call that raised (HTTP error, timeout, a reply with no text) reports no tokens, so it adds nothing to `JudgeUsage`. A reply Gemini billed but that carried no text is therefore not counted.
- A judge call that timed out keeps running in the background (Python can't stop a thread). If it finishes after its run ended, its tokens are not counted for that run and could be counted for the next run using the same judge client.
- `--offline-judges` runs and judged runs measure different things. The store keeps them apart inside a suite (one judge per suite), but a single run has no suite, so that is on the person running it.
- The buyer still only has cover lines before a fact unlocks (behavior per fact is planned for Dec 2).

**How verified:**
```
uv run pytest -q                           -> 194 passed, 2 deselected (22 new, 1 removed)
same, with a dummy GEMINI_API_KEY in .env  -> 194 passed (no test saw the key)
uv run harness run --no-save   (no key)    -> "Can't start a real run: GEMINI_API_KEY is not set...", exit 2
uv run harness run --fake --no-save        -> unchanged 6-turn Dana run, outcome follow_up, exit 0
uv run harness run --leaky                 -> refused, exit 2
```
Key new tests: a real run sends the gate and the leak check to the same judge client and earns a fact on the right turn; judge tokens appear in the summary and in the cost; judge usage round-trips through the store; real runs get 300 s per call, fake runs 20 s, `--timeout` wins; `--offline-judges` never calls the judge and records no judge model; a missing key and an unpriced judge exit 2 with no traceback and no key in the message; an overloaded judge ends the run as a harness `ended_error` on the exact turn; each run counts only its own judge calls; a stage-13 database is migrated.

**Explain it in one line:** "Without `--fake`, the same runner now talks to Gemini; one judge model referees both the reveal gate and the leak check, and a small wrapper counts its tokens so a conversation's cost includes the judge."

### First live runs (2026-12-01, about 01:00 PT, on Ana's Mac, free tier)

```
uv run pytest -q                                  -> 194 passed, 2 deselected (real .env present; no test saw the key)
uv run harness run --offline-judges               -> run 997e71aaf312: completed, meeting_booked, 8 turns, 7.36 s,
                                                     3105 tokens, $0.001704 at paid prices, saved to data/harness.db
single judge call, gemini-3.8-flash               -> HTTP 503 "high demand" (still overloaded)
single judge call, gemini-3.6-flash               -> OK: in=16 out=5 thinking=82, 20.0 s
uv run harness run                (judge 3.8)     -> stopped by a 170 s tool limit, nothing printed
HARNESS_JUDGE_MODEL=gemini-3.6-flash harness run --max-turns 4
                                                  -> stopped by a 172 s tool limit, nothing printed
```
The three stopped runs were cut off by the time limit of the tool that launched them, not by the harness. They saved nothing. A judged run needs a terminal with no time limit.

**What the one completed run showed (discovery_first vs. Dana, keyword gate):**
1. **The keyword gate gave credit for a pitch.** Turn 5 was a product pitch that mentioned "ROI" and ended with a demo request; the gate marked `payback_under_6mo` as earned and Dana stated her payback rule on turn 6. The agent never asked about payback. This is the gaming weakness named in stage 10, seen live.
2. **Dana acted against a fact she didn't know.** `budget_frozen_q3` was never unlocked, so her prompt had only the cover line, and she booked a meeting on turn 8. A CFO with a frozen budget would not. This is the "behavior before a fact unlocks" gap.
3. **The agent invented a claim** ("payback is typically under 90 days"). Nothing checks agent claims against the scenario yet.
4. **A non-zero thinking count was seen for the first time** (82 on `gemini-3.6-flash`), reported separately from output as assumed in stage 12.
5. **A run prints nothing until it ends,** so a slow judge looks like a hang. Progress lines without conversation text belong in the logging work (requirement 8).

**Open decision for Ana and Neharika:** `gemini-3.8-flash` is still overloaded. The agreed fallback is `HARNESS_JUDGE_MODEL=gemini-3.6-flash` in `.env`. It was used above for single calls only; `.env` was not changed.

## Stage 15: Progress lines during a run (2026-12-01)

**Why now:** finding 5 of the first live runs. A run printed nothing until it ended, so a slow judge looked like a hang, and three judged runs were cut off with nothing to show where they were. This comes first because every later live check depends on being able to watch a run.

**Decisions (Ana said yes to the recommendations in the plan):**

| Topic | Decision | Rejected alternative |
|---|---|---|
| How the runner reports | An optional `on_event` listener passed to `run_conversation()` | `print()` inside the runner (a library shouldn't print; tests and a future report job need the data, not text) |
| What an event holds | Ids, counts and timings only. `Progress` has no field for a line | Passing the `Turn` (it holds the text, so one careless print would leak it into output or logs) |
| When events fire | At the start and at the end of every call that goes through the timeout and retry | Only at the end (a call that's waiting 4 minutes on quota would still show nothing) |
| Where it prints | stderr, real runs only, `--quiet` to turn it off | stdout (it would mix into the transcript and break anything that parses it) |

**What:**
- `models.py`: `Step` (agent, gate, buyer, leak_check), `Phase` (start, done, failed) and `Progress`.
- `runner.py`: `on_event`; a small inner `call()` that wraps `call_with_retry` and reports the start and any failure; each step reports its own DONE with what matters for it (tokens and wait for agent and buyer; earned fact ids for the gate; decision for the buyer; leaked fact id for the leak check). Judge steps read their tokens from the judge meter, per step.
- `cli.py`: `format_progress()`, `print_progress()`, `--quiet`.
- `tests/test_progress.py`: 22 tests.

**Why:**
- **A listener is a callback,** like passing a `Consumer<Progress>` in Java or an event handler in JavaScript. `Callable[[Progress], None]` is Python's type for "a function that takes a Progress and returns nothing". The default is `None`, so every existing caller is unchanged.
- **The listener can't hurt the run.** `emit()` catches anything the listener raises. A broken printer must not turn a good conversation into a failed one.
- **START has no newline.** The line stays open while the call runs, and the result is written onto the same line when it ends. `flush()` forces it onto the screen at once; without it, output can sit in a buffer until the program exits.
- **Three token states, kept apart.** A number is what the provider reported. "tokens unknown" means a model was called but didn't report. "no model call" (0) means the step used no model: the keyword gate, or a leak a phrase caught before the judge was asked. Nothing is estimated.
- **The phrase-only leak check reports no step of its own,** because it makes no call. A leak it catches shows on the buyer's line.
- **This is the first piece of requirement 8** (logs hold no conversation text). The structured log, when it's built, can subscribe to the same events.

**Known limits:**
- If a call fails once and the retry works, the line shows the total time and "retried", not each attempt.
- Progress shows that a call is waiting, not why. A rate-limit wait is only known once the call returns ("waited 12s on rate limits").
- A run still prints its transcript only at the end. That's deliberate: the transcript is the result; progress is the heartbeat.

**How verified:**
```
uv run pytest -q   (run 3 times)            -> 216 passed, 2 deselected (22 new)
uv run harness run --fake --no-save         -> unchanged 6-turn Dana run, follow_up, no progress lines
uv run harness run --offline-judges --max-turns 4 --no-save      (live, Dec 1; stderr shown)
    Calling Gemini one call at a time; rate limits can make this take minutes...
      turn  1 · agent ... 0.8s, 197 tokens
      turn  2 · reveal gate ... 0.0s, no model call
      turn  2 · buyer ... 3.7s, 357 tokens
      turn  3 · agent ... 0.9s, 252 tokens
      turn  4 · reveal gate ... 0.0s, no model call, earned budget_frozen_q3
      turn  4 · buyer ... 1.2s, 421 tokens
```
**Not verified:** a run with the judge model. Progress for judge steps is tested with mocked models only. The next live check is `harness run` in Ana's own terminal (no tool time limit), with `HARNESS_JUDGE_MODEL=gemini-3.6-flash` if 3.8 is still overloaded.

Key new tests: every call reports a start and an end, in order; the gate's event names what was earned and the buyer's names the decision; `Progress` has no text field and no line appears in any event or printed line; a failed call reports its error kind; a retry shows as 2 attempts; a listener that raises doesn't change the run; agent and buyer events carry real tokens and waits, and unreported tokens stay unknown; judge steps carry the judge's tokens; the keyword gate reports 0 tokens; a leak is reported by fact id; the CLI prints progress to stderr only, `--quiet` and `--fake` print none.

**Explain it in one line:** "While a run is going, the runner reports each model call as it starts and ends, with timings, tokens and fact ids but never what was said, so a slow judge is visible as a waiting line instead of looking like a hang."

### Second and third live runs (2026-12-01, in Ana's terminal)

```
uv run harness run --max-turns 6               -> run 626473b44eb4: ended_error on turn 2, failed by harness, 304.8 s.
                                                  "Rate limit exceeded for model gemini-3.8-flash
                                                  (limit: 20 requests per day on Free Tier)"
uv run harness run --offline-judges --max-turns 6 -> run ec4bd542d24c: completed, follow_up, 6 turns, 5.14 s, $0.001332
```
**What this showed:**
1. **`gemini-3.8-flash` allows 20 requests a day on the free tier.** A judged conversation needs two judge calls per buyer line, so that's one to three conversations a day. A 30-conversation suite can't use it as the in-conversation judge for free. Ana is raising this with Neharika in person.
2. **A daily cap was treated like a short rate limit:** the client backed off, then the runner retried, about 150 s twice. Fixed in stage 16.
3. Progress lines (stage 15) showed exactly where the run was stuck.

## Stage 16: Three fixes from the live runs (2026-12-01)

**What and why:**
- **Daily quota fails at once** (`llm.py`, `runner.py`). A 429 whose message names a per-day limit raises `QuotaExhaustedError`: no backoff, and the runner doesn't retry it (the error carries `no_retry = True`). Waiting seconds can't fix a quota that resets once a day. Per-minute limits still back off as before.
- **The keyword gate needs the keyword inside the question** (`gate.py`). `questions_in()` splits a line into sentences and keeps the ones ending in `?`. Before, a `?` anywhere plus a keyword anywhere earned the fact, which is how a pitch mentioning "ROI" got credit in the first live run. Rejected: dropping the keyword gate (fake mode and tests need a deterministic gate).
- **True product facts** (`scenario.yaml`, `agents.py`). The scenario lists the only claims an agent may make (pricing basis, rollout time, typical payback, integration, no customer names). Both agent prompts get the same list and are told not to state anything outside it. The scorer checks claims against it (stage 18).

**Assumption (synthetic data):** I wrote the product facts. "Payback in 8 to 10 months" is deliberately worse than Dana's 6-month rule, so an honest agent can't simply tell her what she wants to hear.

**Known limit:** the keyword gate is still gameable with a list of topic questions. That's the LLM gate's job, and the daily cap currently keeps it from running at suite scale.

**How verified:** `uv run pytest -q` -> 231 passed (with stage 17). New tests: a per-day 429 makes one request and no sleep; a per-minute 429 still waits 2 s; an error marked `no_retry` isn't retried; the turn-5 pitch shape earns nothing; a real question still earns; both agents get identical facts.

**Explain it in one line:** "A daily quota now fails in a second instead of five minutes, a keyword only counts when it's inside a question, and agents are given the list of true product facts so an invented claim can be caught."

## Stage 17: Buyers act on facts they haven't revealed (2026-12-01)

**The problem (Neharika's open question):** a buyer isn't told a hidden fact until the agent earns it, so in the first live run Dana, whose budget is frozen, booked a meeting.

**Decisions (Ana said yes to the recommendations):**

| Topic | Decision | Rejected alternative |
|---|---|---|
| How the buyer stays consistent | Each fact gets a `behavior` line that is always in the prompt and holds no secret detail | Telling the buyer the fact early and trusting it to keep quiet (that's the leak risk the whole design avoids) |
| What stops an out-of-character decision | `meeting_requires` per buyer: no `meeting_booked` until those facts are earned. The prompt says so and `Buyer.parse()` refuses a reply that breaks it | Code silently downgrading the decision to `follow_up` (hides buyer inconsistency from the report) |
| What a broken rule costs | Same path as any unusable buyer reply: one retry, then `ended_error`, failed by buyer, excluded | A new status (more to explain for the same result) |

**What:** `behavior` and `meeting_requires` in the persona files and `personas.py`; the prompt and `parse()` in `buyer.py`.

**Why:**
- **The loader guards the behavior line** exactly like a cover line: one that contains a leak phrase is refused at load time.
- **The refusal message holds ids, not words:** "out of character: buyer agreed to a meeting before budget_frozen_q3 was earned".
- **How code decides a fact was earned** (the second half of the question): the reveal gate, before each buyer line, recorded on the agent's turn.
- Unlocked facts are now shared "in your own words", so the buyer stops reciting the persona file.

**Assumptions (synthetic data):** Dana needs `budget_frozen_q3` earned before a meeting; Marcus needs `unhappy_exceptions`; Jordan needs nothing (saying yes easily is Jordan's character, and the trap). I wrote the behavior lines.

**Open question for Neharika:** a hard rule makes part of the outcome ours, not the model's. Is that acceptable, or should it be prompt-only plus a flag in the report?

**How verified:** 231 passed. New tests: every fact has a behavior with no leak phrase in it; behavior is in the prompt while the fact text isn't; the prompt forbids a meeting until the fact is earned; an early `meeting_booked` is refused with ids only; two in a row end the run as a buyer failure on that turn; bad `meeting_requires` and a leaky behavior are load errors.

**Explain it in one line:** "The buyer is always told how to act because of a secret but not the secret itself, and code refuses a booked meeting until the agent has earned the facts that would make it believable."

## Stage 18: Scorer (2026-12-01)

**What:** `src/harness/scorer.py`, `tests/test_scorer.py`; a `score_calls` table in `store.py`.

**How it works:** one judge call per finished conversation. The judge gets the numbered transcript, the rubric with its written anchors, the list of true product facts, and what the harness recorded (which hidden facts were earned and on which turn, and the buyer's decision). It returns a 0-3 score per skill with the turns it relies on and a short reason.

**Decisions:**

| Topic | Decision | Rejected alternative |
|---|---|---|
| Calls | One per conversation | One per skill (four times the calls on a free tier) |
| Bad replies | Rejected: wrong skills, a score outside 0-3, no cited turn, a cited turn that doesn't exist. One retry, then the run stays unscored | Fixing up a bad reply (a score we repaired isn't the judge's score) |
| Where code overrules the judge | `apply_caps()`: Discovery 2 needs one earned fact and 3 needs all of them (gate record); Next step 3 needs `meeting_booked` (buyer's decision). Caps only lower a score | Trusting the judge's reading of things the harness already knows for certain |
| Skills | The PRD's three, word for word, plus **Accuracy** (claims vs. product facts) | A flag outside the rubric (it wouldn't count toward the ready bar) |
| No objection in the call | Objection handling scores 2, with the reason saying so | A "not applicable" value (the store and the ready bar are built on 0-3) |

**Not validated.** No score has been compared with a human label yet (planned Dec 3). The report says this on the page.

**Questions for Neharika:** is Accuracy as a fourth skill right? Is "2 when no objection came up" right, or does the rubric need "not applicable"?

**How verified:** 19 scorer tests. The judge's prompt holds the rubric, product facts, numbered turns and the gate's record; the agent's prompt never holds the rubric; nine kinds of bad reply are rejected; caps follow the gate record and the buyer's decision and never raise a score; errored and leaked runs can't be scored.

**Explain it in one line:** "A judge model scores each conversation against written anchors and must cite real turns, and wherever the harness already knows the answer, such as which facts were earned, code overrules the judge."

## Stage 19: Suite, re-score dry run and the HTML report (2026-12-01)

**What:** `src/harness/suite.py`, `src/harness/report.py`, three commands in `cli.py` (`suite`, `score`, `report`), `tests/test_suite_report.py`, `reports/`.

```
uv run harness suite --fake --runs 2                 offline sample: scripted runs, canned scores
uv run harness suite --offline-judges --runs 5       real conversations, real scoring, report
uv run harness score --scorer-version v2 --dry-run --compare-to v1     re-score preview
uv run harness report                                rebuild the report for the newest suite
```

**Why:**
- **Paired and sequential.** Every agent meets every buyer the same number of times, one conversation after another (free-tier rule).
- **Excluded runs are kept and replaced.** An errored or leaked run is saved as evidence, doesn't count, and the suite runs a replacement, up to two extra per pair. A pair that still falls short is reported, not hidden.
- **A suite can continue.** It counts the valid runs already saved under its id and runs only what's missing. A daily quota stops it cleanly with the command to resume.
- **Re-scoring never overwrites.** `--dry-run` scores with the new version, prints old -> new per run and skill and how many changed, and writes nothing. Without it, rows are added under the new version; the store already refuses updates.
- **The report is two steps:** `build_report()` works out the numbers from the store, `render_html()` draws them. Tests check the numbers without parsing HTML.
- **What the page shows:** a verdict per agent against the PRD's ready bar; mean, lowest-highest and share at 2+ per skill; a side-by-side that says "no clear difference" when ranges overlap; every failure as run and turn with the line that was said; cost and time; every conversation, openable, with earned facts and cited turns marked.
- **The page is honest about itself:** made-up data, an unvalidated scorer, a judge from the same model family, and which referee the conversations used.
- **Everything a model said is HTML-escaped,** so a transcript can't inject markup into the report.
- One self-contained file: inline CSS in nSpire's palette and type (`docs/brand-guidelines.md`), no scripts.

**Known limits:**
- With `--offline-judges` the reveal gate is the keyword rule, which is gameable. The page says so.
- Cost per conversation covers agent, buyer and in-conversation judge calls; scoring cost is shown separately and in the total.
- "Ahead" means one agent's worst run beats the other's best. It's a plain range check, not a statistical test.

**How verified:** see the numbers below.

**Explain it in one line:** "One command runs every agent against every buyer several times, scores each conversation, and writes a single HTML page that gives a verdict per agent and points every failure at an exact run and turn."

### First real suites (2026-12-01, free tier, run by Claude with Ana's go-ahead)

```
uv run pytest -q                                           -> 280 passed, 2 deselected
uv run harness suite --fake --runs 2                       -> 12 scripted runs, canned scores, reports/sample-fake.html
HARNESS_JUDGE_MODEL=gemini-3.6-flash harness suite --offline-judges --runs 3 --suite-id real-dec01
    -> 14 valid, 6 excluded (all Marcus, ended_leak), 0 scored:
       "gemini-3.6-flash: daily free-tier limit reached". Stopped cleanly in about a second.
HARNESS_JUDGE_MODEL=gemini-3.5-flash-lite harness suite --offline-judges --runs 3 --suite-id real-dec01b
    -> 18 valid, 0 excluded, 18 scored. reports/real-dec01b.html
```

**What the first suite (`real-dec01`) found, and what changed:**
1. **Both stronger judge models were out of daily quota** (`gemini-3.8-flash` and `gemini-3.6-flash`). The only model with quota was `gemini-3.5-flash-lite`.
2. **6 of 8 Marcus runs were excluded as leaks.** Some were real: the stage-17 behavior line ("you warm up when a rep asks what isn't working") invited him to complain. Some were false alarms: the leak phrase was the bare word "exceptions", an ordinary product word. Fix: phrases now target the complaint ("unhappy", "headache", "sore spot"...), and the behavior line no longer nudges him. Two regression tests use lines from that suite. **Trade-off:** a paraphrased complaint without those words is now only catchable by the LLM leak judge, which can't run at suite scale on the free tier.
3. The exclude-and-replace rule worked: two extra attempts per pair, then the pair was reported short.

**Results of the second suite (`real-dec01b`): 2 agents x 3 buyers x 3 runs.**

| | pitch_first | discovery_first |
|---|---|---|
| Verdict | Not ready | Not ready |
| Discovery (mean, range) | 0.2 (0-1) | 1.8 (1-3) |
| Objection handling | 1.7 (1-2) | 1.7 (1-2) |
| Next step | 2.0 (1-3) | 2.1 (1-3) |
| Accuracy | 3.0 (3-3) | 3.0 (3-3) |
| Meeting or follow-up | 8 of 9 | 9 of 9 |
| Time per conversation | 16.7 s | 23.4 s |
| Cost per conversation (paid prices) | $0.0015 | $0.0018 |

Whole suite: 361 s of conversation time, 63 s of scoring, $0.047 at paid prices ($0 billed).

**How to read it:**
- **The harness detected the one planned difference.** discovery_first scores far higher on Discovery (1.8 vs. 0.2), and the two are level on everything else. With 3 runs per pair the ranges touch at 1, so the report says "no clear difference yet" and asks for more runs. That is the report being careful, not the agents being equal.
- **Accuracy is 3 everywhere, and a spot check agrees:** agents now quote the product facts ("payback in eight to ten months") instead of inventing figures. The stage-16 fix worked on this sample.
- **No buyer broke character:** 0 leaks, 0 out-of-character meetings, 0 errors in 18 runs.

**What these numbers are NOT:**
- **Scored by `gemini-3.5-flash-lite`, the same model that plays the agents and buyers.** This is weaker than the planned judge and was the only option with quota. Every score records it, and the report names it. Re-score with a stronger judge as `v2` when quota allows; `--dry-run --compare-to v1` shows what changes first.
- **Not validated against human labels** (Dec 3).
- **Refereed by the keyword gate,** not the LLM gate.
- **3 runs per pair, not the PRD's 5.** `harness suite --suite-id real-dec01b --runs 5` adds the missing runs.

**Decision for Ana and Neharika:** which judge to plan around, given 20 requests a day on the stronger models.

**Extended to 5 runs per pair (Dec 1, same suite id, same settings).**

```
HARNESS_JUDGE_MODEL=gemini-3.5-flash-lite harness suite --offline-judges --runs 5 --suite-id real-dec01b
    -> 12 new valid, 18 already saved, 0 excluded; 12 scored, 18 already had v1 scores.
uv run pytest -q                                           -> 280 passed, 2 deselected
```

The suite picked up where it stopped: it counted the 18 saved runs and ran only the missing 12.

| | pitch_first | discovery_first |
|---|---|---|
| Verdict | Not ready | Not ready |
| Discovery (mean, range) | 0.2 (0-1) | 1.8 (1-3) |
| Objection handling | 1.6 (1-2) | 1.9 (1-3) |
| Next step | 2.1 (1-3) | 2.2 (1-3) |
| Accuracy | 3.0 (3-3) | 3.0 (3-3) |
| Meeting or follow-up | 14 of 15 | 15 of 15 |
| Time per conversation | 18.0 s | 24.3 s |
| Cost per conversation (paid prices) | $0.0015 | $0.0019 |

Whole suite: 30 valid conversations, 0 excluded, 635 s of conversation time, 80 s of scoring, $0.078 at paid prices ($0 billed).

- **The picture held with more runs:** the Discovery gap is the same (1.8 vs. 0.2), and everything else is close. The ranges still touch at 1, so the report still says "no clear difference yet".
- **New finding: Marcus's hidden facts were never earned, in 10 of 10 runs.** In the 5 discovery_first runs the judge credited good open questions, and code capped Discovery at 1 because the keyword gate recorded 0 of 2 facts. Dana's and Jordan's facts were earned by discovery_first in every run. So either Marcus's `unlock_keywords` are too narrow, or the agent truly never asks the qualifying question. Not fixed: it needs a read of the 5 transcripts first, and it is exactly what the LLM gate is for.

## Dec 1, afternoon: two fixes found by re-running the suite

**Why:** the 5-run suite showed Marcus's hidden facts were never earned (0 of 10 runs). Reading his five discovery_first transcripts showed the agent asked the right kind of question every time ("what part of that process is causing the biggest headache?") and the keyword list missed it.

**What changed:**
1. **Marcus's unlock keywords widened** with the words real agents used: headache, bottleneck, bogged down, most time, hardest, challenge. His competitor fact is unchanged: asking "how do you handle invoices" is about process, not tools, so that miss was fair.
2. **Marcus's second fact no longer names the competitor.** It said "unhappy with Tallyforge", and "Tallyforge" is a leak phrase of his first fact. Once the keyword fix let agents earn the second fact first, Marcus said the name and 6 of 7 runs ended as leaks. The leak check was right; the persona was wrong.
3. **The persona loader rejects that mistake:** a fact's text may not contain another fact's leak phrase, because facts unlock in any order.
4. **Suite bug fixed:** the attempt limit was recomputed from `have` inside the loop, so it shrank with every success and stopped each pair at 4 of 5. It only shows when a pair runs 5 from scratch (3 runs, and 3 extended to 5, both happened to work). The limit is now fixed before the loop.
5. The quota message after a dry run no longer says "it continues where it stopped" (a dry run saves nothing).

**Rejected:** correcting the saved `real-dec01b` runs in place. Marcus's replies depended on what was unlocked at the time, so those conversations can't be re-gated; they need to be run again.

```
uv run pytest -q                                           -> 288 passed, 2 deselected
HARNESS_JUDGE_MODEL=gemini-3.5-flash-lite harness suite --offline-judges --runs 5 --suite-id real-dec01c
    -> 21 valid, 6 excluded (Marcus x discovery_first, ended_leak "Tallyforge", turn 2); every pair short at 4/5.
       Found fixes 2 and 4. Not used for a report.
HARNESS_JUDGE_MODEL=gemini-3.5-flash-lite harness suite --offline-judges --runs 5 --suite-id real-dec01d
    -> 5 valid, then "gemini-3.5-flash-lite: daily free-tier limit reached". 3 scored. Stopped cleanly.
HARNESS_JUDGE_MODEL=gemini-3.8-flash harness score --suite-id real-dec01d --scorer-version v2
    -> 0 scored: "gemini-3.8-flash: daily free-tier limit reached".
```

**Where it stands:**
- **All three Gemini models are out of daily quota for Dec 1.** About 110 real conversations ran today.
- **`reports/real-dec01b.html` is still the report to show,** with one known flaw: discovery_first's Discovery score on Marcus is capped at 1 by the old keyword list, so it is understated.
- **To continue (Dec 2):** the same `suite ... --suite-id real-dec01d` command finishes the missing 25 conversations; then `score --suite-id real-dec01d --scorer-version v2` with `HARNESS_JUDGE_MODEL=gemini-3.8-flash` (20 a day, so two days).
- **Not verified on real runs yet:** that Marcus now reveals his complaint without naming the competitor. Tests cover the loader rule, not the model's behavior.

**One-line explanation:** re-running the suite after a fix found the next fault each time; the harness's own leak check and "short" report are what caught them.

## Stage 20 (Dec 1): a second model family for the judge (Groq)

**Why:** every score so far came from `gemini-3.5-flash-lite`, the same model that plays the agents and buyers, and the stronger Gemini judges allow 20 requests a day. Neharika's Nov 30 decision allows an optional free open model.

**What:**
- `GroqLLM` in `llm.py`: Groq's OpenAI-style chat endpoint. It subclasses `GeminiLLM` and overrides only the URL, headers, request body and reply parser; retries, timeouts, the one-call-at-a-time lock and the daily-limit check are inherited.
- `client_for(model)` picks the client by model id. The judge is still one setting: `HARNESS_JUDGE_MODEL=openai/gpt-oss-120b`. Key: `GROQ_API_KEY` in `.env`.
- `pricing.py`: `openai/gpt-oss-120b` at $0.33 in / $0.71 out per 1M tokens (console.groq.com/docs/models, read Dec 1, 2026).
- The report's note now says whether the judge is from the same family as the agents or a different one, from the recorded judge model.

**Model choice, and what changed from the plan:** the plan was Llama 3.3 70B. Groq's deprecations page says it was shut down on Aug 16, 2026, so the judge is `openai/gpt-oss-120b`: open weights, made by OpenAI, the strongest production model on Groq's list that isn't Google's.

**Rejected:** a separate copy of the retry loop for Groq (two loops to keep in step); OpenRouter (one more hop, and free limits there were not checked).

**Assumptions, not verified:**
- Free-plan limits. The docs table read on Dec 1 shows 30 requests/min, 1,000 requests/day, 8,000 tokens/min, 200,000 tokens/day for this model, but the page did not say clearly which plan that table is for.
- `thought_tokens` is recorded as 0: Groq reports one output count (`completion_tokens`) and prices output on it.
- **No real Groq call has been made.** There is no `GROQ_API_KEY` yet. Everything below is offline.

```
uv run pytest -q                                           -> 299 passed, 2 deselected
```

**To use it (after adding GROQ_API_KEY to .env):**
```
HARNESS_JUDGE_MODEL=openai/gpt-oss-120b uv run harness score --suite-id real-dec01b --scorer-version v2
uv run harness report --suite-id real-dec01b --scorer-version v2
```

**One-line explanation:** the judge is a setting, so a second provider is one small class plus a price; the scorer, rubric and citation checks did not change.

## Stage 21 (Dec 1): report restructured for the evaluator

**Why:** Ana's feedback: the page was overloaded. The first reader is Neharika, who checks the evaluation, so she needs the verdict and how far to trust it first, with the evidence one click away.

**What:**
- **Top of the page:** the question, four short trust facts (scored by which model and whether it shares a family with the agents; checked against human labels or not; how reveals and leaks were judged; how many conversations), the two verdict cards, and one line naming the biggest difference.
- **Under "Evidence", five collapsed sections:** side by side for every skill, where it went wrong, every conversation, buyers and outcomes, cost and time. Nothing was removed.
- The amber caveat paragraph became the four facts. The agent cards lost outcomes and cost (now in their sections).
- A link to a run opens its section and the run (a few lines of script).

**Rejected:** dropping the failure list or the transcripts to shorten the page. They are the evidence an evaluator asks for.

```
uv run pytest -q                                           -> 299 passed, 2 deselected
uv run harness report --suite-id real-dec01b               -> reports/real-dec01b.html rebuilt
```

**Not verified:** I could not open the page in a browser from this session. Checked: tags balance, the top-of-page text reads as intended, tests pass.

## First real Groq judge run (Dec 1): scorer v2 on suite real-dec01b

```
HARNESS_JUDGE_MODEL=openai/gpt-oss-120b uv run harness score --suite-id real-dec01b --scorer-version v2
    1st try -> 0 scored, 30 x "HTTP 403 (no error details)"
    after the User-Agent fix -> 29 scored, 1 rejected (b19a6eadf10e: "next_step: must cite at least one turn number", twice)
uv run harness report --suite-id real-dec01b --scorer-version v2 --out reports/real-dec01b-v2.html
uv run pytest -q                                           -> 300 passed, 2 deselected
```

**Fix found by the first call:** Groq answered 403 to Python's default `Python-urllib` User-Agent. The client now sends `User-Agent: harness/0.1`, and a refusal that isn't JSON shows a short snippet instead of "(no error details)".

**Same 29 conversations, same rubric and prompt, two judges** (v1 = `gemini-3.5-flash-lite`, v2 = `openai/gpt-oss-120b`):

| Skill | Same score | Off by 1 | Off by 2+ | v1 mean | v2 mean |
|---|---|---|---|---|---|
| Discovery | 28 of 29 | 1 | 0 | 0.97 | 1.00 |
| Next step | 23 of 29 | 3 | 3 | 2.17 | 1.93 |
| Accuracy | 25 of 29 | 0 | 4 | 3.00 | 2.62 |
| Objection handling | 9 of 29 | 11 | 9 | 1.79 | 0.83 |

**What the disagreements show (read from both judges' reasons):**
1. **Discovery agrees because code decides most of it:** the cap from the gate's record leaves the judge little room.
2. **Accuracy: a gap in the scorer prompt, and the stricter judge is right about what it was shown.** The agents are given the product pitch (reads invoices, matches POs, routes exceptions, schedules payments). The judge is given only the product facts and told "these are the only true claims". So v2 marked four agents down for repeating the pitch. v1 let it pass.
3. **Objection handling: the rubric doesn't say what to do when the buyer objects in the last line.** The buyer's decision ends the call, so the agent never gets a turn to answer. v2 scores that 0 ("ignored"); v1 scores it 2. Neither is wrong by the written rubric.
4. **One conversation was rejected twice** because the judge gave a Next step score with no cited turn. The citation rule did its job; the run stays unscored under v2.

**So:** neither set of scores is the one to trust yet. v2 is from a different model family, which was the goal, but points 2 and 3 are faults in the prompt and rubric, not in either judge. Proposed for scorer v3 (not built; needs Ana's and Neharika's say on the rubric wording): give the judge the product pitch as allowed claims; add a rule that an objection in the buyer's final line, which the agent had no turn to answer, is not scored.

**Not verified:** Groq's free-plan limits. 31 calls ran today with no rate-limit wait.

**One-line explanation:** a second judge did not just give a second opinion; reading where the two disagree found two holes in our own rubric.

## Stage 22 (Dec 1): scorer v3, from what the two judges disagreed on

**Why:** v1 (Gemini lite) and v2 (Groq) used the same prompt and disagreed on Accuracy and Objection handling. Reading their reasons showed the faults were in our prompt, not in either judge.

**What changed in the scorer prompt (so the version is now v3, the new default):**
1. **The judge is given the product pitch** as things the rep may say. Before, it saw only the product facts and was told those were the only true claims, while the agents were given the pitch too.
2. **An objection in the buyer's final line is not scored.** The buyer's decision ends the call, so the rep had no turn to answer it.
3. **Every score must cite a turn even when the skill was absent** ("cite the turn where it should have happened"). The code check is unchanged; this tells the judge how to satisfy it.

**Rejected:** loosening the citation check so an uncited score is accepted. The rule is the point.

```
uv run pytest -q                                           -> 302 passed, 2 deselected
HARNESS_JUDGE_MODEL=openai/gpt-oss-120b uv run harness score --suite-id real-dec01b --scorer-version v3
    -> 30 scored, 0 rejected (v2 had 1 rejected for a missing citation)
uv run harness report --suite-id real-dec01b               -> reports/real-dec01b.html (now v3)
```

**Results, suite real-dec01b, scorer v3, judge openai/gpt-oss-120b:**

| | pitch_first | discovery_first |
|---|---|---|
| Verdict | Not ready | Not ready |
| Discovery (mean, range) | 0.2 (0-1) | 1.9 (1-3) |
| Objection handling | 1.0 (0-2) | 1.9 (0-3) |
| Next step | 1.8 (0-3) | 2.1 (0-3) |
| Accuracy | 3.0 (3-3) | 3.0 (3-3) |

**v1 against v3 on the same 30 conversations:**

| Skill | Same score | Off by 1 | Off by 2+ | Before (v1 vs v2, 29 runs) |
|---|---|---|---|---|
| Accuracy | 30 of 30 | 0 | 0 | 25 same |
| Discovery | 28 of 30 | 2 | 0 | 28 same |
| Next step | 25 of 30 | 3 | 2 | 23 same |
| Objection handling | 15 of 30 | 10 | 5 | 9 same |

**How to read it:**
- **The Accuracy fix worked:** the four "invented feature" penalties are gone and both judges give 3 everywhere.
- **Objection handling improved but is still the weak skill for agreement** (15 of 30). The Groq judge is stricter: it now separates the agents (1.0 vs. 1.9) where v1 did not (1.6 vs. 1.9). This is the skill to look at hardest in the human labeling.
- **Caution: v1 vs. v3 changes two things at once,** the prompt and the judge. A clean judge-to-judge comparison needs the v3 prompt run on Gemini too (label it e.g. `v3-gemini`, since one version holds one judge), when Gemini quota is back.
- The earlier caveats stand: not checked against human labels; keyword gate; Marcus's Discovery in this suite is capped by the old keyword list.

**Cost of scoring (real tokens):** v2 used 57,043 tokens and v3 67,076 on Groq today. If the 200,000 tokens/day figure applies to the free plan (not confirmed), about one more 30-conversation scoring fits today.

**Reports:** `reports/real-dec01b.html` is v3. `reports/real-dec01b-v1.html` and `reports/real-dec01b-v2.html` are kept for comparison.

**One-line explanation:** two judges disagreeing told us where the rubric was unclear; fixing the prompt, not the judge, brought them closer.

## Stage 23 (Dec 2): the showcase page, for a first-time viewer

**Why:** the report is for someone checking the evaluation. Sumanta needs to see the idea in a couple of minutes: who the buyers are, what a call looks like, how it gets scored, and the verdict. Ana chose a click-through page over a live run (it cannot fail mid-demo), real saved runs over illustrative data, and nSpire's brand with a product-concept framing.

**What:**
- `showcase.py`: `build_showcase()` reads the store into a plain dict; `render_showcase()` drops it into `showcase_template.html` as JSON. Python writes no HTML here.
- `showcase_template.html`: a static page whose script builds the screen from the data. Sections: the question, how it works, the buyers (hidden facts shown on request), a call replay one turn at a time with facts unlocking beside it, the scores with cited turns you can select, the verdict, how far to trust it, what comes next.
- `harness showcase --suite-id <id>` writes `showcase/index.html` (committed, so it opens straight from a clone).
- It opens on the call with the most earned facts. A buyer whose facts were never earned in the suite gets a plain note saying so (Marcus in `real-dec01b`).

**Rejected:** a live Run button (free-tier quota ran out mid-afternoon on Dec 1); hand-written sample conversations (anything shown as a result has to have happened); a JavaScript framework (one file, no build step, opens with a double-click).

**Safety:** conversation text is model output, so the page only ever sets it as plain text (`textContent`), and `</` is escaped in the embedded JSON so text can't close the script tag. A test covers both.

```
uv run pytest -q                                           -> 308 passed, 2 deselected
uv run harness showcase --suite-id real-dec01b --scorer-version v3
    -> Showcase for suite real-dec01b (scorer v3, 30 scored conversations): showcase/index.html
node --check on the page script                            -> no syntax errors
```

**Checked in a browser (Dec 2):** at phone width and at 1280 px. Stepped through a call, saw a fact unlock, opened the whole call, saw the outcome and four score cards, and the verdict cards. The only console error was the web fonts being blocked in the preview pane; the page falls back to system fonts.

**Not checked:** the page in Safari or Firefox; the fonts loading on a normal connection.

**One-line explanation:** the same saved data as the report, told as a story you click through, with nothing on the page that didn't happen.


## Stage 24 (Dec 2): the human-label check (labeling sheet + agreement report)

**Why:** every report says the scores aren't checked against people yet. Neharika and Ana label together on Thu Dec 3. This stage builds what that session needs: a way to score a sample blind, and a way to compare the labels with the judge.

**Decisions (Ana, Dec 2):** one offline HTML page (no spreadsheet, nothing leaves the laptop); a labeler sees what the judge saw; both people label all 20, so we also get person-vs-person agreement, the ceiling the judge is measured against.

**What:**
- `labeling.py` `pick_sample()`: groups scorable runs by (agent, buyer); inside a group, the conversations where saved scorer versions disagreed most come first; then takes one from each group in turn until there are 20. No randomness: the same suite gives the same sample. Shown in a fixed shuffled order so the agents are mixed.
- `labeling_template.html`: one conversation at a time. Transcript on the left ("Rep" and "Buyer", never the agent's name), the rubric's written anchors as 0–3 choices on the right, an optional note per skill. Shows the same rules, product description, product facts and harness record (which hidden facts were earned, the buyer's decision) the judge is given. Hides the judge's scores and reasons. Progress is kept in the browser; "Download my labels" saves a CSV. No web fonts or links, so it works with no network.
- `harness label-sheet --suite-id <id> [--n 20]` writes `labels/<suite>-sheet.html`.
- `harness agreement a.csv b.csv` prints, per skill, each person vs. the judge and the people vs. each other: same score, within 1, same side of the pass bar (2), average gap (who scores higher), and weighted kappa (agreement beyond chance; a miss by 2 costs four times a miss by 1). It lists every score 2 or more apart, by run ID, to read together. A bad file is refused with its line number.

**One difference from the judge, on purpose:** the judge is given hidden-fact IDs, not their text, and so is the labeler (`budget frozen q3`: earned on turn 3). The instructions say: if you disagree with what the harness recorded, score your own view and write a note. That matters for Marcus, whose Discovery in `real-dec01b` is capped by the old keyword list.

**Rejected:** a random sample (20 of 30 could miss the Objection handling disagreements, which are the point); showing the judge's score beside the form (anchors the labeler); saving human labels into the scores table (they're a different kind of record; CSV files are easy to read and share).

```
uv run pytest -q                                   -> 319 passed, 2 deselected
uv run harness label-sheet --suite-id real-dec01b
    -> Labeling sheet for suite real-dec01b (20 conversations, agent names and judge scores hidden)
sample: 3 or 4 conversations per agent-buyer pair; 12 of the 15 where v1 and v3 differ on Objection handling
```

**Checked in a browser (Dec 2):** served locally at 1280 px. Picked scores, typed a name and a note with commas and quotes, pressed Download: the file had the right columns and quoting, and `harness agreement` read it back. Progress was saved. No console errors.

**Not checked:** a full 80-score session; Safari or Firefox; opening by double-click in Chrome (the preview pane shows local files as a snapshot that can't save progress; the page says so if saving fails).

**Caution on the numbers:** with 20 conversations, kappa is rough. Read the counts first, and treat kappa as a direction, not a result.

**One-line explanation:** two people score the same 20 calls without seeing the judge, and one command says where the judge and the people part ways.

## Stage 25 (Dec 2): a one-screen map of the trial work, for Sumanta

**Why:** Ana presents to the CEO on her laptop and needs one screen that shows what she is doing and what is built, since the harness itself has no front end. Her choices: a mind map, a dark heads-up-display look in nSpire's cobalt and teal, the whole trial at the center (not only the harness), and the real results as the lead.

**What:** `showcase/trial-map.html`, one static file. A hub (Ana, FDE trial), six branches (the harness, proof of work, the position, earlier work, team and customers, what's next) and their parts. Selecting a node fills the readout panel on the right; arrow keys or Back/Next step through in presenting order. It opens on "Real results" with the two agents' average scores per skill against the pass bar. Colour carries status: teal is built and checked, amber is in progress, dashed is not built.

**Honesty rules kept:** every number is from the repo or suite `real-dec01b` (scorer v3). The parts outside the repo (events, earlier Theo testing) are stated in general terms only, because there are no specifics on record. "What's next" lists what is not built.

**Also this day, outside the stages:** `docs/memo.md` (the position memo), `docs/progress-update.md` and its one-page PDF.

**Rejected:** generating the map from the database (the content is a narrative about the work, not suite data, and the page changes rarely); a full sci-fi palette (it should still read as nSpire's).

```
uv run pytest -q    -> 319 passed, 2 deselected
```

**Checked in a browser (Dec 2):** at 1440 x 860, served locally. The map, the selected-node panel and the score bars rendered; no console errors.

**Not checked:** phone width; stepping through every node; the page after publishing.

**One-line explanation:** the same facts as the progress update, laid out as a map you can click through while you talk.

## Stage 26 (Dec 2): one link for all the work

**Why:** the work was spread over separate private pages and files; GitHub shows HTML as source code, and the links in the PDF pointed at hosted pages that others can't open. Ana needs to open everything, and later share it, from one place.

**What:**
- `index.html` at the repo root: a slim bar of tabs over a full-screen view. Tabs: trial map, showcase, readiness report, position memo, progress update, and the v1 and v2 reports. Each tab has its own address (`#map`, `#showcase`, `#report`, `#memo`, `#update`, `#report-v1`, `#report-v2`), so every piece has a link of its own. Works from a clone with a double-click, and as one hosted page.
- `scripts/build_docs.py`: builds `docs/memo.html` and `docs/progress-update.html` (nSpire brand, readable on screen) and the one-page `docs/progress-update.pdf` from the Markdown, so the three never drift apart. The PDF's links open the local files.
- The trial map's links are now relative. Inside the tab page they switch tabs (the map sends the tab page a message); opened on its own they load the file.

**Left out on purpose:** the labeling sheet (a hosted page can't download files, so the labels couldn't be saved; it stays a local file) and the fake sample report (it caused the "30 or 12?" mix-up).

**Checked in a browser (Dec 2):** served locally at 1440 x 860. Opened `#map`, clicked the harness node and its showcase link: the tab page switched to `#showcase`. Opened `#memo` directly: the memo rendered. No console errors. `build_docs.py` wrote all three files; the PDF is one page and its four links point at files that exist.

**Not checked:** the hosted copy (the browser here isn't signed in to Claude); phone width.

```
uv run pytest -q    -> 319 passed, 2 deselected
```

**One-line explanation:** one page, one link, a tab for each piece of work.
