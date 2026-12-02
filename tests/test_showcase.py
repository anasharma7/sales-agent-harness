"""The showcase page: built from saved runs only, and safe to open. All offline."""

import json

from harness.cli import main
from harness.personas import load_personas, load_scenario
from harness.scorer import SCORER_VERSION, SKILL_IDS
from harness.showcase import DATA_MARK, build_showcase, render_showcase
from harness.store import Store


def fake_suite(tmp_path):
    main(["suite", "--fake", "--runs", "1", "--suite-id", "demo", "--out", str(tmp_path / "r.html")])


def build(isolated_db):
    with Store(isolated_db) as store:
        return build_showcase(store, suite_id="demo", scorer_version=SCORER_VERSION,
                              personas=load_personas(), scenario=load_scenario())


def test_the_data_comes_from_the_saved_runs(tmp_path, isolated_db):
    fake_suite(tmp_path)
    data = build(isolated_db)
    with Store(isolated_db) as store:
        saved = {r.transcript.run_id: r.transcript for r in store.list_runs(suite_id="demo")}

    assert len(data["runs"]) == len(saved) == 6
    for run in data["runs"]:
        t = saved[run["id"]]
        assert [x["text"] for x in run["turns"]] == [x.text for x in t.turns]
        assert [s["skill"] for s in run["scores"]] == list(SKILL_IDS)
        turn_numbers = {x["n"] for x in run["turns"]}
        assert all(set(s["turns"]) <= turn_numbers for s in run["scores"])   # cited turns exist
    assert data["is_fake"] and data["trust"]["conversations"] == 6


def test_every_buyer_and_agent_in_the_suite_is_shown(tmp_path, isolated_db):
    fake_suite(tmp_path)
    data = build(isolated_db)
    assert {b["id"] for b in data["buyers"]} == set(load_personas())
    assert {a["name"] for a in data["agents"]} == {"pitch_first", "discovery_first"}
    assert all(len(b["facts"]) == 2 and b["facts"][0]["unlock"] for b in data["buyers"])
    assert data["start"]["buyer"] in {b["id"] for b in data["buyers"]}


def test_the_opening_call_is_the_one_with_the_most_earned_facts(tmp_path, isolated_db):
    fake_suite(tmp_path)
    runs = build(isolated_db)["runs"]
    earned = [sum(len(t["earned"]) for t in r["turns"]) for r in runs]
    assert earned == sorted(earned, reverse=True)


def test_the_page_carries_the_data_and_text_cannot_break_out_of_it(tmp_path, isolated_db):
    fake_suite(tmp_path)
    data = build(isolated_db)
    data["runs"][0]["turns"][0]["text"] = 'Hi </script><script>alert("x")</script>'
    html = render_showcase(data)

    assert DATA_MARK not in html
    assert html.count("</script>") == 2            # the data block and the page script, no more
    start = html.index('type="application/json">') + len('type="application/json">')
    payload = html[start:html.index("</script>", start)]
    assert json.loads(payload)["runs"][0]["turns"][0]["text"].startswith("Hi </script>")
    assert "innerHTML" not in html                 # model text is only ever set as plain text


def test_the_showcase_command_writes_the_page(capsys, tmp_path, isolated_db):
    fake_suite(tmp_path)
    capsys.readouterr()
    out = tmp_path / "show" / "index.html"
    assert main(["showcase", "--suite-id", "demo", "--out", str(out)]) == 0
    assert "6 scored conversations" in capsys.readouterr().out
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_the_showcase_command_needs_a_saved_suite(capsys, tmp_path, isolated_db):
    assert main(["showcase", "--suite-id", "nope", "--out", str(tmp_path / "x.html")]) == 2
