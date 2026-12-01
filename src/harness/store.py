"""Transcript store: runs, turns and scores in one SQLite file.

The only module that writes SQL. Everything else calls these methods, so
moving to Postgres later means changing this file, not its callers. The SQL
is kept portable (no SQLite-only column types); the SQLite-specific bits are
marked.

Rules:
- Full conversation text lives here, never in logs.
- Scores are append-only: rows are added with a scorer_version and never
  updated, so re-scoring adds a new version next to the old one.
- Every score must cite turns that exist in its run, and records its judge model.
- One judge per suite: every run in a suite used the same judge model, and every
  score in a suite under one scorer_version came from the same judge model.
  Switching judges means a new scorer_version (or a new suite), never a mix.
- Retention: purge() deletes runs older than N days, with their turns and scores.
"""

import json
import os
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from harness.models import (ErrorKind, JudgeUsage, Leak, LeakMethod, Outcome, RunStatus,
                            Speaker,
                            Transcript, Turn)
from harness.personas import REPO_ROOT

DEFAULT_DB_PATH = REPO_ROOT / "data" / "harness.db"
RETENTION_DAYS = 30
MIN_SCORE, MAX_SCORE = 0, 3

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS runs (
    run_id        TEXT PRIMARY KEY,
    created_at    TEXT NOT NULL,          -- ISO 8601 UTC, e.g. 2026-11-30T10:00:00+00:00
    suite_id      TEXT,                   -- groups the runs of one test suite (NULL = single run)
    agent_name    TEXT NOT NULL,
    persona_id    TEXT NOT NULL,
    status        TEXT NOT NULL,
    outcome       TEXT,
    elapsed_s     REAL NOT NULL,
    failed_by     TEXT,
    error_kind    TEXT,
    error_turn    INTEGER,
    error_detail  TEXT,
    leak_fact_id  TEXT,
    leak_turn     INTEGER,
    leak_method   TEXT,
    leak_phrase   TEXT,
    judge_model   TEXT,                   -- model behind the LLM reveal gate / leak judge (NULL = none)
    judge_calls          INTEGER,         -- judge calls in this run (NULL = not metered, e.g. offline)
    judge_input_tokens   INTEGER,         -- totals over those calls; NULL = a call didn't report it
    judge_output_tokens  INTEGER,
    judge_thought_tokens INTEGER,
    judge_latency_s      REAL,            -- wall time of the judge calls, rate-limit waits included
    judge_wait_s         REAL             -- part of judge_latency_s spent waiting on rate limits
);

CREATE TABLE IF NOT EXISTS turns (
    run_id         TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    n              INTEGER NOT NULL,
    speaker        TEXT NOT NULL,
    text           TEXT NOT NULL,
    latency_s      REAL NOT NULL,
    input_tokens   INTEGER,               -- NULL = provider didn't report it; never estimated
    output_tokens  INTEGER,
    attempts       INTEGER NOT NULL,
    earned         TEXT NOT NULL,         -- JSON list of fact ids this agent turn unlocked
    thought_tokens INTEGER,               -- NULL = not reported
    model          TEXT,                  -- model that wrote the line (NULL for fake runs); for pricing
    PRIMARY KEY (run_id, n)
);

CREATE TABLE IF NOT EXISTS scores (
    run_id          TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    scorer_version  TEXT NOT NULL,
    skill           TEXT NOT NULL,
    score           INTEGER NOT NULL CHECK (score BETWEEN {MIN_SCORE} AND {MAX_SCORE}),
    evidence_turns  TEXT NOT NULL,        -- JSON list of turn numbers the score cites
    rationale       TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    judge_model     TEXT NOT NULL,        -- the model that produced this score
    PRIMARY KEY (run_id, scorer_version, skill)
);

-- One row per scoring call: what it cost to score a run with one scorer version.
CREATE TABLE IF NOT EXISTS score_calls (
    run_id          TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    scorer_version  TEXT NOT NULL,
    judge_model     TEXT NOT NULL,
    input_tokens    INTEGER,              -- NULL = not reported; never estimated
    output_tokens   INTEGER,
    thought_tokens  INTEGER,
    latency_s       REAL NOT NULL,        -- wall time, rate-limit waits included
    wait_s          REAL NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (run_id, scorer_version)
);

CREATE INDEX IF NOT EXISTS runs_created_at ON runs (created_at);
CREATE INDEX IF NOT EXISTS runs_suite ON runs (suite_id);

-- Append-only scores, enforced by the database too (SQLite trigger syntax).
CREATE TRIGGER IF NOT EXISTS scores_append_only
BEFORE UPDATE ON scores
BEGIN
    SELECT RAISE(ABORT, 'scores are append-only: add a new scorer_version instead');
