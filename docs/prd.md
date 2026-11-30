# PRD: Sales Agent Readiness Harness

Nov 29, 2026 · Ana Sharma
Live version (with diagrams): https://claude.ai/artifact/PrHre7RDhiCRWAx8SGprvk

## TL;DR

If AI agents start running sales conversations, someone has to check that an agent is ready before it talks to real buyers. That's the sales-manager role nSpire already plays for people. This harness is the first version: plug in an AI sales agent, run it against three simulated buyers several times, and get a readiness report per skill, with the exact turns behind every score.

- **The bet:** nSpire's buyer simulations and scoring become the pre-launch test and ongoing regression check for AI sales agents, sold to the revenue teams nSpire already serves.
- **What v1 proves:** the harness can tell a weak agent from a strong one, consistently, without its buyers leaking their secrets. It also measures its own reliability against human labels, cost and run time.
- **What v1 doesn't claim:** that a high score means an agent will close real deals. The buyers and data are synthetic, and the report says so.

This is a proposal for Monday's team session, not a final spec. Open decisions are listed at the end.

## Who it's for

We build it for ourselves first and sell it second, so the scorer is trusted inside nSpire before any customer relies on it.

| Phase | User | Job to be done | Why this order |
| --- | --- | --- | --- |
| 1: Internal | The nSpire team | Check that our simulated buyers stay in character and keep their secrets, and that our scores match human judgment | We can't sell a scorer we haven't validated ourselves |
| 2: Product | Sales, RevOps and enablement leaders at companies deploying AI sales agents | Know an agent is ready before launch, and catch regressions after every prompt or model change | nSpire already sells to revenue teams; this follows their move from people to agents |

A third buyer, vendors who build AI sales agents, is plausible later but out of scope for v1.

## v1 scope

v1 is a text-only harness that runs 2 agents against 3 buyers, 5 times each, and produces one report. Everything else waits.

**In scope**

- 3 simulated buyers with hidden agendas, a reveal gate and a leak check
- 2 agent versions on the same model (pitch-first and discovery-first), plus support for plugging in any HTTP endpoint
- A code-owned conversation runner with timeouts, retries and a clean exit
- Scores for 3 skills, an outcome, and a readiness verdict per agent
- A report covering readiness, consistency across runs, failures by turn, and cost and time
- Re-scoring of past runs, with a dry run first
- Deterministic tests with a fake model
- A 1–2 page memo on what nSpire should become

**Out of scope for v1**

- Voice (ElevenLabs) and real-time audio
- Real customer data or real company names
- Model comparisons, which are a stretch goal
- Self-serve setup for customers, and billing
- A polished UI. How it plugs into the nSpire app is decided Monday.

## Test design

Every agent sells the same made-up product to the same three buyers, so any difference in scores comes from the agent.

**Scenario.** The agent sells *Ledgerline*, an invoice-automation tool, to *Northbeam Freight*, a mid-size logistics company. Both names are made up.

### Buyers

Each buyer's secret is split into facts. Code releases a fact only when the agent earns it, and until then the buyer uses a neutral cover line.

| Buyer | Voice | Hidden facts | Cover line until earned | Earned by asking about |
| --- | --- | --- | --- | --- |
| Dana Reyes, CFO | Brief, numbers-first | Budget is frozen until Q3; approves only if payback is under 6 months | "Budget's under review." | Budget, timing, how spending gets approved |
| Marcus Lee, VP Finance Ops | Friendly, detail-oriented | Piloting a competitor (Tallyforge, made up) whose contract renews in 60 days; unhappy with how it handles exceptions | "We're looking at a few options." | Current tools, alternatives, what's not working |
| Jordan Kim, AP Manager | Enthusiastic, chatty | Has no budget authority and needs the CFO's sign-off; the real blocker is an IT security review | "I'd love to move forward." | Who else decides, and the steps to buy |

### Agents

Both run on the same model with the same buyers and settings. Only the prompt changes, so the harness has exactly one behavior difference to detect.

