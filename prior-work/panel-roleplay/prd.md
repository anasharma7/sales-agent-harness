# PRD: Panel Roleplay (nSpire AI)

Nov 23, 2026

## TL;DR

Panel Roleplay lets an employee rehearse a high-stakes room before it happens: a board meeting, an exec review, a tough customer. They describe the meeting in one sentence. nSpire AI builds a room of 2–4 voiced people, each with a different hidden agenda. The employee presents, takes pushback from everyone, and gets a decision (Approved / Approved with conditions / Not approved) with the exact moments to redo.

**The ask:** approve a 6-week build to take the working prototype to a beta with 3 enterprise L&D customers.

**Why it's different:**

- Practice against a *room*, not one bot. Each person owns different skills, so the learner has to adapt to the CFO and the skeptic in the same session.
- Personality meters (Warmth, Skepticism, Push depth) that change how each person actually behaves.
- Feedback shaped like a real decision, with each person's stance and what they needed to hear.
- Retry the exact 30 seconds that went wrong, not the whole session.

**Prototype:** [Panel Roleplay prototype](https://claude.ai/artifact/RtYhF4WxYb7EcHFUgTniCj). It's fully working, runs on a scripted engine with no AI dependency, and is styled in the existing app shell.

## Problem and opportunity

The meetings that change careers and budgets have more than one person in them, yet almost all practice is one-on-one. A board meeting tests skills a single AI buyer or coach can't:

- giving one crisp ask that satisfies a chair, a CFO and a skeptic at once
- surviving a follow-up from the person who was quiet until now
- owning bad news in front of people with different stakes
- staying brief while the CFO wants depth and the chair wants the headline

Today, people rehearse these with a colleague, or not at all. Coaching is scarce, and no coach can stand in for a whole room. That's the gap nspire.ai already sells against ("coaching is scarce"), and multi-party rooms are the hardest version of it.

**Where competitors are (as of Nov 2026):**

| Product | Multi-party | Focus | Gap we exploit |
| --- | --- | --- | --- |
| Hyperbound | Up to 4 AI buyers | Sales calls | Sales only; no board or exec rooms; no per-person decision |
| Second Nature | Single avatar | Sales, service | One persona at a time |
| Yoodli | Single roleplay partner | Communication, enablement | No room dynamics |
| Mindtickle | Single persona | Sales readiness | Built on top of an LMS; one persona |

No one offers **leadership and exec-communication rooms** with per-person agendas and a decision outcome. That's an L&D buyer's problem (manager and leadership development), not just a sales one, which fits nSpire AI's existing L&D customers.

## Goals, non-goals and users

**Goals**

1. An employee goes from "I have a board meeting Thursday" to a live room in under 60 seconds.
2. Each person in the room behaves differently and evaluates differently, so adapting to the room is the skill being trained.
3. Feedback tells the learner the decision, who blocked it, and the exact moment to redo.
4. L&D leads can see readiness by skill across a cohort (production).

**Non-goals for v1**

- Lip-synced video avatars (expensive, and they don't change what's being tested)
- Crosstalk and interruptions (round-robin keeps it learnable)
- Grading slide decks (we grade what's said, not the slides)
- Webcam presence scoring (needs its own consent flow)

**Users**

| User | Who | Job to be done |
| --- | --- | --- |
| Presenter (primary) | Manager, director or IC facing a board, exec review or key customer | "Let me feel the real room before Thursday, and show me exactly what to fix." |
| L&D / enablement lead | Runs leadership and manager programs | "Give my cohort realistic exec-room reps without booking executives' time." |
| People manager | Coaches a direct report before a big meeting | "Let my report rehearse, then send me the feedback so we can talk." |

## User flow

One page in, one decision out. The flow mirrors the existing Mock Interview layout, so it feels native to the app.

```
1. Describe          2. Meet the room        3. Live roleplay          4. Feedback
one sentence,   -->  2-4 people, agendas -->  headline, questions, -->  decision, stances,
or a trending        tune each meter          one push, last word       key moments
scenario                                            ^                       |
                                                    |                       |
                                                    +---- retry one moment -+
```

In the live room, the chair asks for the headline first. Each person then asks one question, and pushes once if the answer is thin and their Skepticism is high enough. The learner gets the last word. From feedback, "Retry this moment" drops them back in with only that person active, asking the same question.

## Requirements

P0 ships in the beta, P1 before GA, P2 after GA. Everything marked ✓ already works in the prototype.

| # | Requirement | Priority | In prototype |
| --- | --- | --- | --- |
| 1 | Describe a meeting in free text, or pick a trending scenario | P0 | ✓ |
| 2 | Detect the room type (board, exec, customer) and seat 2–4 people with distinct roles | P0 | ✓ |
| 3 | Pull 4–5 skills from the description, show the source phrase, and split them across people | P0 | ✓ |
| 4 | Each person gets a hidden agenda, an intro, an opening question and a voice | P0 | ✓ |
| 5 | Personality meters per person (Warmth, Skepticism, Push depth) plus Difficulty presets | P0 | ✓ |
| 6 | Live room: video grid, speaking highlight, captions, transcript, push-to-talk or typing | P0 | ✓ |
| 7 | Round-robin flow: headline, one question per person, max one push each, last word | P0 | ✓ |
| 8 | Coach mode (private tip after each answer) and Assessment mode (no hints) | P0 | ✓ |
| 9 | Decision, each person's stance and skill scores, agendas revealed | P0 | ✓ |
| 10 | Key moments with "say this instead" and Retry this moment with before/after | P0 | ✓ |
| 11 | LLM-generated personas and follow-ups grounded in the learner's own words | P0 | Scripted for now |
| 12 | Upload the actual deck or memo so questions reference it | P1 | |
| 13 | Save sessions; share feedback with a manager | P1 | |
| 14 | L&D admin: assign scenarios to a cohort, see readiness by skill | P1 | |
| 15 | Custom personas ("our actual CFO is like this") saved as templates | P2 | |
| 16 | Delivery signals: pace, filler words, talk time per answer | P2 | |

## Personality meters and scoring

Each meter changes a specific behavior, so a "Tough skeptic" CFO plays differently from a "Warm ally" chair. The card shows a live persona label as the learner drags.

| Meter (1–5) | What it changes in the room | Example at the extremes |
| --- | --- | --- |
| Warmth | Tone of acknowledgements and hand-offs | 5: "That's really helpful, thank you." 1: "Noted." |
| Skepticism | How good an answer must be before they let it go; slightly harsher final vote at 5 | 5: pushes on a 4/5 answer. 1–2: only pushes on a 2/5 |
| Push depth | Whether the follow-up is a generic nudge or a pointed, skill-specific probe | 5: "What's the payback period, in months?" Low: "Can you say more?" |

**Difficulty presets** (Supportive / Standard / Tough) move every person's meters at once from their role's baseline. For example, a CFO starts at warmth 2, skepticism 4, depth 5.

**How an answer is scored (1–5)**

- **Substance:** enough words to make a point, without rambling
- **A specific number:** cost, payback, a percentage, a date
- **A clear ask or takeaway:** what you want decided
- **Your own recommendation:** "I recommend", "that's on me"
- **Relevance to the asker:** whether it touches the skills that person owns

**How the room decides:** each person's stance comes from their average score: Strong support, Support, Has concerns or Opposed. Any "Opposed" means **Not approved**. Any "Has concerns" means **Approved with conditions**. Otherwise the outcome is **Approved**. Customer rooms use On track / At risk / Escalating instead. The headline names the person and the skill that decided it, for example "Priya wants more on strategic rationale before signing off."

## Scenario library

Three room types cover the meetings L&D buyers ask about most. The room type is detected from the learner's description, and the skills tested shift with it.

| Room | Who's at the table | Skills it leans on | Decision labels | Sample scenario |
| --- | --- | --- | --- | --- |
| Board meeting | Chair, CFO, Independent Director, CEO | Clear ask, financial rigor, risk, strategic rationale, brevity | Approved / with conditions / Not approved | Q3 results plus a $2.4M ask to expand into EMEA |
| Exec team pitch | CEO, CFO, CRO, COO | Clear ask, strategic rationale, execution plan, financial rigor | Greenlit / with conditions / Not yet | A new AI support tool that needs 3 engineers and $400K |
| Customer meeting | VP Operations, Director of IT, Procurement, CS lead | Owning bad news, customer value, recovery plan, handling pushback | On track / At risk / Escalating | QBR after two missed uptime SLAs, renewal at risk |

The chair or lead always opens by asking for the headline ("You have the floor. Give us the headline in sixty seconds"), because how someone opens is the most-coached and least-practiced moment in exec communication.

## Prototype vs production

The prototype proves the experience end to end with no AI dependency. Production swaps the scripted engine for LLM calls behind the same interfaces, so the UI doesn't change.

| Layer | Prototype (today) | Production |
| --- | --- | --- |
| Room builder | Keyword skill library, room-type rules, hand-written sample rooms | LLM builds personas, agendas and questions from the description and an optional uploaded deck |
| Turn engine | Rubric scoring (number, ask, ownership, relevance, length) and meter-driven follow-ups | Same rubric as guardrails; LLM writes follow-ups that quote the learner's own words |
| Feedback | Rubric-based votes, decision and fill-in-the-blank rewrites | LLM rewrites built from the learner's real example, calibrated against the rubric |
| Voice out | Browser speech synthesis, a distinct voice per seat | Existing LiveKit voice stack (the Theo migration), streamed, with interruptions in v2 |
| Voice in | Push-to-talk dictation, or typing | LiveKit voice-activity detection plus real-time transcription |
| Faces | Three headshots used as video tiles | Same tiles; optional video avatars later |
| Data | In the browser session only | Scenarios, sessions and cohort roll-ups; Mixpanel events under the existing "L&D Practice" prefix |

**Why keep the rubric in production:** it makes scores explainable and consistent across sessions, so an L&D lead can trust a cohort's readiness numbers. The LLM adds realism. The rubric keeps the scoring honest.

## Success metrics

The north star is **retried moments that improved, per learner per week**. It only moves when people both practice and get better. Targets are starting guesses for the beta, to revisit after the first cohort.

| Metric | Definition | Beta target |
| --- | --- | --- |
| Time to room | Description submitted → room ready | Under 60 s |
| Session completion | Started sessions that reach feedback | Over 80% |
| Retry rate | Completed sessions with at least one retried moment | Over 50% |
| Retry lift | Average score change on retried moments | +1 point (out of 5) |
| Repeat practice | Learners with 2+ sessions before the real meeting | Over 40% |
| Meter use | Sessions where any meter was changed | Tracked, no target |
| L&D adoption | Beta customers assigning a scenario to a cohort | 3 of 3 |

Proposed events: `L&D Practice Room Built`, `L&D Practice Meter Changed`, `L&D Practice Room Session Completed`, `L&D Practice Moment Retried`.

## Rollout, risks and open questions

**6-week path to beta**

1. **Weeks 1–2:** swap the scripted builder and turn engine for LLM calls behind the same interfaces, keeping the rubric as guardrails. Wire up the LiveKit voice stack.
2. **Weeks 3–4:** save sessions, share feedback with a manager, and add Mixpanel events.
3. **Week 5:** internal dogfood. Every nSpire AI team member rehearses one real meeting, and we calibrate scores against how the real meeting went.
4. **Week 6:** beta with 3 L&D customers, one leadership cohort each.

**Risks**

| Risk | Mitigation |
| --- | --- |
| Personas feel generic, so the room feels fake | Ground every question in the learner's description; let them upload the deck (P1) |
| Scores feel arbitrary | Rubric guardrails, scores shown per skill, agendas revealed after the session |
| Latency between turns breaks immersion | One call per turn; "taking notes" state; streaming in production |
| A tough room discourages new managers | Supportive preset by default for new users; Coach mode on by default |

**Open questions**

- [ ] Is Panel Roleplay its own module, or a mode inside existing roleplays?
- [ ] Does a multi-person session count as one practice session against plan limits?
- [ ] Should managers see Assessment-mode results by default, or only when the learner shares?
- [ ] Which beta customers: leadership programs, sales leadership, or customer success?