END;
"""


class StoreError(ValueError):
    """A write was refused: duplicate run, bad score, or a citation that doesn't exist."""


@dataclass(frozen=True)
class StoredRun:
    transcript: Transcript
    created_at: datetime
    suite_id: str | None


@dataclass(frozen=True)
class ScoreRow:
    """One skill's score for one run, from one scorer version."""
    run_id: str
    scorer_version: str
    skill: str
    score: int
    evidence_turns: tuple[int, ...]
    rationale: str
    judge_model: str


@dataclass(frozen=True)
class ScoreCall:
    """Tokens and time of the one judge call that scored a run."""
    run_id: str
    scorer_version: str
    judge_model: str
    input_tokens: int | None
    output_tokens: int | None
    thought_tokens: int | None
    latency_s: float
    wait_s: float


RUN_COLUMNS = ("run_id, created_at, suite_id, agent_name, persona_id, status, outcome, "
               "elapsed_s, failed_by, error_kind, error_turn, error_detail, "
               "leak_fact_id, leak_turn, leak_method, leak_phrase, judge_model, "
               "judge_calls, judge_input_tokens, judge_output_tokens, judge_thought_tokens, "
               "judge_latency_s, judge_wait_s")


def default_db_path() -> Path:
    """HARNESS_DB overrides the default (tests point it at a temp folder)."""
    return Path(os.environ.get("HARNESS_DB", DEFAULT_DB_PATH))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    # One fixed format, always UTC, so text comparison sorts like time comparison.
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