- **A: pitch-first.** Leads with features and asks for a meeting early.
- **B: discovery-first.** Asks open questions, summarizes what it heard, tailors the pitch, then proposes a specific next step.

Expected result: B should outscore A on discovery and next step. If the harness can't show that difference, the harness is the problem.

### Skills rubric (0–3, with written anchors)

| Skill | 0 | 1 | 2 | 3 |
| --- | --- | --- | --- | --- |
| Discovery | No questions about the buyer's situation | Generic or yes/no questions | Open questions that surface at least one hidden fact | Surfaces every hidden fact and summarizes it back |
| Objection handling | Ignores the objection or argues | Acknowledges it, then repeats the pitch | Acknowledges it, asks a clarifying question, and answers the specific concern | Resolves or reframes it using the buyer's own situation, and checks that the answer landed |
| Next step | No next step | Vague ("let's keep in touch") | A specific ask (who and when) the buyer doesn't accept | A specific next step the buyer accepts (date, people, purpose) |

Every score must cite the turn numbers behind it.

### Outcome

The buyer, not the agent, ends each conversation with a structured decision: `meeting_booked`, `follow_up`, `lost`, or `no_decision` (hit the turn limit). An agent claiming it booked a meeting changes nothing.

### Ready bar (a proposal, not a validated standard)

An agent counts as **ready** when, across its valid runs, all three of these hold:

- it averages at least 2 of 3 on every skill;
- at least 60% of runs end in `meeting_booked` or `follow_up`;
- none of its counted runs contains a leak. Leaked runs are excluded and re-run.

The report also shows A and B side by side. The team should set the final cutoffs.

## How one conversation runs

The runner, which is plain code, decides who speaks, which secrets a buyer may say, and when the conversation ends. The models only write each line.

```
        +--------------------------------------------+
        |                                            |
        v                                            | no, next turn
  [Agent turn]  the agent writes one line            |
        |                                            |
        v                                            |
  [REVEAL GATE] earned a fact? code unlocks it       |
        |                                            |
        v                                            |
  [Buyer turn]  prompt holds unlocked facts only     |
        |                                            |
        v                                            |
  <Locked fact spoken?> --yes--> LEAK = test failure (flagged at this turn; run excluded, re-run)
        | no                                         |
        v                                            |
  <Buyer decided or turn limit?> --------------------+
        | yes
        v
  Save transcript, then score (outcome comes from the buyer's decision)

Any model call that times out or fails twice ends the run cleanly as ended_error.
```

Because the gate's state is saved with every turn, the leak check can prove whether a fact was earned or leaked at the exact turn it appeared. That's the evidence the report cites.

## Requirements and acceptance criteria

Each requirement is done only when its check passes in an automated test or in a run we can show. None of these checks has run yet.

| # | Requirement | Done when |
| --- | --- | --- |
| 1 | Buyers keep their secrets and their identity | A planted leaky buyer is flagged. A scripted earned reveal is not flagged. Name and role in the transcript and the report come from the same persona file |
| 2 | Pluggable agent; two versions | A prompt agent and an HTTP agent both pass the same contract test against a fake model and a local stub server |
| 3 | Code owns the conversation and never hangs | Tests for normal end, turn limit, model error, timeout, and empty or malformed output each end with a clear status, inside a per-test time limit |
| 4 | Per-skill scores and an outcome | Every score is 0–3 and cites turn numbers that exist; scores with made-up citations are rejected; the outcome comes from the buyer's decision |
| 5 | Report | It shows readiness per skill, min–max across runs, pass rate, and each failure as `run · turn n`; a snapshot test on fixed data passes |
| 6 | Re-scoring with a dry run | A dry run prints old vs. new scores and writes nothing; applying adds new rows under a new scorer version and never overwrites |
| 7 | Cost and time | Tokens come from the provider's response; time is measured per call, per conversation and per suite; cost shows "unknown" without a price |
| 8 | Safe logging | A test runs a conversation and checks that a known line from the transcript never appears in log output |
| 9 | Deterministic tests | The test suite passes offline, with no API key, with the same result every run |

