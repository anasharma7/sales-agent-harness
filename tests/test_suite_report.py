"""Suite, scoring pass, re-score dry run and the HTML report. All offline."""

import dataclasses
import json
from datetime import datetime, timezone

import pytest

from conftest import make_turns
from harness.cli import main
from harness.llm import FakeLLM
from harness.models import ErrorKind, Leak, LeakMethod, Outcome, RunStatus, Speaker, Transcript
from harness.personas import load_personas, load_scenario
from harness.report import build_report, render_html
from harness.scorer import SCORER_VERSION, SKILL_IDS, Scorer
from harness.store import ScoreRow, Store
from harness.suite import QUOTA_MARK, format_preview, run_suite, score_suite

PERSONAS = load_personas()
DANA = PERSONAS["dana_reyes_cfo"]
LINES = ["Hi Dana. How do invoices work today?", "By hand.",
         "Where does the budget stand?", "It's frozen until Q3.",
         "Could we meet Tuesday at 10?", "Send details first."]
_ids = iter(range(10_000))


def make_run(agent="discovery_first", outcome=Outcome.FOLLOW_UP, status=RunStatus.COMPLETED,
             lines=LINES, **extra) -> Transcript:
    turns = make_turns(*lines)
    if len(turns) > 2:
        turns[2] = dataclasses.replace(turns[2], earned=("budget_frozen_q3",))
    return Transcript(run_id=f"run{next(_ids):04d}", agent_name=agent, persona_id=DANA.id,
                      turns=tuple(turns), status=status, outcome=outcome, elapsed_s=2.0, **extra)


def error_run(agent="discovery_first", detail="boom"):
    return make_run(agent, outcome=None, status=RunStatus.ENDED_ERROR, lines=LINES[:1],
                    failed_by=None, error_kind=ErrorKind.EXCEPTION, error_turn=2,
                    error_detail=detail)


def judge_reply(score=2, turn=3, **per_skill):
    return json.dumps({"scores": [
        {"skill": s, "score": per_skill.get(s, score), "evidence_turns": [turn],
         "reason": f"Reason for {s}."} for s in SKILL_IDS]})


def scorer(replies, version="v1"):
    llm = FakeLLM(replies)
    llm.model = "test-judge"
    return Scorer(llm, load_scenario(), version=version)


def quiet(_line):
    pass


# ---- running a suite --------------------------------------------------------

def test_a_suite_runs_every_agent_against_every_buyer(isolated_db):
    seen = []

    def run_one(persona, kind):
        seen.append((persona.id, kind))
        return dataclasses.replace(make_run(kind), persona_id=persona.id)

    with Store(isolated_db) as store:
        result = run_suite(store, suite_id="s1", personas=list(PERSONAS.values()),
                           agent_kinds=("pitch_first", "discovery_first"), runs=2,
                           run_one=run_one, log=quiet)
        assert (result.valid, result.excluded, result.short) == (12, 0, [])
        assert len(store.list_runs(suite_id="s1")) == 12
    assert len(set(seen)) == 6 and len(seen) == 12


def test_an_excluded_run_is_saved_and_replaced(isolated_db):
    queue = [error_run(), make_run(), make_run()]
    with Store(isolated_db) as store:
        result = run_suite(store, suite_id="s1", personas=[DANA],
                           agent_kinds=("discovery_first",), runs=2,
                           run_one=lambda p, k: queue.pop(0), log=quiet)
        assert (result.valid, result.excluded) == (2, 1)
        assert len(store.list_runs(suite_id="s1")) == 3     # the failed run is kept as evidence


def test_a_pair_that_keeps_failing_is_reported_short_not_retried_forever(isolated_db):
    calls = []

    def always_fails(persona, kind):
        calls.append(1)
        return error_run()

    with Store(isolated_db) as store:
        result = run_suite(store, suite_id="s1", personas=[DANA],
                           agent_kinds=("discovery_first",), runs=2,
                           run_one=always_fails, log=quiet)
    assert len(calls) == 4                                   # 2 wanted + 2 replacements
    assert result.short == ["discovery_first x Dana Reyes: 0/2"]


def test_five_clean_runs_per_pair_all_run(isolated_db):
    """Regression: the attempt limit used to shrink with each success and stop at 4 of 5."""
    with Store(isolated_db) as store:
        result = run_suite(store, suite_id="s1", personas=[DANA],
                           agent_kinds=("discovery_first",), runs=5,
                           run_one=lambda p, k: make_run(), log=quiet)
    assert (result.valid, result.short) == (5, [])


def test_replacements_are_still_allowed_late_in_a_pair(isolated_db):
    queue = [make_run(), make_run(), make_run(), make_run(), error_run(), error_run(), make_run()]
    with Store(isolated_db) as store:
        result = run_suite(store, suite_id="s1", personas=[DANA],
                           agent_kinds=("discovery_first",), runs=5,
                           run_one=lambda p, k: queue.pop(0), log=quiet)
    assert (result.valid, result.excluded, result.short) == (5, 2, [])


