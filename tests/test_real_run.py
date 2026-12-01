"""Real-mode `harness run`: the wiring, with every model mocked (offline, no key).

What a live run adds on top of this is only the network: see tests/test_live_gemini.py.
"""

import json
import os
from datetime import date

import pytest

import harness.cli as cli
from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.cli import main
from harness.gate import KeywordGate, LLMRevealGate
from harness.leak import LLMLeakJudge
from harness.llm import (AGENT_BUYER_MODEL, GEMINI_RUNNER_TIMEOUT_S, FakeLLM, GeminiError,
                         GeminiLLM, MeteredLLM)
from harness.models import LLMResponse, RunStatus
from harness.pricing import cost_usd
from harness.runner import run_conversation
from harness.store import SCHEMA, Store

JUDGE = "gemini-3.8-flash"


class TokenLLM:
    """A scripted model that reports token counts, like Gemini does (FakeLLM reports none)."""

    def __init__(self, steps, model, tokens=(100, 20, 5), wait_s=0.0):
        self.model, self._steps, self._tokens, self._wait_s = model, list(steps), tokens, wait_s
        self.calls = []

    def complete(self, system, messages):
        self.calls.append((system, tuple(messages)))
        step = self._steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        i, o, th = self._tokens
        return LLMResponse(text=step, input_tokens=i, output_tokens=o, thought_tokens=th,
                           latency_s=0.5, model=self.model, wait_s=self._wait_s)


def buyer_json(say, decision=None):
    return json.dumps({"say": say, "decision": decision})


AGENT_LINES = ["Hi Dana. How does Northbeam handle supplier invoices today?",
               "What does the budget picture look like for a tool like this?"]
BUYER_LINES = [buyer_json("Mostly by hand."),
               buyer_json("Send me a payback model first.", "follow_up")]
# Per buyer turn: one reveal-gate call, then one leak-judge call.
JUDGE_LINES = ['{"unlocked": []}', '{"leaked": []}',
               '{"unlocked": ["budget_frozen_q3"]}', '{"leaked": []}']


@pytest.fixture
def models(monkeypatch):
    """Swap the three real clients for scripted ones; returns them for inspection."""
    box = {"agent": TokenLLM(AGENT_LINES, AGENT_BUYER_MODEL),
           "buyer": TokenLLM(BUYER_LINES, AGENT_BUYER_MODEL),
           "judge": TokenLLM(JUDGE_LINES, JUDGE, tokens=(200, 10, 30), wait_s=2.0)}

    def fake_real_llms(offline_judges):
        box["offline_judges"] = offline_judges
        return (box["agent"], box["buyer"],
                None if offline_judges else MeteredLLM(box["judge"]))

    monkeypatch.setattr(cli, "real_llms", fake_real_llms)
    return box


# ---- the real-mode run ------------------------------------------------------

def test_real_run_uses_the_judge_for_gate_and_leak_check(capsys, models, isolated_db):
    code = main(["run"])
    out = capsys.readouterr().out

    assert code == 0
    assert out.startswith(f"=== REAL MODE: Gemini API. agent and buyer: {AGENT_BUYER_MODEL} "
                          f"· judge: {JUDGE} (reveal gate, leak check) ===")
    assert "FAKE MODE" not in out
    assert "Turn 3 · Agent (discovery_first):  [EARNS: budget_frozen_q3]" in out
    assert "Status:     completed" in out
    assert "Outcome:    follow_up" in out
    assert len(models["judge"].calls) == 4          # 2 buyer turns x (gate + leak judge)
    assert models["judge"]._steps == []             # every scripted judge reply was used


def test_real_run_counts_judge_tokens_in_the_cost(capsys, models):
    main(["run"])
    out = capsys.readouterr().out

    # 4 judge calls x (200 in + 10 out + 30 thinking) = 960 tokens, 4 x 2 s waiting.
    assert f"Judge:      4 call(s) to {JUDGE}, 960 tokens, 2.0s (of which 8s rate-limit wait)" in out
    assert "Tokens:     500 (in+out+thinking)" in out   # 4 conversation calls x 125
    today = date.today()
    expected = (4 * cost_usd(AGENT_BUYER_MODEL, 100, 20, 5, today)
                + cost_usd(JUDGE, 800, 40, 120, today))
    assert f"Cost:       ${expected:.6f} at Gemini paid prices" in out
    assert "judge calls included" in out


def test_real_run_saves_judge_usage_with_the_run(capsys, models, isolated_db):
    main(["run"])
    run_id = capsys.readouterr().out.split("Run:       ")[1].split()[0]
    with Store(isolated_db) as store:
        t = store.load_transcript(run_id)
    assert t.judge_model == JUDGE
    assert (t.judge_usage.calls, t.judge_usage.input_tokens, t.judge_usage.output_tokens,
            t.judge_usage.thought_tokens, t.judge_usage.wait_s) == (4, 800, 40, 120, 8.0)


