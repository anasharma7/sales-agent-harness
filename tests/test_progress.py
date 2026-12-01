"""Progress events: what a run reports while it's still going. All offline.

A progress event holds ids, counts and timings only, never a line of the
conversation, so it's safe to print and (later) to log.
"""

import dataclasses
import json

import pytest

import harness.cli as cli
from harness.agents import PromptAgent
from harness.buyer import Buyer
from harness.cli import format_progress, main
from harness.gate import LLMRevealGate
from harness.leak import LLMLeakJudge
from harness.llm import AGENT_BUYER_MODEL, FakeLLM, MeteredLLM
from harness.models import (ErrorKind, LLMResponse, Outcome, Phase, Progress, RunStatus, Step)
from harness.runner import run_conversation

JUDGE = "gemini-3.8-flash"
S, D, F = Phase.START, Phase.DONE, Phase.FAILED


class TokenLLM:
    """A scripted model that reports token counts, like Gemini does."""

    def __init__(self, steps, model, tokens=(100, 20, 5), wait_s=0.0):
        self.model, self._steps, self._tokens, self._wait_s = model, list(steps), tokens, wait_s

    def complete(self, system, messages):
        step = self._steps.pop(0)
        if isinstance(step, BaseException):
            raise step
        i, o, th = self._tokens
        return LLMResponse(text=step, input_tokens=i, output_tokens=o, thought_tokens=th,
                           latency_s=0.5, model=self.model, wait_s=self._wait_s)


def say(text, decision=None):
    return json.dumps({"say": text, "decision": decision})


AGENT_LINES = ["Hi Dana. How does Northbeam handle supplier invoices today?",
               "What does the budget picture look like for a tool like this?"]
BUYER_SAYS = ["Mostly by hand.", "Send me a payback model first."]
BUYER_LINES = [say(BUYER_SAYS[0]), say(BUYER_SAYS[1], "follow_up")]
JUDGE_LINES = ['{"unlocked": []}', '{"leaked": []}',
               '{"unlocked": ["budget_frozen_q3"]}', '{"leaked": []}']


def build(dana, scenario, agent_script=AGENT_LINES, buyer_script=BUYER_LINES):
    agent = PromptAgent("test_agent", "You are a sales rep.", FakeLLM(agent_script, "agent"))
    return agent, Buyer(dana, scenario, FakeLLM(buyer_script, "buyer"))


def shape(events):
    return [(e.turn, e.step, e.phase) for e in events]


# ---- the runner reports each call -------------------------------------------

def test_every_model_call_reports_a_start_and_an_end(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario)
    t = run_conversation(agent, buyer, on_event=events.append)

    assert t.status is RunStatus.COMPLETED
    assert shape(events) == [
        (1, Step.AGENT, S), (1, Step.AGENT, D),
        (2, Step.GATE, S), (2, Step.GATE, D), (2, Step.BUYER, S), (2, Step.BUYER, D),
        (3, Step.AGENT, S), (3, Step.AGENT, D),
        (4, Step.GATE, S), (4, Step.GATE, D), (4, Step.BUYER, S), (4, Step.BUYER, D),
    ]
    assert {e.run_id for e in events} == {t.run_id}
    assert all(e.seconds is None for e in events if e.phase is S)
    assert all(e.seconds >= 0 and e.attempts == 1 for e in events if e.phase is D)


def test_events_say_what_was_earned_and_decided(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario)
    run_conversation(agent, buyer, on_event=events.append)

    done = {(e.turn, e.step): e for e in events if e.phase is D}
    assert done[(2, Step.GATE)].earned == ()
    assert done[(4, Step.GATE)].earned == ("budget_frozen_q3",)   # turn 3 asked about budget
    assert done[(2, Step.BUYER)].decision is None
    assert done[(4, Step.BUYER)].decision is Outcome.FOLLOW_UP


def test_no_event_holds_conversation_text(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario)
    t = run_conversation(agent, buyer, on_event=events.append)

    # By construction: Progress has no field for a line.
    assert "text" not in {f.name for f in dataclasses.fields(Progress)}
    # And in practice: no line appears in any event or in what gets printed.
    printed = "".join(format_progress(e) for e in events)
    for turn in t.turns:
        assert turn.text not in printed
        assert all(turn.text not in repr(e) for e in events)


