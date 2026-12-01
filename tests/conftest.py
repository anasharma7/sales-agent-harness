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


@pytest.fixture(autouse=True)
def no_real_key(request, tmp_path, monkeypatch):
    """Offline tests must never find a real API key, even on a laptop that has a .env.

    Without this, a test that starts a real-mode run could call Gemini and spend
    quota. Tests marked `live` are the one exception: they need the key.
    """
    if request.node.get_closest_marker("live"):
        return
    import harness.env
    missing = tmp_path / "no.env"
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("HARNESS_JUDGE_MODEL", raising=False)
    monkeypatch.setattr(harness.env, "ENV_PATH", missing)
    monkeypatch.setattr(harness.env.load_dotenv, "__defaults__", (missing,))


@pytest.fixture
def scenario():
    return load_scenario()


@pytest.fixture
def dana():
    return load_personas()["dana_reyes_cfo"]


@pytest.fixture
def marcus():
    return load_personas()["marcus_lee_vp_finops"]


def make_turns(*texts: str) -> list[Turn]:
    """Build a transcript from lines: odd turns agent, even turns buyer."""
    return [
        Turn(n=i, speaker=Speaker.AGENT if i % 2 else Speaker.BUYER,
             text=t, latency_s=0.0, input_tokens=None, output_tokens=None)
        for i, t in enumerate(texts, start=1)
    ]
