# Sales agent harness: progress update

**From:** Ana Sharma · **To:** Sumanta Chakraborty · **Date:** Dec 2, 2026 · **Covers:** Nov 29 to Dec 2

## In one line

I built a working tool that tests an AI sales agent against practice buyers and reports whether it is ready to talk to customers, with the exact lines behind every score.

## What exists today

| | |
|---|---|
| **A working harness** | Runs with one command. Three practice buyers, each holding facts they share only when the agent asks the right question. Two agents to compare. |
| **Real results** | 30 real conversations, scored on four skills by a judge from a different model family than the agents. |
| **A readiness report** | Pass or fail per agent, per skill, with the turns that explain each score. |
| **A click-through showcase** | Meet the buyers, replay a real call, see the scores and the verdict. Made for a first-time viewer. |
| **A position memo** | What nSpire should become if AI agents run sales calls, who would buy it, and what to build first. |
| **A human check, ready to run** | Neharika and I score 20 conversations blind on Thu Dec 3, and one command compares us with the judge. |

## What the results say

- **It tells a better agent from a worse one.** The agent that asks questions first averaged 1.9 of 3 on Discovery. The one that pitches first averaged 0.2.
- **It is honest.** Neither agent passed the bar of 2 of 3 on every skill.
- **It is cheap.** The whole 30-conversation suite, scoring included, took about 17 minutes and costs $0.085 at paid prices. I spent nothing: it ran on free tiers.
- **It caught its own mistakes.** Two judges agreed on Objection handling in only 15 of 30 conversations, which exposed two gaps in my rubric. I fixed both. Re-running also caught a practice buyer giving away a secret in 6 of 7 calls.

## Proof of work

- **36 commits in four days** (9 on Nov 29, 8 on Nov 30, 15 on Dec 1, 4 on Dec 2), all on `main` in the private repo `anasharma7/sales-agent-harness`.
- **319 automated tests pass**, all offline with no model calls. About 4,000 lines of code and 3,300 lines of tests.
- **Every decision is written down** in `CHANGES.md`: what I built, why, what I rejected, and the real test output for each of 24 stages.
- **All data is made up.** No real customer or company data anywhere.

## What is not done

- The scores are **not yet checked against human judgment**. That is Thursday. Until then they are a first reading.
- An agent built to cheat on purpose, and testing a customer's agent by web address, are **not built**.
- It runs from the command line. It is **not inside nSpire's app**; I have not seen the codebase, and how it would fit is a question for Rahul.
- One buyer's Discovery scores are understated by a rule I have since corrected. The re-run is waiting on free-tier limits.

## Next

1. **Thu Dec 3:** label 20 conversations with Neharika and report how well the judge matches us.
2. **Then:** fix whatever the labels expose, finish the corrected re-run, and prepare the demo.
3. **My ask:** let me show the report to two or three revenue leaders who are deploying AI agents, and ask whether they would block a release on it.

## Where to look

- Readiness report: [reports/real-dec01b.html](../reports/real-dec01b.html)
- Click-through showcase: [showcase/index.html](../showcase/index.html)
- Trial map: [showcase/trial-map.html](../showcase/trial-map.html)
- Position memo: [docs/memo.md](memo.md)