def test_a_failed_call_reports_failed_with_the_error_kind(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario, buyer_script=["not json", "still not json"])
    t = run_conversation(agent, buyer, on_event=events.append)

    assert t.status is RunStatus.ENDED_ERROR
    last = events[-1]
    assert (last.turn, last.step, last.phase) == (2, Step.BUYER, F)
    assert last.error_kind is ErrorKind.BAD_OUTPUT
    assert last.seconds >= 0


def test_a_retry_shows_as_two_attempts(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario, agent_script=[RuntimeError("boom"), *AGENT_LINES])
    run_conversation(agent, buyer, on_event=events.append)

    first_agent_done = next(e for e in events if e.step is Step.AGENT and e.phase is D)
    assert first_agent_done.attempts == 2


def test_a_broken_listener_never_breaks_the_run(dana, scenario):
    def broken(event):
        raise RuntimeError("printer on fire")

    agent, buyer = build(dana, scenario)
    t = run_conversation(agent, buyer, on_event=broken)

    assert t.status is RunStatus.COMPLETED and t.outcome is Outcome.FOLLOW_UP


def test_no_listener_is_the_default(dana, scenario):
    agent, buyer = build(dana, scenario)
    assert run_conversation(agent, buyer).status is RunStatus.COMPLETED


def test_agent_and_buyer_events_carry_real_tokens_and_waits(dana, scenario):
    events = []
    agent = PromptAgent("test_agent", "You are a sales rep.",
                        TokenLLM(AGENT_LINES, AGENT_BUYER_MODEL, wait_s=3.0))
    buyer = Buyer(dana, scenario, TokenLLM(BUYER_LINES, AGENT_BUYER_MODEL))
    run_conversation(agent, buyer, on_event=events.append)

    done = {(e.turn, e.step): e for e in events if e.phase is D}
    assert (done[(1, Step.AGENT)].tokens, done[(1, Step.AGENT)].wait_s) == (125, 3.0)
    assert (done[(2, Step.BUYER)].tokens, done[(2, Step.BUYER)].wait_s) == (125, 0.0)


def test_unreported_tokens_stay_unknown(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario)      # FakeLLM reports no tokens
    run_conversation(agent, buyer, on_event=events.append)

    spoken = [e for e in events if e.phase is D and e.step in (Step.AGENT, Step.BUYER)]
    assert spoken and all(e.tokens is None for e in spoken)


def test_the_keyword_gate_calls_no_model_so_it_reports_zero_tokens(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario)
    run_conversation(agent, buyer, on_event=events.append)

    gates = [e for e in events if e.phase is D and e.step is Step.GATE]
    assert gates and all(e.tokens == 0 for e in gates)


def test_judge_steps_report_the_judge_calls_tokens(dana, scenario):
    events = []
    judge = MeteredLLM(TokenLLM(JUDGE_LINES, JUDGE, tokens=(200, 10, 30), wait_s=2.0))
    agent, buyer = build(dana, scenario)
    run_conversation(agent, buyer, gate=LLMRevealGate(judge), leak_judge=LLMLeakJudge(judge),
                     on_event=events.append)

    assert shape(events)[2:8] == [
        (2, Step.GATE, S), (2, Step.GATE, D), (2, Step.BUYER, S), (2, Step.BUYER, D),
        (2, Step.LEAK_CHECK, S), (2, Step.LEAK_CHECK, D),
    ]
    judged = [e for e in events if e.phase is D and e.step in (Step.GATE, Step.LEAK_CHECK)]
    assert len(judged) == 4
    assert all((e.tokens, e.wait_s) == (240, 2.0) for e in judged)


def test_the_phrase_only_leak_check_makes_no_call_so_reports_nothing(dana, scenario):
    events = []
    agent, buyer = build(dana, scenario)
    run_conversation(agent, buyer, on_event=events.append)

    assert Step.LEAK_CHECK not in {e.step for e in events}


