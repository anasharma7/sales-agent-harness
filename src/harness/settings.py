"""Run settings that can change without code edits.

The judge model (scorer, reveal gate, leak check) is a setting because it may
need to change (gemini-3.8-flash was overloaded on Nov 30; gemini-3.6-flash is
the agreed fallback). Set HARNESS_JUDGE_MODEL in the environment or in .env.

Read it ONCE at the start of a suite and pass that value down. The store also
refuses to mix judge models inside one suite, so a mid-suite switch can't slip in.
"""

import os

from harness.env import load_dotenv
from harness.llm import DEFAULT_JUDGE_MODEL
from harness.pricing import PRICES

JUDGE_MODEL_ENV = "HARNESS_JUDGE_MODEL"


class SettingsError(ValueError):
    pass


def judge_model() -> str:
    """The configured judge model; must be in the price table, so cost is never unknown."""
    load_dotenv()
    model = os.environ.get(JUDGE_MODEL_ENV, "").strip() or DEFAULT_JUDGE_MODEL
    if model not in PRICES:
        raise SettingsError(f"{JUDGE_MODEL_ENV}={model!r} has no price in pricing.py; "
                            f"priced models: {sorted(PRICES)}")
    return model
