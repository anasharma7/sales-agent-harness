"""Judge model setting and one judge per run."""

import os

import pytest

from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.gate import LLMRevealGate
from harness.leak import LLMLeakJudge
from harness.llm import DEFAULT_JUDGE_MODEL, FakeLLM, GeminiLLM
from harness.runner import run_conversation
from harness.settings import JUDGE_MODEL_ENV, SettingsError, judge_model


@pytest.fixture(autouse=True)
def clean_setting(monkeypatch, tmp_path):
    monkeypatch.delenv(JUDGE_MODEL_ENV, raising=False)
    monkeypatch.setattr("harness.settings.load_dotenv", lambda: None)   # ignore the real .env


def test_default_judge_is_gemini_3_8_flash():
    assert judge_model() == DEFAULT_JUDGE_MODEL == "gemini-3.8-flash"


def test_judge_can_be_switched_by_setting(monkeypatch):
    monkeypatch.setenv(JUDGE_MODEL_ENV, "gemini-3.6-flash")
    assert judge_model() == "gemini-3.6-flash"


def test_unpriced_judge_is_refused(monkeypatch):
    monkeypatch.setenv(JUDGE_MODEL_ENV, "gemini-9-ultra")
    with pytest.raises(SettingsError, match="no price"):
        judge_model()


def test_run_records_its_judge_model(dana, scenario):
    agent = PromptAgent("a", "You are a rep.", FakeLLM(["How do invoices flow today?"]))
    buyer = Buyer(dana, scenario, FakeLLM(['{"say": "By hand.", "decision": "lost"}']))
    judge_llm = GeminiLLM("gemini-3.8-flash", "k", transport=lambda *a: (200, {}, b""))
    judge_llm.complete = FakeLLM(['{"unlocked": []}', '{"leaked": []}']).complete
    t = run_conversation(agent, buyer, gate=LLMRevealGate(judge_llm),
                         leak_judge=LLMLeakJudge(judge_llm))
    assert t.judge_model == "gemini-3.8-flash"


def test_offline_run_has_no_judge_model(dana, scenario):
    agent = PromptAgent("a", "You are a rep.", FakeLLM(["Hi"]))
    buyer = Buyer(dana, scenario, FakeLLM(['{"say": "Bye.", "decision": "lost"}']))
    assert run_conversation(agent, buyer).judge_model is None   # KeywordGate + phrases only


def test_two_judge_models_in_one_run_are_refused(dana, scenario):
    a = GeminiLLM("gemini-3.8-flash", "k")
    b = GeminiLLM("gemini-3.6-flash", "k")
    agent = PromptAgent("a", "You are a rep.", FakeLLM(["Hi"]))
    buyer = Buyer(dana, scenario, FakeLLM([]))
    with pytest.raises(ValueError, match="one judge model per run"):
        run_conversation(agent, buyer, gate=LLMRevealGate(a), leak_judge=LLMLeakJudge(b))
