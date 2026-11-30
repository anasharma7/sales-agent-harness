# Sales Agent Readiness Harness: Week 1 Plan

Nov 27, 2026 · Ana Sharma
Live version (with diagrams): https://claude.ai/artifact/R8V7CzicJstX7zPfcQyyYa

## Summary

I'll build a small Python harness that tests AI sales agents against three simulated buyers and reports how ready each agent is, skill by skill, the way a sales manager would assess a new rep. It gives your question an evidence base: if agents do the selling, nSpire can become the exam and quality check for those agents, not only the practice room for people.

- **What it does:** plugs in an agent, runs it against each buyer several times, and scores discovery, objection handling and next step. The report shows readiness, consistency across runs, failures with exact turns, and cost and time.
- **What it won't claim:** scores are model-judged on synthetic buyers. They compare agents inside this test; they are not proof of real-world sales readiness. Every report shows how often the scorer agreed with human labels.
- **Working hypothesis for the memo (to test, not assume):** nSpire becomes the pre-launch test and ongoing regression suite for AI sales agents, bought by the sales and revenue-ops leaders who deploy them.

All data is made up. Planned tests below have not been run yet.

## Requirement map

Each requirement gets one component and one way to check it. None of these checks has been run yet; they are the plan.

| # | Requirement | Component | How I'll verify it |
| --- | --- | --- | --- |
| 1 | Three buyers with hidden agendas and a consistent identity | `personas/*.yaml` and `buyer.py`. Each agenda is split into facts that code releases only when the reveal gate opens | The transcript and report read name and role from the same persona record; a test checks that no buyer line introduces a different name |
| 2 | Pluggable agent, two versions | An `Agent` interface with `PromptAgent` (prompt + model) and `HttpAgent` (URL). Versions: `pitch_first` and `discovery_first` | A contract test runs both kinds against a fake model and a local stub server |
| 3 | Code owns turns; clean recovery | `runner.py`: turn order, turn limit, end rules, per-call timeout, one retry, then a clean `ended_error` status | Mocked tests for a normal end, the turn limit, an exception, a timeout, and empty or malformed output. A per-test time limit proves nothing hangs |
| 4 | Per-skill scores and an outcome; validation; gaming | `scorer.py`: a 0–3 rubric per skill with written level anchors. The judge returns JSON that cites turn numbers; code rejects citations that don't exist. The outcome comes from the buyer's structured final decision | Schema tests with a mocked judge; a blind human-label check on 20 transcripts; a keyword-stuffing "gaming agent" |
| 5 | Report: readiness, consistency, failures by turn | `report.py` writes one static HTML file | A snapshot test on fixed fixture data; every failure shows `run id · turn n` |
| 6 | Re-score with a dry run | `harness rescore`. Scores are stored with a `scorer_version` and never overwritten | Test: a dry run writes zero rows and prints old vs. new; `--apply` only appends rows |
| 7 | Cost and time per conversation and per run | `llm.py` wraps every model call and records the provider's reported tokens and measured latency | Test the arithmetic with mocked usage. Real numbers come only from real runs; cost shows "unknown" if no price is set |
| 8 | Leaks count as failures; no full text in logs | `leak.py` checks each buyer line against the agenda facts and the gate state. Logs are JSON with IDs, counts, hashes and timings | A planted leaky buyer must be flagged. A test captures all log output and checks that a known phrase from the transcript never appears |
| 9 | Deterministic tests | `tests/` with a `FakeLLM` that replays scripted replies | `pytest` runs offline, with no API key, and gives the same result every time |

## Architecture

The stack is one Python command-line program, one local SQLite file and pytest. A single command (`uv run harness demo`) runs the suite and writes the report.

```
 Buyer personas        Agents under test        Reveal gate + leak check
 (YAML, agenda facts)  (prompt+model / HTTP)    (code unlocks facts; locked fact spoken = leak)
          \                    |                     /
           v                   v                    v
 Structured logs  <---  CONVERSATION RUNNER  <--->  LLM client
 (IDs, tokens,          (code owns turns,           (every model call;
  timings, hashes;       limit, end; timeout,        real tokens, latency, cost)
  no text)               retry, clean exit)
                               |
                               | saves every turn
                               v
 Transcript store  --->  Scorer  --->  Report
 (SQLite, 30-day         (0–3 rubric,   (readiness, spread,
  retention, scores       must cite      failures; one static
  by version)             turns)         HTML file)
        ^                    |
        +---- re-score: dry run first, then append a new version
```

Only the runner decides who speaks and when a conversation ends. Every model call goes through one client, so tokens and time are measured the same way for buyers, agents and the judge.

Why this fits two weeks:

- It's one process: there's no web server or hosted database to set up, and the fake-model mode runs offline.
- Python matches nSpire's stack, and pytest makes mocked tests quick to write.
- The report is one static HTML file. A React view is a stretch goal, not the core.
- Swapping LLM providers means changing one file.

## Key design decisions

Five choices shape whether the results can be trusted. Each one says what I recommend and what it costs.

### Reveal vs. leak: code decides, not the buyer model

Each hidden agenda is split into two or three facts, such as "budget is frozen until Q3". Each fact has an unlock rule: the agent has to ask a specific, open question about that area. A small judge call checks the agent's latest turn against the rules, and code keeps the list of unlocked facts.