def test_a_suite_continues_where_it_stopped(isolated_db):
    with Store(isolated_db) as store:
        kwargs = dict(suite_id="s1", personas=[DANA], agent_kinds=("discovery_first",),
                      run_one=lambda p, k: make_run(), log=quiet)
        run_suite(store, runs=2, **kwargs)
        again = run_suite(store, runs=3, **kwargs)
        assert (again.skipped, again.valid) == (2, 1)
        assert len(store.list_runs(suite_id="s1")) == 3


def test_a_daily_quota_stops_the_suite_at_once(isolated_db):
    calls = []

    def out_of_quota(persona, kind):
        calls.append(1)
        return error_run(detail=f"QuotaExhaustedError: m: {QUOTA_MARK} reached")

    with Store(isolated_db) as store:
        result = run_suite(store, suite_id="s1", personas=list(PERSONAS.values()),
                           agent_kinds=("pitch_first", "discovery_first"), runs=5,
                           run_one=out_of_quota, log=quiet)
    assert result.stopped_by_quota and len(calls) == 1


# ---- scoring a suite --------------------------------------------------------

@pytest.fixture
def suite_store(isolated_db):
    with Store(isolated_db) as store:
        for t in (make_run(), make_run(), error_run()):
            store.save_transcript(t, suite_id="s1")
        yield store


def test_scoring_saves_scores_and_their_cost_and_skips_excluded_runs(suite_store):
    result = score_suite(suite_store, scorer([judge_reply(), judge_reply()]), PERSONAS,
                         suite_id="s1", timeout_s=5, log=quiet)
    assert (result.scored, result.failed) == (2, [])
    assert suite_store.counts()["scores"] == 2 * len(SKILL_IDS)
    calls = suite_store.score_calls("s1", "v1")
    assert len(calls) == 2 and {c.judge_model for c in calls} == {"test-judge"}


def test_scoring_twice_does_not_score_a_run_twice(suite_store):
    score_suite(suite_store, scorer([judge_reply(), judge_reply()]), PERSONAS,
                suite_id="s1", timeout_s=5, log=quiet)
    again = score_suite(suite_store, scorer([]), PERSONAS, suite_id="s1", timeout_s=5, log=quiet)
    assert (again.scored, again.already) == (0, 2)


def test_a_judge_that_fails_twice_leaves_the_run_unscored(suite_store):
    result = score_suite(suite_store, scorer(["not json", "still not json", judge_reply()]),
                         PERSONAS, suite_id="s1", timeout_s=5, log=quiet)
    assert result.scored == 1 and len(result.failed) == 1
    assert suite_store.counts()["scores"] == len(SKILL_IDS)
    assert len(suite_store.score_calls("s1", "v1")) == 1     # no cost row without scores


def test_a_score_citing_a_missing_turn_is_never_saved(suite_store):
    bad = judge_reply(turn=99)
    result = score_suite(suite_store, scorer([bad, bad, bad, bad]), PERSONAS,
                         suite_id="s1", timeout_s=5, log=quiet)
    assert result.scored == 0 and suite_store.counts()["scores"] == 0


# ---- re-scoring with a dry run ----------------------------------------------

def test_a_dry_run_shows_old_vs_new_and_writes_nothing(suite_store):
    score_suite(suite_store, scorer([judge_reply(2), judge_reply(2)]), PERSONAS,
                suite_id="s1", timeout_s=5, log=quiet)
    before = suite_store.counts()

    v2 = scorer([judge_reply(2, discovery=1), judge_reply(2)], version="v2")
    result = score_suite(suite_store, v2, PERSONAS, suite_id="s1", timeout_s=5,
                         dry_run=True, compare_to="v1", log=quiet)
    text = format_preview(result, "v2", "v1")

    assert suite_store.counts() == before                    # nothing written
    assert suite_store.scorer_versions("s1") == ["v1"]
    assert "DRY RUN: scorer v2 vs. v1. Nothing was saved." in text
    assert "discovery 2 -> 1 *" in text and "next_step 2 -> 2" in text
    assert f"1 of {2 * len(SKILL_IDS)} scores would change" in text


def test_applying_a_rescore_adds_a_new_version_beside_the_old_one(suite_store):
    score_suite(suite_store, scorer([judge_reply(2), judge_reply(2)]), PERSONAS,
                suite_id="s1", timeout_s=5, log=quiet)
    score_suite(suite_store, scorer([judge_reply(1), judge_reply(1)], version="v2"), PERSONAS,
                suite_id="s1", timeout_s=5, log=quiet)
    assert suite_store.scorer_versions("s1") == ["v1", "v2"]
    run_id = suite_store.list_runs(suite_id="s1")[0].transcript.run_id
    assert {r.score for r in suite_store.scores_for(run_id, "v1")} == {2}   # v1 untouched
    assert {r.score for r in suite_store.scores_for(run_id, "v2")} == {1}


