import dataclasses

import pytest

from harness.personas import PersonaError, load_persona, load_personas, load_scenario

EXPECTED = {
    "dana_reyes_cfo": ("Dana Reyes", "CFO"),
    "marcus_lee_vp_finops": ("Marcus Lee", "VP Finance Ops"),
    "jordan_kim_ap_manager": ("Jordan Kim", "AP Manager"),
}


def test_all_three_prd_buyers_load():
    personas = load_personas()
    assert set(personas) == set(EXPECTED)
    for pid, (name, role) in EXPECTED.items():
        assert personas[pid].name == name
        assert personas[pid].role == role
        assert personas[pid].label == f"{name} ({role})"


def test_every_fact_has_a_cover_line_and_unlock_hint():
    for persona in load_personas().values():
        assert len(persona.agenda_facts) >= 2
        for fact in persona.agenda_facts:
            assert fact.cover_line and fact.unlock_hint
            # A cover line must not just repeat the secret.
            assert fact.cover_line.lower() not in fact.fact.lower()


def test_persona_is_read_only():
    persona = next(iter(load_personas().values()))
    with pytest.raises(dataclasses.FrozenInstanceError):
        persona.name = "Someone Else"


def test_missing_field_fails_loudly(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: x\nname: X\nrole: CFO\nagenda_facts:\n"
                   "  - {id: f1, fact: s, cover_line: c, unlock_hint: h, unlock_keywords: [k], leak_phrases: [s]}\n")
    with pytest.raises(PersonaError, match="voice"):
        load_persona(bad)


def test_fact_missing_cover_line_fails(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("id: x\nname: X\nrole: CFO\nvoice: v\nagenda_facts:\n"
                   "  - {id: f1, fact: s, unlock_hint: h}\n")
    with pytest.raises(PersonaError, match="cover_line"):
        load_persona(bad)


def test_duplicate_persona_ids_rejected(tmp_path):
    body = ("id: same\nname: X\nrole: CFO\nvoice: v\nagenda_facts:\n"
            "  - {id: f1, fact: s, cover_line: c, unlock_hint: h, unlock_keywords: [k], leak_phrases: [s]}\n")
    (tmp_path / "a.yaml").write_text(body)
    (tmp_path / "b.yaml").write_text(body)
    with pytest.raises(PersonaError, match="duplicate persona id"):
        load_personas(tmp_path)


def test_scenario_loads():
    scenario = load_scenario()
    assert scenario.product == "Ledgerline"
    assert scenario.buyer_company == "Northbeam Freight"


# ---- leak phrases ----------------------------------------------------------
def _one_fact(tmp_path, fact_yaml: str):
    path = tmp_path / "p.yaml"
    path.write_text("id: x\nname: X\nrole: CFO\nvoice: v\nagenda_facts:\n" + fact_yaml)
    return path


def test_every_real_fact_has_leak_phrases_that_name_it():
    for persona in load_personas().values():
        for fact in persona.agenda_facts:
            assert fact.leak_phrases


def test_missing_leak_phrases_fails(tmp_path):
    path = _one_fact(tmp_path, "  - {id: f1, fact: Budget frozen, cover_line: c, unlock_hint: h, "
                               "unlock_keywords: [k]}\n")
    with pytest.raises(PersonaError, match="leak_phrases"):
        load_persona(path)


def test_leak_phrase_must_appear_in_its_fact(tmp_path):
    path = _one_fact(tmp_path, "  - {id: f1, fact: Budget frozen, cover_line: c, "
                               "unlock_hint: h, unlock_keywords: [k], leak_phrases: [competitor]}\n")
    with pytest.raises(PersonaError, match="none of its own"):
        load_persona(path)


def test_leak_phrase_in_a_cover_line_is_rejected(tmp_path):
    # If the safe cover line contained a leak phrase, saying it would be flagged.
    path = _one_fact(tmp_path, "  - {id: f1, fact: Budget frozen until Q3, "
                               "cover_line: Budget is frozen for now, unlock_hint: h, "
                               "unlock_keywords: [k], leak_phrases: [frozen]}\n")
    with pytest.raises(PersonaError, match="cover line"):
        load_persona(path)


def test_missing_unlock_keywords_fails(tmp_path):
    path = _one_fact(tmp_path, "  - {id: f1, fact: Budget frozen, cover_line: c, "
                               "unlock_hint: h, leak_phrases: [frozen]}\n")
    with pytest.raises(PersonaError, match="unlock_keywords"):
        load_persona(path)


def test_a_fact_that_carries_another_facts_leak_phrase_is_rejected(tmp_path):
    # Facts unlock in any order: earning f2 first would make the buyer say "Tallyforge".
    path = _one_fact(tmp_path,
                     "  - {id: f1, fact: Piloting Tallyforge, cover_line: c, unlock_hint: h, "
                     "unlock_keywords: [k], leak_phrases: [Tallyforge]}\n"
                     "  - {id: f2, fact: Unhappy with Tallyforge, cover_line: c, unlock_hint: h, "
                     "unlock_keywords: [k], leak_phrases: [unhappy]}\n")
    with pytest.raises(PersonaError, match="text of fact 'f2'"):
        load_persona(path)