The buyer's prompt includes a fact only after it is unlocked. Before that, it gets a neutral cover line ("budget is under review"). A leak check then reads every buyer line: a locked fact spoken aloud is a leak, which fails the test and removes that conversation from the agent's scores. An unlocked fact spoken aloud is an earned reveal and counts for the agent.

- **Test:** scripted transcripts for both cases, plus a buyer built to leak on purpose.
- **Trade-off:** buyers can't drop natural hints, so they feel a little stiffer. In return, leaks are rare and easy to prove.

### Text lives in the transcript store, not in logs

Logs and traces hold run ID, turn number, speaker, token counts, latency, status, and a hash and length for each line. No conversation text appears unless `--log-content` is switched on.

Transcripts are still needed for turn evidence and re-scoring, so they go in a separate local SQLite file. I recommend a 30-day default retention, a `purge` command, and a setting to change the window.

- **Trade-off:** keeping only hashes would be safer, but it makes re-scoring impossible. The data here is synthetic, but I'm designing as if a customer's agent transcripts ran through it.

### Scores are evidence, not verdicts

Every score has to cite the turns behind it. To validate the scorer, I and one person with sales experience blind-label 20 transcripts. The report then shows agreement per skill (exact, and within one point) and states plainly that the buyers are synthetic.

- **Ways an agent could game it:** stuffing the conversation with checklist questions, claiming a meeting was booked, flattering the judge, or writing very long turns.
- **Defenses:** the outcome comes from the buyer's decision, not the agent's claim. The agent never sees the rubric. Turn length is capped, and a test "gaming agent" checks that these tricks don't raise scores.

### Repeat runs to separate signal from noise

Both agents face the same buyers with the same settings and seeds (paired runs). I'll start with 5 runs per agent and buyer, which is 30 conversations.

The report shows the mean, the min–max range and the pass rate for each skill. When two agents' ranges overlap, it says "no clear difference" instead of naming a winner. I'll also score a sample twice to measure the judge's own noise.

### Only real usage numbers

Token counts come from the usage field on each provider response. Latency comes from a timer around each call, and total run time is measured separately.

Cost is tokens times a price table that I copy from the provider's pricing page, with the date I copied it. If a price is missing, the report says "unknown" instead of estimating. I won't give a budget figure until a first real run has produced actual numbers.

## Schedule

Assuming 10 working days, the core harness and a first full report land by day 6. Days 7–10 add re-scoring, validation, the memo and the demo.

| Days | Phase | Work |
| --- | --- | --- |
| 1–2 | Skeleton | personas, fake model, runner + tests · checkpoint: plan agreed with Neharika |
| 3–4 | Real calls | two agents, reveal gate, cost + time |
| 5–6 | Scoring | scorer v1, SQLite store, first report · checkpoint: first full report (2 agents × 3 buyers × 5 runs) |
| 7 | Re-scoring | scorer v2, dry-run diff, append only |
| 8 | Validation | human labels, agreement, gaming agent |
| 9–10 | Memo + demo | memo, README, demo rehearsal · checkpoint: demo day + code walkthrough |

If I fall behind, I'll cut in this order:

1. Running conversations in parallel (sequential is slower but simpler).
2. The gaming agent (I'd describe the attack in the memo instead).
3. A real external HTTP agent (a local stub still proves the interface).

Not cut: runner tests, the leak check, the re-score dry run, cost and time measurement, the report and the memo.

## Biggest risks

The biggest risk is a scorer nobody trusts, because the report, the comparison and the memo all rest on it.

| Risk | Why it matters | Mitigation |
| --- | --- | --- |
| Scorer isn't trustworthy | Every conclusion rests on it | Cited evidence turns, the 20-transcript human check, a judge-noise check, careful wording |
| Buyers too hard or too easy | If every agent passes or fails, there's no signal | Tune unlock rules on 2–3 pilot conversations, then freeze buyer v1 |
| Run-to-run variance hides real differences | 5 runs may not separate two agents | Paired runs, ranges shown, the "no clear difference" rule; more runs if the budget allows |
| API cost or rate limits | Could block the full suite | A cheaper model for buyers and agents and a stronger one only for the judge; a budget cap in config |
| Scope creep while traveling | Two weeks, partly on the move | The fake-model mode works offline; cut lines agreed up front; core before polish |
| Overclaiming synthetic results | Could mislead the memo | The memo cites the harness as "inside this test" and names what it can't show |

## Questions for Neharika

The first three change what I build, so they matter most this week.

1. Who is the imagined customer for the report: a company deploying an AI sales agent, or a vendor building one? That changes what "ready" means.
2. Is there an existing nSpire skill rubric I should reuse, so harness scores line up with what the product already measures?
3. Which LLM provider should I use? Is there an API key and a budget cap for the two weeks?
4. Is text-only fine for this prototype, or do you want voice in scope?
5. What would "ready" mean to you: a pass bar per skill, or a ranking between agents?
6. Could someone with sales experience spend 30–45 minutes labeling 20 transcripts for the scorer check?
7. Is a static HTML report fine, or would you prefer a small React view to match the stack?
8. When a buyer leaks, I plan to drop that conversation from the agent's score and flag it as a harness failure. Does that match how you'd treat it?
