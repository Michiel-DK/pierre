"""A model refusal (``stop_reason: refusal``, no text) reaches the user as a fixed message, never as an empty reply.

Scripted client only (a test double). The message is fixed text: it says the request was declined and gives no
reason. Which of the two texts is shown depends on whether any tool ran in the turn, because a tool round may have
written to the shortlist before the refusal.
"""
from __future__ import annotations

import json

from pierre.agent.loop import LoopConfig
from pierre.agent.repair import AgentSession
from pierre.agent.trace import TraceWriter

from tests.unit._fake_claude import CountingDispatcher, FakeClient, message, text, tool_use

TOOLS = [{"name": "echo", "description": "d", "input_schema": {"type": "object", "properties": {}}}]
CFG = LoopConfig(system="sys", tools=TOOLS)


class Audit:
    """An audit_fn double that counts its calls and flags every claim as fabricated."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, answer, calls, results):
        self.calls += 1
        claims = [{"claim_text": "c", "claim_type": "other", "verdict": "fabricated", "evidence": None}]
        return {"verified": 0, "fabricated": 1, "unverifiable": 0, "claims": claims, "error": None}


def _session(responses, audit):
    return AgentSession(FakeClient(responses), CFG, CountingDispatcher({"echo": lambda **kw: {"echoed": kw}}), audit)


def test_a_refusal_on_the_first_call_is_a_fixed_message_saying_nothing_was_done():
    audit = Audit()
    s = _session([message([], "refusal")], audit)
    turn = s.ask("q")
    assert turn.answer == "The model declined this request. No answer was written and nothing was done."
    assert turn.termination == "refusal"
    assert audit.calls == 0 and turn.auditor_calls == 0 and len(turn.rounds) == 1
    # The history keeps what the model sent (nothing): the fixed text is for the user, never fed back to the model.
    assert s.messages[-1] == {"role": "assistant", "content": []} and turn.content == []


def test_a_refusal_after_a_tool_round_does_not_claim_nothing_was_done():
    audit = Audit()
    s = _session([message([tool_use("a", "echo", n=1)], "tool_use"), message([], "refusal")], audit)
    turn = s.ask("q")
    assert turn.answer == (
        "The model declined this request after it had started on it. No answer was written; "
        "the tool calls made before that point stand."
    )
    assert turn.termination == "refusal" and len(turn.tool_calls) == 1
    # There is evidence in the session, so an audit would run on a normal draft; on a refusal it must not.
    assert audit.calls == 0 and turn.auditor_calls == 0 and len(turn.rounds) == 1


def test_a_refusal_in_a_repair_round_replaces_the_flagged_draft():
    audit = Audit()
    s = _session(
        [message([tool_use("a", "echo", n=1)], "tool_use"), message([text("draft with a bad claim")]), message([], "refusal")],
        audit,
    )
    turn = s.ask("q")
    assert turn.termination == "refusal" and audit.calls == 1 and len(turn.rounds) == 2
    assert "draft with a bad claim" not in turn.answer
    assert turn.answer.startswith("The model declined this request after it had started on it.")


def test_the_trace_record_of_a_refusal_carries_the_message_and_the_cause(tmp_path):
    turn = _session([message([], "refusal")], Audit()).ask("q")
    rec = TraceWriter(tmp_path / "t.jsonl", "s", "c").write_turn(0, "q", turn)
    assert rec["output_parsed"]["answer"].startswith("The model declined this request.")
    assert rec["output_raw"] == [] and rec["termination"] == {"cause": "refusal"}
    assert rec["meta"]["auditor_calls"] == 0 and len(rec["meta"]["rounds"]) == 1
    assert json.loads((tmp_path / "t.jsonl").read_text())["output_parsed"] == rec["output_parsed"]