# ---- the report's numbers ---------------------------------------------------

def add_scored(store, agent, scores, outcome=Outcome.FOLLOW_UP, turn=3):
    t = make_run(agent, outcome)
    store.save_transcript(t, suite_id="s1")
    store.add_scores([ScoreRow(t.run_id, "v1", skill, scores.get(skill, 2), (turn,),
                               f"Reason for {skill}.", "test-judge") for skill in SKILL_IDS])
    return t


@pytest.fixture
def report(isolated_db):
    with Store(isolated_db) as store:
        # discovery_first: discovery 3, 3, 2 and every run positive.
        for d in (3, 3, 2):
            add_scored(store, "discovery_first", {"discovery": d})
        # pitch_first: discovery 1, 0, 1; one run lost.
        add_scored(store, "pitch_first", {"discovery": 1})
        low = add_scored(store, "pitch_first", {"discovery": 0}, Outcome.LOST)
        add_scored(store, "pitch_first", {"discovery": 1})
        store.save_transcript(error_run("pitch_first"), suite_id="s1")
        leaky = make_run("pitch_first", outcome=None, status=RunStatus.ENDED_LEAK,
                         failed_by=Speaker.BUYER,
                         leak=Leak("budget_frozen_q3", 4, LeakMethod.PHRASE, "frozen"))
        store.save_transcript(leaky, suite_id="s1")
        data = build_report(store, suite_id="s1", scorer_version="v1", personas=PERSONAS,
                            scenario=load_scenario(),
                            now=datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc))
    return data, low, leaky


def agent(data, name):
    return next(a for a in data.agents if a.name == name)


def test_report_gives_mean_range_and_pass_rate_per_skill(report):
    data, _, _ = report
    d = agent(data, "discovery_first").skills[0]
    p = agent(data, "pitch_first").skills[0]
    assert (d.skill, round(d.mean, 2), d.low, d.high, d.pass_rate, d.n) == \
        ("discovery", 2.67, 2, 3, 1.0, 3)
    assert (round(p.mean, 2), p.low, p.high, p.pass_rate) == (0.67, 0, 1, 0.0)


def test_report_applies_the_ready_bar(report):
    data, _, _ = report
    ready, not_ready = agent(data, "discovery_first"), agent(data, "pitch_first")
    assert ready.verdict == "Ready" and ready.positive_rate == 1.0
    assert not_ready.verdict == "Not ready" and "Discovery" in not_ready.verdict_why


def test_excluded_runs_are_counted_apart_and_never_scored(report):
    data, _, _ = report
    p = agent(data, "pitch_first")
    assert (p.valid, p.excluded_errors, p.excluded_leaks, p.scored) == (3, 1, 1, 3)


def test_comparison_says_who_is_ahead_or_no_clear_difference(report):
    data, _, _ = report
    by_skill = dict(data.comparison)
    assert "discovery_first is ahead" in by_skill["Discovery"]      # 2-3 vs 0-1: no overlap
    assert by_skill["Next step"].startswith("No clear difference yet: both average 2.0")


def test_overlapping_ranges_name_the_higher_average_without_calling_a_winner(isolated_db):
    with Store(isolated_db) as store:
        for d in (1, 3):
            add_scored(store, "discovery_first", {"discovery": d})
        for d in (0, 1):
            add_scored(store, "pitch_first", {"discovery": d})
        data = build_report(store, suite_id="s1", scorer_version="v1", personas=PERSONAS,
                            scenario=load_scenario())
    text = dict(data.comparison)["Discovery"]
    assert text.startswith("No clear difference yet: discovery_first averages higher (2.0 vs. 0.5)")
    assert "is ahead" not in text


def test_every_failure_names_its_run_and_turn(report):
    data, low, leaky = report
    found = {(f.run_id, f.turn, f.kind) for f in data.failures}
    assert (low.run_id, 3, "Discovery 0/3") in found
    assert (leaky.run_id, 4, "Leak") in found
    assert any(f.kind == "Harness error" and f.turn == 2 for f in data.failures)
    low_failure = next(f for f in data.failures if f.run_id == low.run_id)
    assert low_failure.quote == LINES[2]            # the line at the cited turn


def test_cost_is_unknown_when_tokens_were_not_reported(report):
    data, _, _ = report
    assert data.total_cost is None and agent(data, "pitch_first").mean_cost is None
    assert "unknown" in render_html(data)


