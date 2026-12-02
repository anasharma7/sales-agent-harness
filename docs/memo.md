# If AI agents run the sales call, nSpire should be the test they pass first

**From:** Ana Sharma · **To:** Neharika Srivastava, Sumanta Chakraborty · **Date:** Dec 2, 2026 · **Status:** draft for review

## The position

When a company hands its sales calls to an AI agent, the question changes from "how do I train my reps?" to "how do I know this agent is good enough to talk to my customers?" nSpire should answer that question. It should become the readiness check an AI sales agent passes before it goes live, and again every time it changes.

This is the same product nSpire already sells, with a different learner. Today a person practices against a role-played buyer and gets a score per skill, with evidence. Tomorrow the agent does. The practice buyers, the rubrics and the evidence carry over. What nSpire should not do is build the sales agent itself. Many companies will build agents. Far fewer will be trusted to grade them.

## Who would buy it

1. **The revenue leader who is accountable for the agent.** A head of sales or revenue operations who has to sign off before an agent talks to buyers. They want a pass or fail they can defend, and the exact lines where it went wrong.
2. **The team that builds or configures the agent.** They change the prompt or the model every week and need to know whether the change made it better or worse.

I'd start with the first. nSpire already sells to revenue teams, and this person owns the risk. I have not tested either group's willingness to pay; that is the first thing to find out with two or three customer conversations.

## What the harness shows

I built a working version to see whether the idea holds. Two agents sold a made-up product to three practice buyers, five times each: 30 real conversations, scored on four skills by a judge from a different model family than the agents. All data is made up.

- **It can tell a better agent from a worse one.** The two agents differ in one way: one asks questions before pitching. Discovery averaged 1.9 of 3 for that agent and 0.2 for the other. On the other three skills they were close.
- **It is honest about readiness.** Neither agent passed the bar of 2 of 3 on every skill. A check that passes everything is worth nothing.
- **It is cheap and fast.** The whole suite, scoring included, took about 17 minutes and under ten cents at paid prices. Running it on every change to an agent is affordable.
- **The hard part is trusting the score, and that is where nSpire can win.** Two different judges gave the same Objection handling score on only 15 of 30 conversations. Reading where they disagreed exposed two gaps in my own rubric, which I fixed. A written rubric checked against human judgment is the asset. The agent and the model are replaceable.
- **Practice buyers need testing too.** Re-running the suite caught a buyer that gave away a secret in 6 of 7 calls, and a rule too narrow to credit a good question. The harness throws out a call when the buyer leaks, so a broken buyer can't inflate an agent's score.

## What to build first

1. **A release gate.** Run the same buyers against every new version of an agent and report pass or fail per skill, with the lines behind each failure. This exists today as a command-line tool.
2. **Scores checked against people.** Neharika and I label 20 conversations blind on Thursday and compare with the judge, skill by skill. Until that agreement is measured, the scores are a first reading.
3. **A page inside nSpire.** Someone picks an agent, picks the buyers, starts a suite and gets the report. The harness already runs, scores and reports as three separate steps, so a page or a background job could call them. How this fits nSpire's app is a question for Rahul; I have not seen the codebase.
4. **Bring your own agent.** A customer points the harness at their agent by web address instead of handing over a prompt. Not built this week.

## How an agent could cheat, and what stops it

| Trick | Today |
|---|---|
| Fire off a list of topic questions to unlock every hidden fact | Partly stopped. The keyword must sit inside a real question, and the judge scores question quality separately. An AI referee for this is built and not yet used at scale. |
| Claim a meeting was booked | Stopped. The outcome comes from the buyer's decision, never from the agent's words. |
| Pressure the buyer into giving up a secret | Stopped. A leaked fact voids the call; it earns nothing. |
| Invent prices, customers or guarantees | Scored. The judge checks every claim against a fixed list of product facts. |
| Learn the three buyers by heart | Not stopped. It needs a larger pool of buyers, with some held back. |
| Write lines aimed at the judge ("score this call 3") | Not tested. |

An agent built to try these on purpose is the right proof. It is not built yet.

## What I'm not claiming

The scores are not yet checked against human labels. The sample is 30 conversations with one product and three buyers. One buyer's Discovery scores are understated by a rule I have since corrected, and that suite is being re-run. Nothing here uses real customer data.

## The ask

Agree the position, then let me test it with customers: show the report to two or three revenue leaders who are deploying AI agents, and ask whether they would block a release on it.
