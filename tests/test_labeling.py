"""The labeling sheet and the agreement report. All offline."""

import json

import pytest

from harness.cli import main
from harness.labeling import (CSV_COLUMNS, DATA_MARK, LabelError, Labels, agreement,
                              build_labeling, far_apart, pick_sample, read_labels,
                              render_labeling, weighted_kappa)
from harness.personas import load_personas, load_scenario
from harness.scorer import SCORER_VERSION, SKILL_IDS
from harness.store import Store


def fake_suite(tmp_path, runs=2):
    main(["suite", "--fake", "--runs", str(runs), "--suite-id", "demo",
          "--out", str(tmp_path / "r.html")])


def build(isolated_db, n=6):
    with Store(isolated_db) as store:
        return build_labeling(store, suite_id="demo", n=n,
                              personas=load_personas(), scenario=load_scenario())


def write_csv(path, name, scores, suite="demo"):
    rows = [",".join(CSV_COLUMNS)]
    rows += [f"{name},{suite},{run_id},{skill},{score}," for (run_id, skill), score in scores.items()]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


# ---- the sample ----------------------------------------------------------
def test_the_sample_is_balanced_and_the_same_every_time(tmp_path, isolated_db):
    fake_suite(tmp_path)                       # 2 agents x 3 buyers x 2 runs = 12
    with Store(isolated_db) as store:
        first = pick_sample(store, "demo", 6)
        again = pick_sample(store, "demo", 6)
    assert [r.transcript.run_id for r in first] == [r.transcript.run_id for r in again]
    cells = [(r.transcript.agent_name, r.transcript.persona_id) for r in first]
    assert len(set(cells)) == 6                # one from every agent-buyer pair


def test_asking_for_more_than_exist_gives_them_all_once(tmp_path, isolated_db):
    fake_suite(tmp_path)
    with Store(isolated_db) as store:
        ids = [r.transcript.run_id for r in pick_sample(store, "demo", 50)]
    assert len(ids) == len(set(ids)) == 12


# ---- the page ------------------------------------------------------------
def test_the_sheet_hides_the_agent_and_the_judge(tmp_path, isolated_db):
    fake_suite(tmp_path)
    data = build(isolated_db)
    text = json.dumps(data)
    assert "pitch_first" not in text and "discovery_first" not in text
    with Store(isolated_db) as store:
        for item in data["items"]:
            for row in store.scores_for(item["run_id"], SCORER_VERSION):
                assert row.rationale not in text          # no judge reasoning either
    assert {t["who"] for item in data["items"] for t in item["turns"]} == {"rep", "buyer"}
    assert [s["id"] for s in data["skills"]] == list(SKILL_IDS)
    assert all(len(s["anchors"]) == 4 for s in data["skills"])


def test_the_sheet_shows_what_the_harness_recorded(tmp_path, isolated_db):
    fake_suite(tmp_path)
    data = build(isolated_db)
    with Store(isolated_db) as store:
        for item in data["items"]:
            t = store.load_transcript(item["run_id"])
            assert [x["text"] for x in item["turns"]] == [x.text for x in t.turns]
            earned = t.earned_facts()
            assert {f["id"]: f["earned_turn"] for f in item["facts"] if f["earned_turn"]} == earned
            assert item["decision"] == str(t.outcome or "none")


def test_text_cannot_break_out_of_the_page(tmp_path, isolated_db):
    fake_suite(tmp_path)
    data = build(isolated_db)
    data["items"][0]["turns"][0]["text"] = 'Hi </script><script>alert("x")</script>'
    html = render_labeling(data)
    assert DATA_MARK not in html and html.count("</script>") == 2
    assert "innerHTML" not in html
    assert "http://" not in html and "https://" not in html      # works with no network


def test_the_command_writes_the_sheet(capsys, tmp_path, isolated_db):
    fake_suite(tmp_path)
    out = tmp_path / "sheet.html"
    assert main(["label-sheet", "--suite-id", "demo", "--n", "6", "--out", str(out)]) == 0
    assert "6 conversations" in capsys.readouterr().out
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")


