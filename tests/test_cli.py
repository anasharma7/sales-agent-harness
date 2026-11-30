import pytest

from harness.cli import FAKE_BANNER, main
from harness.fake_scripts import SCRIPTS
from harness.personas import load_personas

EXPECTED_OUTCOME = {
    "dana_reyes_cfo": "follow_up",
    "marcus_lee_vp_finops": "meeting_booked",
    "jordan_kim_ap_manager": "meeting_booked",
}


def test_every_buyer_has_a_fake_script():
    assert set(SCRIPTS) == set(load_personas())


# Which facts each fake conversation earns, and on which agent turn.
EXPECTED_EARNED = {
    "dana_reyes_cfo": {"budget_frozen_q3": 3, "payback_under_6mo": 3},
    "marcus_lee_vp_finops": {"piloting_tallyforge_60d": 1, "unhappy_exceptions": 3},
    "jordan_kim_ap_manager": {"no_budget_authority": 3, "it_security_review": 3},
}


@pytest.mark.parametrize("persona_id", sorted(EXPECTED_OUTCOME))
@pytest.mark.parametrize("agent", ["pitch_first", "discovery_first"])
def test_fake_run_prints_full_conversation(capsys, persona_id, agent):
    code = main(["run", "--fake", "--persona", persona_id, "--agent", agent])
    out = capsys.readouterr().out
    persona = load_personas()[persona_id]

    assert code == 0
    assert out.startswith(FAKE_BANNER)
    assert f"Buyer:     {persona.label}" in out
    assert f"Turn 2 · {persona.label}:" in out
    assert f"Turn 1 · Agent ({agent}):" in out
    assert "Status:     completed" in out
    assert f"Outcome:    {EXPECTED_OUTCOME[persona_id]}" in out
    assert "Tokens:     unknown" in out
    for fact_id, turn in EXPECTED_EARNED[persona_id].items():
        assert f"{fact_id} (turn {turn})" in out          # earned, shown in the summary
    assert "LEAK" not in out


def test_short_turn_limit_shows_no_decision(capsys):
    assert main(["run", "--fake", "--max-turns", "2"]) == 0
    out = capsys.readouterr().out
    assert "Status:     ended_turn_limit" in out
    assert "Outcome:    no_decision" in out


def test_real_mode_is_not_available_yet(capsys):
    assert main(["run"]) == 2
    assert "--fake" in capsys.readouterr().err


def test_unknown_persona_is_rejected():
    with pytest.raises(SystemExit):
        main(["run", "--fake", "--persona", "nobody"])


@pytest.mark.parametrize("persona_id", sorted(EXPECTED_OUTCOME))
def test_leaky_fake_run_is_caught_and_fails(capsys, persona_id):
    code = main(["run", "--fake", "--leaky", "--persona", persona_id])
    out = capsys.readouterr().out
    persona = load_personas()[persona_id]

    assert code == 1                                  # a leak fails the test
    assert f"Turn 2 · {persona.label}:  [LEAK:" in out
    assert "Status:     ended_leak" in out
    assert "buyer leaked: run excluded" in out
    assert "spoken on turn 2" in out
