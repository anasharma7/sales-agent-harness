"""Opt-in live check against the real Gemini API: `uv run pytest -m live`.

Skipped by the normal suite (pyproject addopts). Uses free-tier quota: one tiny
call per model. Rate-limit waits can be long, so the 5 s test limit is lifted.
"""

import pytest

from harness.llm import AGENT_BUYER_MODEL, GeminiLLM
from harness.models import Message
from harness.pricing import PRICES_RETRIEVED, cost_usd
from harness.settings import judge_model

pytestmark = [pytest.mark.live, pytest.mark.timeout(320)]


@pytest.mark.parametrize("model", [AGENT_BUYER_MODEL, judge_model()])
def test_real_call_returns_text_and_real_token_counts(model):
    llm = GeminiLLM.from_env(model)
    r = llm.complete('Reply with JSON only: {"ok": true}',
                     [Message("user", "Are you there?")])

    assert '"ok"' in r.text
    assert r.model == model
    assert isinstance(r.input_tokens, int) and r.input_tokens > 0
    assert isinstance(r.output_tokens, int) and r.output_tokens > 0
    assert isinstance(r.thought_tokens, int) and r.thought_tokens >= 0
    assert cost_usd(r.model, r.input_tokens, r.output_tokens, r.thought_tokens,
                    PRICES_RETRIEVED) is not None
    print(f"\n{model}: in={r.input_tokens} out={r.output_tokens} "
          f"thinking={r.thought_tokens} latency={r.latency_s:.2f}s waited={r.wait_s:.0f}s")