def test_an_agent_with_unscored_runs_is_incomplete_not_ready(isolated_db):
    with Store(isolated_db) as store:
        add_scored(store, "discovery_first", {})
        store.save_transcript(make_run("discovery_first"), suite_id="s1")
        data = build_report(store, suite_id="s1", scorer_version="v1", personas=PERSONAS,
                            scenario=load_scenario())
    assert agent(data, "discovery_first").verdict == "Incomplete"


def test_report_for_an_unknown_suite_is_an_error(isolated_db):
    with Store(isolated_db) as store, pytest.raises(KeyError):
        build_report(store, suite_id="nope", scorer_version="v1", personas=PERSONAS,
                     scenario=load_scenario())


# ---- the page ---------------------------------------------------------------

def test_the_page_shows_verdicts_failures_and_every_conversation(report):
    data, low, leaky = report
    html = render_html(data)
    assert html.startswith("<!doctype html>") and "</html>" in html
    assert ">Ready<" in html and ">Not ready<" in html
    assert f'href="#run-{low.run_id}"' in html and f'id="run-{low.run_id}"' in html
    assert "turn 3" in html and "Discovery 0/3" in html
    # The honest caveats are on the page, at the top, as short facts.
    assert "Checked against human labels" in html and ">Not yet<" in html
    assert html.index("Checked against human labels") < html.index("<h2>Readiness</h2>")
    # The evidence is one click away, not spread across the page.
    assert html.count('<details class="section"') == 5
    assert "Keyword and phrase rules in code, no AI judge" in html
    for line in LINES:
        assert line.replace("'", "&#x27;") in html


def test_the_page_escapes_whatever_a_model_said(isolated_db):
    nasty = ["Hi <script>alert(1)</script>", "By hand.", "Budget?", "No.", "Meet?", "Later."]
    with Store(isolated_db) as store:
        store.save_transcript(make_run(lines=nasty), suite_id="s1")
        data = build_report(store, suite_id="s1", scorer_version="v1", personas=PERSONAS,
                            scenario=load_scenario())
    html = render_html(data)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# ---- the commands -----------------------------------------------------------

def test_fake_suite_command_runs_scores_and_writes_the_report(capsys, tmp_path, isolated_db):
    out = tmp_path / "sample.html"
    code = main(["suite", "--fake", "--runs", "2", "--suite-id", "demo", "--out", str(out)])
    text = capsys.readouterr().out

    assert code == 0
    assert "2 agents x 3 buyers x 2 runs = 12 conversations" in text
    assert "Scored 12 conversation(s)" in text and f"Report: {out}" in text
    html = out.read_text()
    assert "Sample built from scripted FAKE conversations" in html
    with Store(isolated_db) as store:
        assert len(store.list_runs(suite_id="demo")) == 12
        assert store.counts()["scores"] == 12 * len(SKILL_IDS)


def test_rerunning_the_same_suite_adds_nothing(capsys, tmp_path, isolated_db):
    args = ["suite", "--fake", "--runs", "1", "--suite-id", "demo", "--out", str(tmp_path / "r.html")]
    main(args)
    capsys.readouterr()
    assert main(args) == 0
    assert "0 new valid, 6 already saved" in capsys.readouterr().out


def test_score_dry_run_command_prints_a_preview_and_saves_nothing(capsys, tmp_path, isolated_db):
    main(["suite", "--fake", "--runs", "1", "--suite-id", "demo", "--out", str(tmp_path / "r.html")])
    capsys.readouterr()
    code = main(["score", "--fake", "--suite-id", "demo", "--scorer-version", "next",
                 "--dry-run", "--compare-to", SCORER_VERSION])
    text = capsys.readouterr().out

    assert code == 0
    assert f"DRY RUN: scorer next vs. {SCORER_VERSION}. Nothing was saved." in text
    assert "0 of 24 scores would change" in text
    with Store(isolated_db) as store:
        assert store.scorer_versions("demo") == [SCORER_VERSION]


def test_report_command_uses_the_newest_suite(capsys, tmp_path, isolated_db):
    main(["suite", "--fake", "--runs", "1", "--suite-id", "demo", "--out", str(tmp_path / "a.html")])
    capsys.readouterr()
    out = tmp_path / "b.html"
    assert main(["report", "--out", str(out)]) == 0
    assert f"Report for suite demo (scorer {SCORER_VERSION})" in capsys.readouterr().out
    assert out.exists()


def test_report_and_score_without_a_suite_say_what_to_do(capsys):
    assert main(["report"]) == 2 and main(["score", "--fake"]) == 2
    assert "Run `harness suite` first" in capsys.readouterr().err


def test_real_suite_without_a_key_is_a_clear_message(capsys):
    assert main(["suite", "--runs", "1"]) == 2
    assert "Can't start a real suite" in capsys.readouterr().err