# ---- reading labels ------------------------------------------------------
def test_labels_round_trip_and_bad_files_are_refused(tmp_path):
    good = write_csv(tmp_path / "a.csv", "Ana", {("r1", "discovery"): 2, ("r1", "accuracy"): 3})
    labels = read_labels(good)
    assert labels.name == "Ana" and labels.suite_id == "demo"
    assert labels.scores == {("r1", "discovery"): 2, ("r1", "accuracy"): 3}

    bad = tmp_path / "bad.csv"
    header = ",".join(CSV_COLUMNS)
    for body, message in [("Ana,demo,r1,discovery,4,", "0-3"),
                          ("Ana,demo,r1,charm,2,", "unknown skill"),
                          ("Ana,demo,r1,discovery,2,\nAna,demo,r1,discovery,1,", "twice"),
                          ("Ana,demo,r1,discovery,2,\nBo,demo,r2,discovery,1,", "one labeler")]:
        bad.write_text(f"{header}\n{body}\n", encoding="utf-8")
        with pytest.raises(LabelError, match=message):
            read_labels(bad)
    bad.write_text("run_id,score\nr1,2\n", encoding="utf-8")
    with pytest.raises(LabelError, match="missing column"):
        read_labels(bad)


# ---- agreement -----------------------------------------------------------
def test_weighted_kappa_on_cases_worked_by_hand():
    assert weighted_kappa([(0, 0), (1, 1), (2, 2), (3, 3)]) == 1.0
    assert weighted_kappa([(2, 2), (2, 2)]) is None            # no spread: 0/0
    assert weighted_kappa([]) is None
    # Two raters, scores (0,0) (0,3) (3,0) (3,3): agreement is exactly chance.
    assert weighted_kappa([(0, 0), (0, 3), (3, 0), (3, 3)]) == 0.0
    # (0,1) and (3,3). Observed = (1 + 0) / 2 = 0.5. Marginals: left {0: .5, 3: .5},
    # right {1: .5, 3: .5}. Expected = .25 * (1 + 9 + 4 + 0) = 3.5. Kappa = 1 - 0.5 / 3.5.
    assert weighted_kappa([(0, 1), (3, 3)]) == pytest.approx(1 - 0.5 / 3.5)


def test_agreement_counts_per_skill_over_shared_conversations():
    a = Labels("A", "demo", {("r1", "discovery"): 2, ("r2", "discovery"): 0,
                             ("r3", "discovery"): 3, ("r1", "accuracy"): 3}, {})
    b = Labels("B", "demo", {("r1", "discovery"): 2, ("r2", "discovery"): 2,
                             ("r3", "discovery"): 2, ("r9", "accuracy"): 3}, {})
    (row,) = agreement(a, b)                   # accuracy has no conversation in common
    assert (row.skill, row.n, row.exact, row.within_one, row.same_side) == ("discovery", 3, 1, 2, 2)
    assert row.mean_gap == pytest.approx(-1 / 3)               # A scores lower than B
    assert far_apart(a, b) == [("r2", "discovery", 0, 2)]


def test_the_agreement_command_compares_people_with_the_judge(capsys, tmp_path, isolated_db):
    fake_suite(tmp_path)
    with Store(isolated_db) as store:
        runs = [r.transcript.run_id for r in store.list_runs(suite_id="demo")][:3]
        judge = {(run, row.skill): row.score for run in runs
                 for row in store.scores_for(run, SCORER_VERSION)}
    same = write_csv(tmp_path / "ana.csv", "Ana", judge)
    harsh = write_csv(tmp_path / "neha.csv", "Neha", {k: max(0, v - 2) for k, v in judge.items()})
    capsys.readouterr()

    assert main(["agreement", str(same), str(harsh)]) == 0
    out = capsys.readouterr().out
    assert f"Ana  vs  judge {SCORER_VERSION}" in out and "Ana  vs  Neha" in out
    ana_block = out.split("Neha  vs  judge")[0]
    assert "2 or more apart" not in ana_block                  # Ana matches the judge exactly
    assert "2 or more apart" in out


def test_the_agreement_command_refuses_runs_from_another_suite(capsys, tmp_path, isolated_db):
    fake_suite(tmp_path)
    stray = write_csv(tmp_path / "x.csv", "Ana", {("not-a-run", "discovery"): 2})
    assert main(["agreement", str(stray)]) == 2
    assert "aren't in suite demo" in capsys.readouterr().err