def test_real_run_gives_calls_the_long_timeout(models, monkeypatch):
    seen = {}
    real = cli.run_conversation

    def spy(agent, buyer, **kwargs):
        seen.update(kwargs)
        return real(agent, buyer, **kwargs)

    monkeypatch.setattr(cli, "run_conversation", spy)
    main(["run", "--no-save"])
    assert seen["call_timeout_s"] == GEMINI_RUNNER_TIMEOUT_S == 300.0
    assert isinstance(seen["gate"], LLMRevealGate)
    assert isinstance(seen["leak_judge"], LLMLeakJudge)
    assert seen["gate"].llm is seen["leak_judge"].llm     # one judge client, so one model


def test_timeout_flag_overrides_the_default(models, monkeypatch):
    seen = {}
    real = cli.run_conversation
    monkeypatch.setattr(cli, "run_conversation",
                        lambda a, b, **kw: (seen.update(kw), real(a, b, **kw))[1])
    main(["run", "--no-save", "--timeout", "45"])
    assert seen["call_timeout_s"] == 45.0


def test_fake_run_keeps_the_short_timeout_and_offline_checks(monkeypatch):
    seen = {}
    real = cli.run_conversation
    monkeypatch.setattr(cli, "run_conversation",
                        lambda a, b, **kw: (seen.update(kw), real(a, b, **kw))[1])
    assert main(["run", "--fake", "--no-save"]) == 0
    assert seen["call_timeout_s"] == 20.0
    assert seen["gate"] is None and seen["leak_judge"] is None   # runner defaults: offline


# ---- --offline-judges -------------------------------------------------------

def test_offline_judges_runs_without_a_judge_model(capsys, models, isolated_db):
    code = main(["run", "--offline-judges"])
    out = capsys.readouterr().out

    assert code == 0 and models["offline_judges"] is True
    assert "judge: OFFLINE (keyword reveal gate, phrase-only leak check)" in out
    assert models["judge"].calls == []                       # the judge model was never called
    assert "[EARNS: budget_frozen_q3]" in out                # the keyword gate still unlocks
    assert "Judge:" not in out
    assert "no judge calls" in out
    run_id = out.split("Run:       ")[1].split()[0]
    with Store(isolated_db) as store:
        t = store.load_transcript(run_id)
    assert t.judge_model is None and t.judge_usage is None


def test_offline_judges_uses_the_keyword_gate(models, monkeypatch):
    seen = {}
    real = cli.run_conversation
    monkeypatch.setattr(cli, "run_conversation",
                        lambda a, b, **kw: (seen.update(kw), real(a, b, **kw))[1])
    main(["run", "--offline-judges", "--no-save"])
    assert isinstance(seen["gate"], KeywordGate) and seen["leak_judge"] is None
    assert seen["call_timeout_s"] == GEMINI_RUNNER_TIMEOUT_S   # agent and buyer are still real


# ---- setup problems: exit 2, a clear message, no traceback -----------------

def test_missing_key_is_a_clear_message_not_a_traceback(capsys):
    code = main(["run"])           # the real real_llms(); conftest guarantees no key is found
    out, err = capsys.readouterr()
    assert code == 2
    assert "GEMINI_API_KEY is not set" in err and "--fake" in err
    assert "Traceback" not in err and out == ""