def test_a_leak_is_reported_by_fact_id(dana, scenario):
    events = []
    judge = MeteredLLM(TokenLLM(['{"unlocked": []}', '{"leaked": ["budget_frozen_q3"]}'], JUDGE))
    agent, buyer = build(dana, scenario, buyer_script=[say("No new money until summer.")])
    t = run_conversation(agent, buyer, gate=LLMRevealGate(judge), leak_judge=LLMLeakJudge(judge),
                         on_event=events.append)

    assert t.status is RunStatus.ENDED_LEAK
    assert events[-1].step is Step.LEAK_CHECK and events[-1].leak_fact == "budget_frozen_q3"


# ---- how a line looks -------------------------------------------------------

def event(**kw):
    base = dict(run_id="abc", turn=2, step=Step.GATE, phase=D)
    return Progress(**{**base, **kw})


def test_a_start_line_has_no_newline_so_the_result_lands_on_the_same_line():
    line = format_progress(event(phase=S))
    assert line == "  turn  2 · reveal gate ..."


def test_a_done_line_shows_time_tokens_wait_and_what_happened():
    line = format_progress(event(seconds=20.04, attempts=2, tokens=240, wait_s=12.4,
                                 earned=("budget_frozen_q3",)))
    assert line == (" 20.0s, 240 tokens, waited 12s on rate limits, retried, "
                    "earned budget_frozen_q3\n")


def test_a_done_line_with_unknown_tokens_says_so():
    assert format_progress(event(step=Step.AGENT, seconds=0.5, attempts=1)) == \
        " 0.5s, tokens unknown\n"


def test_a_step_that_called_no_model_says_so():
    assert format_progress(event(seconds=0.0, attempts=1, tokens=0)) == " 0.0s, no model call\n"


def test_a_buyer_decision_and_a_leak_show_on_the_line():
    assert format_progress(event(step=Step.BUYER, seconds=1.0, attempts=1, tokens=125,
                                 decision=Outcome.MEETING_BOOKED)) == \
        " 1.0s, 125 tokens, decision meeting_booked\n"
    assert format_progress(event(step=Step.LEAK_CHECK, seconds=1.0, attempts=1, tokens=50,
                                 leak_fact="budget_frozen_q3")) == \
        " 1.0s, 50 tokens, LEAK budget_frozen_q3\n"


def test_a_failed_line_names_the_error_kind():
    line = format_progress(event(phase=F, seconds=300.0, error_kind=ErrorKind.TIMEOUT))
    assert line == " FAILED (timeout) after 300.0s\n"


# ---- the command line -------------------------------------------------------

@pytest.fixture
def models(monkeypatch):
    def fake_real_llms(offline_judges):
        return (TokenLLM(AGENT_LINES, AGENT_BUYER_MODEL), TokenLLM(BUYER_LINES, AGENT_BUYER_MODEL),
                None if offline_judges else
                MeteredLLM(TokenLLM(JUDGE_LINES, JUDGE, tokens=(200, 10, 30))))
    monkeypatch.setattr(cli, "real_llms", fake_real_llms)


def test_a_real_run_prints_progress_to_stderr_without_conversation_text(capsys, models):
    assert main(["run", "--no-save"]) == 0
    out, err = capsys.readouterr()

    assert "  turn  1 · agent ... " in err
    assert "  turn  2 · reveal gate ... " in err
    assert "  turn  2 · buyer ... " in err
    assert "  turn  2 · leak check ... " in err
    assert "earned budget_frozen_q3" in err
    assert "decision follow_up" in err
    for line in AGENT_LINES + BUYER_SAYS:
        assert line not in err                 # progress never shows what was said
        assert line in out                     # the transcript still prints, on stdout
    assert "turn  1 ·" not in out              # and progress stays out of stdout


def test_quiet_turns_progress_off(capsys, models):
    assert main(["run", "--no-save", "--quiet"]) == 0
    assert "turn  1 ·" not in capsys.readouterr().err


def test_a_fake_run_prints_no_progress(capsys):
    assert main(["run", "--fake", "--no-save"]) == 0
    assert "turn  1 ·" not in capsys.readouterr().err
