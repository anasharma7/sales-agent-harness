"""A suite: every agent against every buyer, several times, one run after another.

Paired design: each agent meets the same buyers under the same settings, so a
difference in scores comes from the agent. Runs that errored or leaked are
saved (they're evidence) but don't count; the suite runs a replacement, up to
a limit.

A suite can be stopped and continued: it counts the valid runs already saved
under its id and only runs what's missing. That matters on a free tier with a
daily quota. When the quota runs out the suite stops cleanly and says so.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from harness.models import Transcript
from harness.personas import Persona
from harness.runner import CallFailed, call_with_retry
from harness.scorer import Scorer, SkillScore, is_scorable
from harness.store import ScoreCall, ScoreRow, Store, StoreError

QUOTA_MARK = "daily free-tier limit"   # set by llm.QuotaExhaustedError
EXTRA_ATTEMPTS = 2                     # replacement runs allowed per agent-buyer pair


def say(line: str) -> None:
    """Print now, not when the buffer fills, so a long suite shows progress when piped."""
    print(line, flush=True)


@dataclass
class SuiteResult:
    suite_id: str
    valid: int = 0            # conversations that count
    excluded: int = 0         # errored or leaked: saved, not counted
    skipped: int = 0          # already saved by an earlier, interrupted run of this suite
    short: list[str] = field(default_factory=list)   # pairs that ended with too few valid runs
    stopped_by_quota: bool = False


def run_suite(store: Store, *, suite_id: str, personas: Sequence[Persona],
              agent_kinds: Sequence[str], runs: int,
              run_one: Callable[[Persona, str], Transcript],
              log: Callable[[str], None] = say) -> SuiteResult:
    """Run (or continue) a suite. `run_one(persona, agent_kind)` runs one conversation."""
    result = SuiteResult(suite_id)
    for persona in personas:
        for kind in agent_kinds:
            saved = store.list_runs(suite_id=suite_id, agent_name=kind, persona_id=persona.id)
            have = sum(is_scorable(r.transcript) for r in saved)
            result.skipped += have
            # Fixed before the loop. Recomputing it from `have` inside the loop shrank the
            # limit with every success and stopped a 5-run pair at 4 (seen Dec 1).
            attempts, limit = 0, (runs - have) + EXTRA_ATTEMPTS
            while have < runs and attempts < limit:
                attempts += 1
                t = run_one(persona, kind)
                store.save_transcript(t, suite_id=suite_id)
                if is_scorable(t):
                    have += 1
                    result.valid += 1
                    log(f"  {kind} x {persona.name}: run {have}/{runs} {t.run_id} "
                        f"-> {t.outcome}, {len(t.turns)} turns, {t.elapsed_s:.0f}s")
                else:
                    result.excluded += 1
                    log(f"  {kind} x {persona.name}: {t.run_id} EXCLUDED "
                        f"({t.status}, turn {t.error_turn or (t.leak.turn if t.leak else '?')})")
                    if QUOTA_MARK in (t.error_detail or ""):
                        result.stopped_by_quota = True
                        return result
            if have < runs:
                result.short.append(f"{kind} x {persona.name}: {have}/{runs}")
    return result


@dataclass
class ScoringResult:
    scored: int = 0
    already: int = 0          # had scores for this version before we started
    failed: list[str] = field(default_factory=list)    # run ids the judge couldn't score
    stopped_by_quota: bool = False
    # Filled for a dry run: (run_id, old scores or None, new scores)
    preview: list[tuple[str, list[ScoreRow], list[SkillScore]]] = field(default_factory=list)


def score_suite(store: Store, scorer: Scorer, personas: dict[str, Persona], *, suite_id: str,
                timeout_s: float, retries: int = 1, dry_run: bool = False,
                compare_to: str | None = None,
                log: Callable[[str], None] = say) -> ScoringResult:
    """Score every valid run of a suite that this scorer version hasn't scored yet.

    dry_run: score and return a preview next to the `compare_to` version's
    scores, and write nothing. That is the re-score check: look at old vs. new
    before anything is saved.
    """
    result = ScoringResult()
    for saved in store.list_runs(suite_id=suite_id):
        t = saved.transcript
        if not is_scorable(t):
            continue
        if store.scores_for(t.run_id, scorer.version):
            result.already += 1
            continue
        persona = personas[t.persona_id]
        try:
            (scores, response), _ = call_with_retry(
                lambda: scorer.score(t, persona), timeout_s=timeout_s, retries=retries)
        except CallFailed as f:
            result.failed.append(t.run_id)
            log(f"  {t.run_id}: NOT SCORED ({f.kind}: {f.detail[:120]})")
            if QUOTA_MARK in f.detail:
                result.stopped_by_quota = True
                return result
            continue

        if dry_run:
            old = store.scores_for(t.run_id, compare_to) if compare_to else []
            result.preview.append((t.run_id, old, scores))
            result.scored += 1
            continue
        rows = [ScoreRow(t.run_id, scorer.version, s.skill, s.score, s.evidence_turns,
                         s.rationale, scorer.judge_model) for s in scores]
        call = ScoreCall(t.run_id, scorer.version, scorer.judge_model, response.input_tokens,
                         response.output_tokens, response.thought_tokens,
                         response.latency_s, response.wait_s)
        try:
            store.add_scoring(rows, call)
        except StoreError as e:
            result.failed.append(t.run_id)
            log(f"  {t.run_id}: scores refused by the store ({e})")
            continue
        result.scored += 1
        log(f"  {t.run_id}: " + ", ".join(f"{s.skill} {s.score}" for s in scores)
            + f"  ({response.latency_s:.0f}s)")
    return result


def format_preview(result: ScoringResult, new_version: str, old_version: str | None) -> str:
    """The dry-run table: old score -> new score per run and skill."""
    lines, changed, total = [], 0, 0
    for run_id, old_rows, new_scores in result.preview:
        old = {r.skill: r.score for r in old_rows}
        parts = []
        for s in new_scores:
            total += 1
            before = old.get(s.skill)
            if before is None:
                parts.append(f"{s.skill} - -> {s.score}")
            else:
                changed += before != s.score
                mark = "" if before == s.score else " *"
                parts.append(f"{s.skill} {before} -> {s.score}{mark}")
        lines.append(f"  {run_id}: " + ", ".join(parts))
    head = (f"DRY RUN: scorer {new_version}"
            + (f" vs. {old_version}" if old_version else "") + ". Nothing was saved.")
    tail = f"{changed} of {total} scores would change (* = changed)." if old_version else ""
    return "\n".join([head, *lines, tail]).rstrip()