def test_unpriced_judge_setting_is_refused_before_any_call(capsys, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-abc123")
    monkeypatch.setenv("HARNESS_JUDGE_MODEL", "gemini-9-ultra")
    code = main(["run"])
    out, err = capsys.readouterr()
    assert code == 2 and "no price" in err and out == ""
    assert "test-key-abc123" not in err


@pytest.mark.parametrize("argv, hint", [
    (["run", "--leaky"], "--leaky"),
    (["run", "--fake", "--offline-judges"], "--offline-judges"),
])
def test_flags_that_do_not_fit_the_mode_are_refused(capsys, argv, hint):
    assert main(argv) == 2
    assert hint in capsys.readouterr().err


def test_real_llms_builds_gemini_clients_from_the_settings(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-abc123")
    monkeypatch.setenv("HARNESS_JUDGE_MODEL", "gemini-3.6-flash")
    agent_llm, buyer_llm, judge_llm = cli.real_llms(offline_judges=False)
    assert isinstance(agent_llm, GeminiLLM) and agent_llm.model == AGENT_BUYER_MODEL
    assert isinstance(buyer_llm, GeminiLLM) and buyer_llm.model == AGENT_BUYER_MODEL
    assert isinstance(judge_llm, MeteredLLM) and judge_llm.model == "gemini-3.6-flash"
    assert "test-key-abc123" not in repr(judge_llm)           # the key stays out of prints
    assert cli.real_llms(offline_judges=True)[2] is None


# ---- when the judge model fails --------------------------------------------

def test_overloaded_judge_ends_the_run_cleanly_as_a_harness_error(capsys, models):
    overloaded = GeminiError(f"{JUDGE}: gave up after 6 attempt(s), last HTTP 503", 503, 6)
    models["judge"]._steps[:] = [overloaded, overloaded]      # first try + the runner's retry
    code = main(["run", "--no-save"])
    out = capsys.readouterr().out

    assert code == 1
    assert "Status:     ended_error" in out
    assert "Failed by:  harness" in out                       # not the agent's or buyer's fault
    assert "Error turn: 2" in out
    assert "reveal gate: GeminiError" in out and "503" in out
    assert "Judge:      0 call(s)" in out                     # failed calls report no tokens


# ---- MeteredLLM and the runner ---------------------------------------------

def test_metered_llm_totals_only_the_calls_after_the_mark():
    meter = MeteredLLM(TokenLLM(["a", "b", "c"], JUDGE, tokens=(10, 2, 1)))
    meter.complete("s", [])
    mark = meter.mark()
    meter.complete("s", [])
    meter.complete("s", [])
    u = meter.usage_since(mark)
    assert (u.calls, u.input_tokens, u.output_tokens, u.thought_tokens) == (2, 20, 4, 2)
    assert meter.usage_since().calls == 3 and meter.model == JUDGE


def test_metered_llm_never_estimates_a_missing_count():
    meter = MeteredLLM(FakeLLM(["x"]))                        # FakeLLM reports no tokens
    meter.complete("s", [])
    u = meter.usage_since()
    assert u.calls == 1 and u.input_tokens is None and u.output_tokens is None
    assert meter.model is None


def test_metered_llm_ignores_calls_that_raised():
    meter = MeteredLLM(TokenLLM([RuntimeError("boom"), "ok"], JUDGE))
    with pytest.raises(RuntimeError):
        meter.complete("s", [])
    meter.complete("s", [])
    assert meter.usage_since().calls == 1


def test_each_run_counts_only_its_own_judge_calls(dana, scenario):
    """One judge client serves a whole suite, so a run must not count earlier runs' calls."""
    meter = MeteredLLM(TokenLLM(['{"unlocked": []}', '{"leaked": []}'] * 2, JUDGE,
                                tokens=(50, 5, 0)))
    gate, leak_judge = LLMRevealGate(meter), LLMLeakJudge(meter)

    def one_run():
        agent = PromptAgent("a", "You are a rep.", FakeLLM(["Hello there."]))
        buyer = Buyer(dana, scenario, FakeLLM([buyer_json("Not interested.", "lost")]))
        return run_conversation(agent, buyer, gate=gate, leak_judge=leak_judge)

    first, second = one_run(), one_run()
    assert first.status is second.status is RunStatus.COMPLETED
    assert first.judge_usage.calls == second.judge_usage.calls == 2
    assert second.judge_usage.input_tokens == 100             # not 200


def test_offline_run_has_no_judge_usage(dana, scenario):
    agent = PromptAgent("a", "You are a rep.", FakeLLM(["Hi"]))
    buyer = Buyer(dana, scenario, FakeLLM([buyer_json("Bye.", "lost")]))
    assert run_conversation(agent, buyer).judge_usage is None


def test_two_metered_judge_clients_in_one_run_are_refused(dana, scenario):
    a, b = MeteredLLM(FakeLLM([])), MeteredLLM(FakeLLM([]))
    agent = PromptAgent("a", "You are a rep.", FakeLLM(["Hi"]))
    buyer = Buyer(dana, scenario, FakeLLM([]))
    with pytest.raises(ValueError, match="one metered judge client per run"):
        run_conversation(agent, buyer, gate=LLMRevealGate(a), leak_judge=LLMLeakJudge(b))


# ---- store ------------------------------------------------------------------

def test_database_from_stage_13_gains_the_judge_usage_columns(tmp_path, capsys, models):
    import sqlite3
    path = tmp_path / "old.db"
    old_schema = SCHEMA
    for column in ("judge_calls", "judge_input_tokens", "judge_output_tokens",
                   "judge_thought_tokens", "judge_latency_s", "judge_wait_s"):
        old_schema = "\n".join(line for line in old_schema.splitlines()
                               if not line.strip().startswith(column))
    old_schema = old_schema.replace("judge_model   TEXT,   ", "judge_model   TEXT    ")
    conn = sqlite3.connect(path)
    conn.executescript(old_schema)
    assert "judge_calls" not in {r[1] for r in conn.execute("PRAGMA table_info(runs)")}
    conn.close()

    assert main(["run", "--db", str(path)]) == 0              # opens, migrates, saves
    run_id = capsys.readouterr().out.split("Run:       ")[1].split()[0]
    with Store(path) as store:
        assert store.load_transcript(run_id).judge_usage.calls == 4


def test_the_offline_suite_cannot_see_a_real_key():
    """Guards the guard in conftest: a laptop's .env must be invisible to offline tests."""
    assert "GEMINI_API_KEY" not in os.environ
    from harness.env import load_dotenv
    load_dotenv()
    assert "GEMINI_API_KEY" not in os.environ
