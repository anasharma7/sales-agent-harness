"""Shared test helpers."""

import pytest

from harness.models import Speaker, Turn
from harness.personas import load_personas, load_scenario


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    """Every test gets its own database file, so tests never touch data/harness.db."""
    path = tmp_path / "harness.db"
    monkeypatch.setenv("HARNESS_DB", str(path))
    return path


@pytest.fixture
def scenario():
    return load_scenario()


@pytest.fixture
def dana():
    return load_personas()["dana_reyes_cfo"]


def make_turns(*texts: str) -> list[Turn]:
    """Build a transcript from lines: odd turns agent, even turns buyer."""
    return [
        Turn(n=i, speaker=Speaker.AGENT if i % 2 else Speaker.BUYER,
             text=t, latency_s=0.0, input_tokens=None, output_tokens=None)
        for i, t in enumerate(texts, start=1)
    ]