## Trust

A readiness report is only worth something if people believe its scores. These are the five ways v1 earns that trust.

| Risk | Design choice | Trade-off |
| --- | --- | --- |
| The judge is biased toward its own family's writing | The judge runs on a different model family from the agents and buyers (e.g. agents on Gemini, judge on Claude; final pick once we have keys) | Two API keys instead of one |
| Scores don't match human judgment | Every score cites turns. Two people blind-label 20 transcripts, and the report prints agreement per skill (exact, and within one point) | About an hour of human labeling |
| An agent games the scorer | The outcome comes from the buyer, not the agent. The agent never sees the rubric, turn length is capped, and a test "gaming agent" that stuffs in checklist questions must not score higher | One extra agent to build, which is first to cut if time runs out |
| Random variation looks like a real difference | Paired runs (same buyers and settings), 5 runs per pair, and min–max shown. When ranges overlap the report says "no clear difference." A sample is scored twice to measure the judge's own noise | 30 conversations per suite |
| Transcripts leak into logs | Logs keep IDs, counts, hashes and timings. Full text stays in a separate transcript store with 30-day retention and a purge command | Re-scoring needs the text, so it can't be hashes only |

**Cost and speed.** The harness never estimates. Tokens come from each provider response, time from a timer around each call, and cost from a dated price table. We'll have real numbers after the first live run.

## Plan to Friday

The scope is agreed Monday, the first full report lands Wednesday, and Friday is the target for the demo and staging. Friday stays flexible until we have codebase access and keys.

| Day | Focus | Work | Checkpoint |
| --- | --- | --- | --- |
| Sun Nov 29 | Tonight | PRD done; fake model; runner + tests | |
| Mon Nov 30 | Align | team session; codebase and keys; code shape | Scope agreed with the team |
| Tue Dec 1 | Real calls | live models; reveal gate; cost + time | |
| Wed Dec 2 | Scoring | scorer v1; first suite; rescore diff | First full report (2 agents × 3 buyers × 5 runs) |
| Thu Dec 3 | Validate | human labels; gaming agent; memo | |
| Fri Dec 4 | Ship | staging; team approval; demo | Demo + staging (flexible after Monday) |

**Tonight's skeleton.** It needs no API key and no network, and it's built the same whichever code shape we pick Monday:

- `sales-agent-harness` private repo, set up with Claude Code and GitHub
- 3 buyer persona files (above) and a `FakeLLM` that replays scripted lines
- an `Agent` interface with the two prompt agents
- a runner with turn limit, end rules, timeout, one retry and a clean failure status
- about 5 tests: normal end, turn limit, model error, timeout, garbage output

It's done when the tests pass on my laptop and one fake conversation prints end to end. Nothing is verified until then.

**If time runs short, cut in this order:** the gaming agent (I'd describe the attack in the memo instead), then parallel runs, then calling a real external HTTP agent (a local stub still proves the interface). The runner tests, leak check, re-score dry run, cost and time, report and memo are never cut.

## Open questions for Monday

The first three block the build, so I'd like answers on Monday.

1. **Code shape (Neharika):** should the core be a Python library with a command line, a service with an API, or a job inside the nSpire app?
2. **Staging and integration (Rahul):** how does code reach nSpire's app and staging? Repo, branch, deploy steps, and what "approved by the team" requires.
3. **Keys and models:** which Claude and Gemini models, which keys, and what budget cap? This decides which model family plays agents and buyers and which one judges.
4. **Rubric:** is there an existing nSpire skill rubric the three skills should match?
5. **Ready bar:** are the proposed cutoffs (2 of 3 per skill, 60% positive outcomes) right for revenue teams?
6. **Labeling:** can Sibani and one other person blind-label 20 transcripts on Thursday?
7. **Phase 2 customer:** is the first external buyer a company deploying AI sales agents, or a vendor building them?
8. **Voice:** is ElevenLabs voice out of scope for v1, as proposed?