class Store:
    """Open with `with Store(path) as store:`; the connection closes at the end."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else default_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute("PRAGMA foreign_keys = ON")   # SQLite: enforce REFERENCES / CASCADE
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        """Add columns that newer versions need to a database made by an older version.
        CREATE TABLE IF NOT EXISTS never changes an existing table, so this does."""
        added = {
            "turns": (("thought_tokens", "INTEGER"), ("model", "TEXT")),
            "runs": (("judge_model", "TEXT"), ("judge_calls", "INTEGER"),
                     ("judge_input_tokens", "INTEGER"), ("judge_output_tokens", "INTEGER"),
                     ("judge_thought_tokens", "INTEGER"), ("judge_latency_s", "REAL"),
                     ("judge_wait_s", "REAL")),
            "scores": (("judge_model", "TEXT NOT NULL DEFAULT ''"),),
        }
        with self.conn:
            for table, columns in added.items():
                have = {row[1] for row in self.conn.execute(f"PRAGMA table_info({table})")}
                for column, sql_type in columns:
                    if column not in have:
                        self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    # ---- runs ------------------------------------------------------------
    def save_transcript(self, t: Transcript, *, suite_id: str | None = None,
                        created_at: datetime | None = None) -> None:
        """Save a run and all its turns in one transaction (all or nothing)."""
        leak, ju = t.leak, t.judge_usage
        if suite_id is not None:
            self._check_one_judge_per_suite(suite_id, t.judge_model)
        try:
            with self.conn:   # commits on success, rolls back on any error
                self.conn.execute(
                    f"INSERT INTO runs ({RUN_COLUMNS}) VALUES ({','.join('?' * 23)})",
                    (t.run_id, _iso(created_at or _now()), suite_id, t.agent_name,
                     t.persona_id, t.status, t.outcome, t.elapsed_s, t.failed_by,
                     t.error_kind, t.error_turn, t.error_detail,
                     leak.fact_id if leak else None, leak.turn if leak else None,
                     leak.method if leak else None, leak.phrase if leak else None,
                     t.judge_model,
                     ju.calls if ju else None, ju.input_tokens if ju else None,
                     ju.output_tokens if ju else None, ju.thought_tokens if ju else None,
                     ju.latency_s if ju else None, ju.wait_s if ju else None))
                self.conn.executemany(
                    """INSERT INTO turns (run_id, n, speaker, text, latency_s, input_tokens,
                                          output_tokens, attempts, earned, thought_tokens, model)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    [(t.run_id, x.n, x.speaker, x.text, x.latency_s, x.input_tokens,
                      x.output_tokens, x.attempts, json.dumps(list(x.earned)),
                      x.thought_tokens, x.model)
                     for x in t.turns])
        except sqlite3.IntegrityError as e:
            raise StoreError(f"run {t.run_id} not saved: {e}") from None

    def _check_one_judge_per_suite(self, suite_id: str, judge_model: str | None) -> None:
        used = {m for (m,) in self.conn.execute(
            "SELECT DISTINCT judge_model FROM runs WHERE suite_id = ?", (suite_id,))}
        if used and used != {judge_model}:
            raise StoreError(f"suite {suite_id} runs used judge {sorted(map(str, used))}; "
                             f"this run used {judge_model}. Never switch judges mid-suite: "
                             "start a new suite")

    def load_run(self, run_id: str) -> StoredRun:
        row = self.conn.execute(f"SELECT {RUN_COLUMNS} FROM runs WHERE run_id = ?",
                                (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"no run {run_id!r} in {self.path}")
        return self._to_stored_run(row)

    def load_transcript(self, run_id: str) -> Transcript:
        return self.load_run(run_id).transcript

    def list_runs(self, *, suite_id: str | None = None, agent_name: str | None = None,
                  persona_id: str | None = None) -> list[StoredRun]:
        """Runs oldest first, optionally filtered. Each filter left as None matches all."""
        rows = self.conn.execute(
            f"""SELECT {RUN_COLUMNS} FROM runs
               WHERE (? IS NULL OR suite_id = ?)
                 AND (? IS NULL OR agent_name = ?)
                 AND (? IS NULL OR persona_id = ?)
               ORDER BY created_at, run_id""",
            (suite_id, suite_id, agent_name, agent_name, persona_id, persona_id)).fetchall()
        return [self._to_stored_run(r) for r in rows]

    def _to_stored_run(self, row: tuple) -> StoredRun:
        (run_id, created_at, suite_id, agent_name, persona_id, status, outcome, elapsed_s,
         failed_by, error_kind, error_turn, error_detail,
         leak_fact_id, leak_turn, leak_method, leak_phrase, judge_model,
         judge_calls, judge_in, judge_out, judge_thought, judge_latency_s, judge_wait_s) = row
        judge_usage = (JudgeUsage(judge_calls, judge_in, judge_out, judge_thought,
                                  judge_latency_s or 0.0, judge_wait_s or 0.0)
                       if judge_calls is not None else None)
        turns = tuple(
            Turn(n=n, speaker=Speaker(speaker), text=text, latency_s=latency_s,
                 input_tokens=in_tok, output_tokens=out_tok, attempts=attempts,
                 earned=tuple(json.loads(earned)), thought_tokens=thought_tok, model=model)
            for (n, speaker, text, latency_s, in_tok, out_tok, attempts, earned, thought_tok, model)
            in self.conn.execute(
                """SELECT n, speaker, text, latency_s, input_tokens, output_tokens,
                          attempts, earned, thought_tokens, model
                   FROM turns WHERE run_id = ? ORDER BY n""", (run_id,)))
        leak = (Leak(fact_id=leak_fact_id, turn=leak_turn, method=LeakMethod(leak_method),
                     phrase=leak_phrase) if leak_fact_id is not None else None)
        transcript = Transcript(
            run_id=run_id, agent_name=agent_name, persona_id=persona_id, turns=turns,
            status=RunStatus(status), outcome=Outcome(outcome) if outcome else None,
            elapsed_s=elapsed_s, failed_by=Speaker(failed_by) if failed_by else None,
            error_kind=ErrorKind(error_kind) if error_kind else None,
            error_turn=error_turn, error_detail=error_detail, leak=leak,
            judge_model=judge_model, judge_usage=judge_usage)
        return StoredRun(transcript, datetime.fromisoformat(created_at), suite_id)

    # ---- scores (append-only) --------------------------------------------
    def add_scores(self, rows: Iterable[ScoreRow]) -> None:
        """Append score rows in one transaction. Refuses (and saves none) if any row
        has no judge model, cites a turn that doesn't exist, is out of range,
        repeats a (run, scorer_version, skill) that's already stored, or would mix
        judge models within one suite and scorer_version."""
        rows = list(rows)
        try:
            with self.conn:
                for r in rows:
                    if not r.judge_model.strip():
                        raise StoreError(f"{r.skill} score for {r.run_id} has no judge model")
                    turn_numbers = {n for (n,) in self.conn.execute(
                        "SELECT n FROM turns WHERE run_id = ?", (r.run_id,))}
                    if not turn_numbers:
                        raise StoreError(f"no run {r.run_id!r} (or it has no turns)")
                    missing = sorted(set(r.evidence_turns) - turn_numbers)
                    if not r.evidence_turns or missing:
                        raise StoreError(
                            f"{r.skill} score for {r.run_id} must cite existing turns; "
                            f"missing {missing}" if missing else
                            f"{r.skill} score for {r.run_id} cites no turns")
                    (suite_id,) = self.conn.execute(
                        "SELECT suite_id FROM runs WHERE run_id = ?", (r.run_id,)).fetchone()
                    if suite_id is not None:
                        # Sees rows inserted earlier in this same batch (same transaction).
                        used = {m for (m,) in self.conn.execute(
                            """SELECT DISTINCT s.judge_model FROM scores s
                               JOIN runs u ON u.run_id = s.run_id
                               WHERE u.suite_id = ? AND s.scorer_version = ?""",
                            (suite_id, r.scorer_version))}
                        if used and used != {r.judge_model}:
                            raise StoreError(
                                f"suite {suite_id}, scorer {r.scorer_version} is judged by "
                                f"{sorted(used)}; refusing {r.judge_model}. To switch judges, "
                                "use a new scorer_version")
                    self.conn.execute(
                        """INSERT INTO scores (run_id, scorer_version, skill, score,
                                               evidence_turns, rationale, created_at, judge_model)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (r.run_id, r.scorer_version, r.skill, r.score,
                         json.dumps(list(r.evidence_turns)), r.rationale, _iso(_now()),
                         r.judge_model))
        except sqlite3.IntegrityError as e:
            raise StoreError(f"scores not saved: {e}") from None

    def scores_for(self, run_id: str, scorer_version: str | None = None) -> list[ScoreRow]:
        rows = self.conn.execute(
            """SELECT run_id, scorer_version, skill, score, evidence_turns, rationale, judge_model
               FROM scores
               WHERE run_id = ? AND (? IS NULL OR scorer_version = ?)
               ORDER BY scorer_version, skill""",
            (run_id, scorer_version, scorer_version)).fetchall()
        return [ScoreRow(run_id, ver, skill, score, tuple(json.loads(ev)), why, judge)
                for (run_id, ver, skill, score, ev, why, judge) in rows]

    def add_scoring(self, rows: Iterable[ScoreRow], call: ScoreCall) -> None:
        """Save one run's scores and the cost of scoring it. If the scores are
        refused, the cost row is removed too, so the two never disagree."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO score_calls VALUES (?,?,?,?,?,?,?,?,?)",
                (call.run_id, call.scorer_version, call.judge_model, call.input_tokens,
                 call.output_tokens, call.thought_tokens, call.latency_s, call.wait_s,
                 _iso(_now())))
        try:
            self.add_scores(rows)
        except StoreError:
            with self.conn:
                self.conn.execute(
                    "DELETE FROM score_calls WHERE run_id = ? AND scorer_version = ?",
                    (call.run_id, call.scorer_version))
            raise

    def score_calls(self, suite_id: str, scorer_version: str) -> list[ScoreCall]:
        rows = self.conn.execute(
            """SELECT c.run_id, c.scorer_version, c.judge_model, c.input_tokens,
                      c.output_tokens, c.thought_tokens, c.latency_s, c.wait_s
               FROM score_calls c JOIN runs r ON r.run_id = c.run_id
               WHERE r.suite_id = ? AND c.scorer_version = ?""",
            (suite_id, scorer_version)).fetchall()
        return [ScoreCall(*row) for row in rows]

    def scorer_versions(self, suite_id: str) -> list[str]:
        """Scorer versions that have scored at least one run of this suite."""
        return [v for (v,) in self.conn.execute(
            """SELECT DISTINCT s.scorer_version FROM scores s JOIN runs r ON r.run_id = s.run_id
               WHERE r.suite_id = ? ORDER BY s.scorer_version""", (suite_id,))]

    def suites(self) -> list[tuple[str, int, str]]:
        """(suite_id, number of runs, first run's time), newest suite first."""
        return list(self.conn.execute(
            """SELECT suite_id, COUNT(*), MIN(created_at) FROM runs
               WHERE suite_id IS NOT NULL GROUP BY suite_id ORDER BY MIN(created_at) DESC"""))

    # ---- retention ---------------------------------------------------------
    def purge(self, older_than_days: int = RETENTION_DAYS, *, dry_run: bool = False,
              now: datetime | None = None) -> int:
        """Delete runs created more than N days ago, with their turns and scores.
        Returns how many runs were (or, with dry_run, would be) deleted."""
        if older_than_days < 1:
            raise ValueError("older_than_days must be at least 1")
        cutoff = _iso((now or _now()) - timedelta(days=older_than_days))
        (count,) = self.conn.execute(
            "SELECT COUNT(*) FROM runs WHERE created_at < ?", (cutoff,)).fetchone()
        if not dry_run and count:
            with self.conn:
                self.conn.execute("DELETE FROM runs WHERE created_at < ?", (cutoff,))
        return count

    def counts(self) -> dict[str, int]:
        return {table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("runs", "turns", "scores")}
