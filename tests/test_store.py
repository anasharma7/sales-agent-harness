"""Transcript store: round trips, append-only scores, cited turns, retention. Temp files only."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.cli import main
from harness.llm import FakeLLM
from harness.models import ErrorKind, LeakMethod, RunStatus, Speaker
from harness.runner import run_conversation
from harness.store import ScoreRow, Store, StoreError

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def say(text, decision=None):
    return json.dumps({"say": text, "decision": decision})


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "sub" / "test.db") as s:   # also checks the folder is created
        yield s


@pytest.fixture
def make_run(dana, scenario):
    """Run a real (fake-model) conversation and return its Transcript."""
    def go(agent_lines, buyer_replies, run_id=None, **kwargs):
        agent = PromptAgent("test_agent", "You are a sales rep.", FakeLLM(agent_lines, "a"))
        buyer = Buyer(dana, scenario, FakeLLM(buyer_replies, "b"))
        return run_conversation(agent, buyer, run_id=run_id, **kwargs)
    return go


@pytest.fixture
def completed(make_run):
    return make_run(["What's the budget picture?", "Tuesday at 10?"],
                    [say("Frozen until Q3."), say("Fine.", "meeting_booked")], run_id="run_ok")


JUDGE = "gemini-3.8-flash"


def score(run_id="run_ok", version="v1", skill="discovery", value=2, turns=(1,), why="asked",
          judge=JUDGE):
    return ScoreRow(run_id, version, skill, value, turns, why, judge)


# ---- round trips -----------------------------------------------------------
def test_completed_run_round_trips_exactly(store, completed):
    store.save_transcript(completed, created_at=NOW)
    saved = store.load_run("run_ok")

    assert saved.transcript == completed          # dataclass equality: every field, every turn
    assert saved.created_at == NOW and saved.suite_id is None
    assert saved.transcript.earned_facts() == {"budget_frozen_q3": 1}
    assert saved.transcript.turns[0].input_tokens is None   # unknown stays unknown


def test_leaked_run_round_trips(store, make_run):
    t = make_run(["How do invoices flow?"], [say("Payback under six months, or no.")],
                 run_id="run_leak")
    store.save_transcript(t)
    back = store.load_transcript("run_leak")
    assert back == t
    assert back.status is RunStatus.ENDED_LEAK and back.leak.method is LeakMethod.PHRASE


def test_errored_run_round_trips(store, make_run):
    t = make_run(["Hi"], ["not json", "still not json"], run_id="run_err")
    store.save_transcript(t)
    back = store.load_transcript("run_err")
    assert back == t
    assert (back.failed_by, back.error_kind, back.error_turn) == (
        Speaker.BUYER, ErrorKind.BAD_OUTPUT, 2)


def test_saving_the_same_run_twice_is_refused(store, completed):
    store.save_transcript(completed)
    with pytest.raises(StoreError, match="run_ok"):
        store.save_transcript(completed)
    assert store.counts() == {"runs": 1, "turns": 4, "scores": 0}   # nothing half-written


def test_unknown_run_raises_key_error(store):
    with pytest.raises(KeyError, match="nope"):
        store.load_run("nope")


def test_list_runs_filters_and_orders_oldest_first(store, make_run):
    for i, (agent_suite, when) in enumerate([("s1", NOW), ("s1", NOW - timedelta(hours=1)),
                                             ("s2", NOW)]):
        t = make_run(["Hi"], [say("Bye.", "lost")], run_id=f"r{i}")
        store.save_transcript(t, suite_id=agent_suite, created_at=when)

    assert [r.transcript.run_id for r in store.list_runs()] == ["r1", "r0", "r2"]
    assert [r.transcript.run_id for r in store.list_runs(suite_id="s1")] == ["r1", "r0"]
    assert store.list_runs(persona_id="dana_reyes_cfo", agent_name="nobody") == []


# ---- scores: append-only, cited turns ------------------------------------------
def test_scores_are_saved_and_read_back(store, completed):
    store.save_transcript(completed)
    store.add_scores([score(), score(skill="next_step", value=3, turns=(3, 4))])
    rows = store.scores_for("run_ok")
    assert [(r.skill, r.score, r.evidence_turns) for r in rows] == [
        ("discovery", 2, (1,)), ("next_step", 3, (3, 4))]


def test_a_score_citing_a_missing_turn_is_refused(store, completed):
    store.save_transcript(completed)
    with pytest.raises(StoreError, match=r"missing \[9\]"):
        store.add_scores([score(), score(skill="objections", turns=(2, 9))])
    assert store.scores_for("run_ok") == []       # all or nothing: the good row wasn't kept


def test_a_score_citing_no_turns_is_refused(store, completed):
    store.save_transcript(completed)
    with pytest.raises(StoreError, match="cites no turns"):
        store.add_scores([score(turns=())])


def test_a_score_for_an_unknown_run_is_refused(store):
    with pytest.raises(StoreError, match="no run"):
        store.add_scores([score(run_id="ghost")])


@pytest.mark.parametrize("value", [-1, 4])
def test_out_of_range_score_is_refused(store, completed, value):
    store.save_transcript(completed)
    with pytest.raises(StoreError):
        store.add_scores([score(value=value)])


def test_rescoring_appends_a_new_version_and_keeps_the_old(store, completed):
    store.save_transcript(completed)
    store.add_scores([score(version="v1", value=1)])
    store.add_scores([score(version="v2", value=3)])

    assert [(r.scorer_version, r.score) for r in store.scores_for("run_ok")] == [
        ("v1", 1), ("v2", 3)]
    assert store.scores_for("run_ok", "v1")[0].score == 1


def test_same_version_cannot_be_written_twice(store, completed):
    store.save_transcript(completed)
    store.add_scores([score()])
    with pytest.raises(StoreError):
        store.add_scores([score(value=3)])


def test_database_itself_blocks_updating_a_score(store, completed):
    store.save_transcript(completed)
    store.add_scores([score()])
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute("UPDATE scores SET score = 3")


# ---- retention -----------------------------------------------------------------
def test_purge_deletes_old_runs_with_their_turns_and_scores(store, make_run):
    old = make_run(["Hi"], [say("Bye.", "lost")], run_id="old")
    new = make_run(["Hi"], [say("Bye.", "lost")], run_id="new")
    store.save_transcript(old, created_at=NOW - timedelta(days=31))
    store.save_transcript(new, created_at=NOW - timedelta(days=29))
    store.add_scores([score(run_id="old"), score(run_id="new")])

    assert store.purge(30, dry_run=True, now=NOW) == 1
    assert store.counts()["runs"] == 2            # dry run deletes nothing

    assert store.purge(30, now=NOW) == 1
    assert [r.transcript.run_id for r in store.list_runs()] == ["new"]
    assert store.counts() == {"runs": 1, "turns": 2, "scores": 1}   # cascade removed the rest


def test_purge_needs_at_least_one_day(store):
    with pytest.raises(ValueError):
        store.purge(0)


# ---- command line ----------------------------------------------------------------
def test_run_saves_by_default_and_show_prints_it(capsys, isolated_db):
    assert main(["run", "--fake"]) == 0
    out = capsys.readouterr().out
    assert f"to {isolated_db}" in out
    run_id = out.split("Saved run ")[1].split()[0]

    assert main(["show", run_id]) == 0
    shown = capsys.readouterr().out
    assert f"Run:       {run_id}" in shown
    assert "Turn 3 · Agent (discovery_first):  [EARNS:" in shown
    assert "Outcome:    follow_up" in shown


def test_no_save_writes_nothing(capsys, isolated_db):
    assert main(["run", "--fake", "--no-save"]) == 0
    assert "Saved run" not in capsys.readouterr().out
    assert not isolated_db.exists()


def test_show_unknown_run_is_a_usage_error(capsys):
    assert main(["show", "nope"]) == 2
    assert "nope" in capsys.readouterr().err


def test_purge_command_dry_run(capsys, isolated_db):
    main(["run", "--fake"])
    capsys.readouterr()
    assert main(["purge", "--dry-run"]) == 0
    assert "Would delete 0 run(s) older than 30 days" in capsys.readouterr().out
    assert main(["purge", "--older-than", "0"]) == 2


# ---- real-model fields and migration ------------------------------------------------------
def test_thinking_tokens_and_model_round_trip(store, completed):
    import dataclasses
    real = dataclasses.replace(completed, turns=tuple(
        dataclasses.replace(x, input_tokens=40, output_tokens=9, thought_tokens=3,
                            model="gemini-3.5-flash-lite") for x in completed.turns))
    store.save_transcript(real)
    back = store.load_transcript("run_ok")
    assert back == real
    assert back.turns[0].thought_tokens == 3 and back.turns[0].model == "gemini-3.5-flash-lite"


def test_database_from_an_older_version_gets_the_new_columns(tmp_path, completed):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)   # the turns table as stage 11 created it
    old.executescript("""
        CREATE TABLE turns (run_id TEXT NOT NULL, n INTEGER NOT NULL, speaker TEXT NOT NULL,
            text TEXT NOT NULL, latency_s REAL NOT NULL, input_tokens INTEGER,
            output_tokens INTEGER, attempts INTEGER NOT NULL, earned TEXT NOT NULL,
            PRIMARY KEY (run_id, n));""")
    old.close()
    with Store(path) as s:
        s.save_transcript(completed)
        assert s.load_transcript("run_ok") == completed



# ---- one judge per suite; every score records its judge ---------------------------------
def suite_run(make_run, store, run_id, suite="s1", judge=JUDGE):
    import dataclasses
    t = dataclasses.replace(make_run(["Hi"], [say("Bye.", "lost")], run_id=run_id),
                            judge_model=judge)
    store.save_transcript(t, suite_id=suite)
    return t


def test_every_score_records_its_judge_model(store, completed):
    store.save_transcript(completed)
    store.add_scores([score()])
    assert store.scores_for("run_ok")[0].judge_model == JUDGE


def test_a_score_without_a_judge_model_is_refused(store, completed):
    store.save_transcript(completed)
    with pytest.raises(StoreError, match="no judge model"):
        store.add_scores([score(judge=" ")])


def test_runs_in_one_suite_must_share_a_judge(store, make_run):
    suite_run(make_run, store, "a", judge=JUDGE)
    with pytest.raises(StoreError, match="Never switch judges mid-suite"):
        suite_run(make_run, store, "b", judge="gemini-3.6-flash")
    suite_run(make_run, store, "c", suite="s2", judge="gemini-3.6-flash")   # new suite: fine
    assert store.load_transcript("a").judge_model == JUDGE


def test_scores_in_one_suite_and_version_must_share_a_judge(store, make_run):
    suite_run(make_run, store, "a")
    suite_run(make_run, store, "b")
    store.add_scores([score(run_id="a")])
    with pytest.raises(StoreError, match="use a new scorer_version"):
        store.add_scores([score(run_id="b", judge="gemini-3.6-flash")])
    # Within one batch, too: nothing from the batch is kept.
    with pytest.raises(StoreError):
        store.add_scores([score(run_id="b", skill="x", version="v2"),
                          score(run_id="b", skill="y", version="v2", judge="gemini-3.6-flash")])
    assert store.scores_for("b") == []
    # The sanctioned way to switch judges: a new scorer_version.
    store.add_scores([score(run_id="b", version="v3", judge="gemini-3.6-flash")])
    assert store.scores_for("b")[0].judge_model == "gemini-3.6-flash"


def test_old_scores_table_gets_a_judge_model_column(tmp_path, completed):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE scores (run_id TEXT NOT NULL, scorer_version TEXT NOT NULL,
            skill TEXT NOT NULL, score INTEGER NOT NULL, evidence_turns TEXT NOT NULL,
            rationale TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY (run_id, scorer_version, skill));""")
    old.close()
    with Store(path) as s:
        s.save_transcript(completed)
        s.add_scores([score()])
        assert s.scores_for("run_ok")[0].judge_model == JUDGE
