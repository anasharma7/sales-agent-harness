"""Load buyer personas and the shared scenario from YAML.

One persona file = one buyer. The prompt, transcript and report all read
name/role/voice from the same Persona object, so a buyer's identity can't drift.
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

from harness.textmatch import contains_phrase

# Repo root = two levels up from src/harness/. Works for the local (editable) install.
REPO_ROOT = Path(__file__).resolve().parents[2]
PERSONAS_DIR = REPO_ROOT / "personas"
SCENARIO_PATH = REPO_ROOT / "scenario.yaml"


class PersonaError(ValueError):
    """A persona or scenario file is missing data or is inconsistent."""


@dataclass(frozen=True)
class AgendaFact:
    id: str
    fact: str          # the secret; never in the buyer prompt until the gate unlocks it
    cover_line: str    # what the buyer says while the fact is locked
    unlock_hint: str   # what the agent must ask about to earn it (read by the LLM gate)
    unlock_keywords: tuple[str, ...]  # offline gate: a question naming one of these earns the fact
    leak_phrases: tuple[str, ...]  # words that give the fact away; a locked fact spoken = leak
    behavior: str = ""  # how the buyer ACTS because of the fact, locked or not; no secret detail


@dataclass(frozen=True)
class Persona:
    id: str
    name: str
    role: str
    voice: str
    agenda_facts: tuple[AgendaFact, ...]
    # Fact ids the agent must have earned before this buyer will agree to a meeting.
    meeting_requires: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        """How the buyer is shown everywhere: 'Dana Reyes (CFO)'."""
        return f"{self.name} ({self.role})"


@dataclass(frozen=True)
class Scenario:
    product: str
    product_pitch: str
    buyer_company: str
    buyer_company_description: str
    product_facts: tuple[str, ...] = ()   # the only claims an agent may make about the product


def _require_text(data: dict, key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PersonaError(f"{where}: missing or empty field '{key}'")
    return value.strip()


def _require_phrases(data: dict, key: str, where: str) -> tuple[str, ...]:
    value = data.get(key)
    if (not isinstance(value, list) or not value
            or not all(isinstance(x, str) and x.strip() for x in value)):
        raise PersonaError(f"{where}: '{key}' must be a non-empty list of text")
    return tuple(x.strip() for x in value)


def _check_leak_phrases(facts: list[AgendaFact], where: str) -> None:
    """Leak phrases must describe their fact and must never fire on a safe cover line.

    Otherwise the leak check would miss the fact, or flag a buyer for saying
    exactly what it was told to say.
    """
    for fact in facts:
        if not any(contains_phrase(fact.fact, ph) for ph in fact.leak_phrases):
            raise PersonaError(
                f"{where}: fact '{fact.id}' contains none of its own leak_phrases")
        for other in facts:
            for ph in fact.leak_phrases:
                if contains_phrase(other.cover_line, ph):
                    raise PersonaError(
                        f"{where}: leak phrase '{ph}' of fact '{fact.id}' appears in "
                        f"the cover line of '{other.id}'")
                # The behavior line is always in the buyer's prompt, so it must not
                # carry the secret either.
                if contains_phrase(other.behavior, ph):
                    raise PersonaError(
                        f"{where}: leak phrase '{ph}' of fact '{fact.id}' appears in "
                        f"the behavior of '{other.id}'")
                # Facts unlock in any order. If one fact's text carries another's leak
                # phrase, earning the first makes the buyer leak the second (seen Dec 1).
                if other is not fact and contains_phrase(other.fact, ph):
                    raise PersonaError(
                        f"{where}: leak phrase '{ph}' of fact '{fact.id}' appears in "
                        f"the text of fact '{other.id}'; reword it so each fact stands alone")


def _read_yaml(path: Path) -> dict:
    # safe_load builds only plain data (dicts, lists, strings), never Python objects.
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise PersonaError(f"{path.name}: expected a mapping at the top level")
    return data


def load_persona(path: Path) -> Persona:
    data = _read_yaml(path)
    where = path.name
    raw_facts = data.get("agenda_facts")
    if not isinstance(raw_facts, list) or not raw_facts:
        raise PersonaError(f"{where}: needs at least one agenda fact")

    facts = []
    for i, raw in enumerate(raw_facts):
        if not isinstance(raw, dict):
            raise PersonaError(f"{where}: agenda fact #{i + 1} must be a mapping")
        fact_where = f"{where} fact #{i + 1}"
        facts.append(AgendaFact(
            id=_require_text(raw, "id", fact_where),
            fact=_require_text(raw, "fact", fact_where),
            cover_line=_require_text(raw, "cover_line", fact_where),
            behavior=str(raw.get("behavior") or "").strip(),
            unlock_hint=_require_text(raw, "unlock_hint", fact_where),
            unlock_keywords=_require_phrases(raw, "unlock_keywords", fact_where),
            leak_phrases=_require_phrases(raw, "leak_phrases", fact_where),
        ))

    fact_ids = [f.id for f in facts]
    if len(fact_ids) != len(set(fact_ids)):
        raise PersonaError(f"{where}: duplicate agenda fact ids {fact_ids}")
    _check_leak_phrases(facts, where)

    requires = data.get("meeting_requires") or []
    if not isinstance(requires, list) or any(r not in fact_ids for r in requires):
        raise PersonaError(f"{where}: meeting_requires must list this buyer's fact ids, "
                           f"got {requires!r}")

    return Persona(
        id=_require_text(data, "id", where),
        name=_require_text(data, "name", where),
        role=_require_text(data, "role", where),
        voice=_require_text(data, "voice", where),
        agenda_facts=tuple(facts),
        meeting_requires=tuple(requires),
    )


def load_personas(directory: Path = PERSONAS_DIR) -> dict[str, Persona]:
    """Load every *.yaml in the folder, keyed by persona id, in filename order."""
    personas: dict[str, Persona] = {}
    for path in sorted(directory.glob("*.yaml")):
        persona = load_persona(path)
        if persona.id in personas:
            raise PersonaError(f"{path.name}: duplicate persona id '{persona.id}'")
        personas[persona.id] = persona
    if not personas:
        raise PersonaError(f"no persona files found in {directory}")
    return personas


def load_scenario(path: Path = SCENARIO_PATH) -> Scenario:
    data = _read_yaml(path)
    where = path.name
    return Scenario(
        product=_require_text(data, "product", where),
        product_pitch=_require_text(data, "product_pitch", where),
        buyer_company=_require_text(data, "buyer_company", where),
        buyer_company_description=_require_text(data, "buyer_company_description", where),
        product_facts=_require_phrases(data, "product_facts", where),
    )
