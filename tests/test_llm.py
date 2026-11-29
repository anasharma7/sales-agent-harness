import pytest

from harness.llm import Delay, FakeLLM, FakeScriptExhausted, LLMClient
from harness.models import Message, Outcome, RunStatus


def test_fake_llm_counts_as_an_llm_client():
    assert isinstance(FakeLLM([]), LLMClient)


def test_replies_in_order():
    llm = FakeLLM(["first", "second"])
    assert llm.complete("sys", []).text == "first"
    assert llm.complete("sys", []).text == "second"
    assert llm.remaining == 0


def test_records_what_it_was_asked():
    llm = FakeLLM(["ok"])
    history = [Message("user", "hello")]
    llm.complete("you are a buyer", history)
    assert llm.calls[0].system == "you are a buyer"
    assert llm.calls[0].messages == (Message("user", "hello"),)


def test_raises_scripted_exception_then_continues():
    llm = FakeLLM([ConnectionError("network down"), "recovered"])
    with pytest.raises(ConnectionError, match="network down"):
        llm.complete("sys", [])
    assert llm.complete("sys", []).text == "recovered"


def test_delay_waits_then_replies():
    response = FakeLLM([Delay(0.05, "slow")]).complete("sys", [])
    assert response.text == "slow"
    assert response.latency_s >= 0.05


def test_running_out_of_script_is_a_clear_error():
    llm = FakeLLM(["only one"], name="buyer-fake")
    llm.complete("sys", [])
    with pytest.raises(FakeScriptExhausted, match="buyer-fake"):
        llm.complete("sys", [])


def test_fake_reports_no_invented_tokens():
    response = FakeLLM(["x"]).complete("sys", [])
    assert response.input_tokens is None and response.output_tokens is None


def test_enums_serialize_as_plain_strings():
    # StrEnum values print and compare as strings: handy for JSON and SQLite later.
    assert RunStatus.ENDED_ERROR == "ended_error"
    assert Outcome("meeting_booked") is Outcome.MEETING_BOOKED
