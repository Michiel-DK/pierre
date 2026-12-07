"""The claim auditor names what happened, and a judge that gave no verdict does not read as a clean audit.

Each silent way (a reply cut at the token limit, a refusal, a reply that is not the JSON object, a skipped audit) is
driven through ``audit_report_claims`` with the scripted client, then through the repair loop to the written trace.
Outcomes are read with ``getattr`` and string literals so each test fails on its own line where the field is missing.
"""
from __future__ import annotations

import json

from pierre.agent.factory import make_audit_fn
from pierre.agent.loop import LoopConfig
from pierre.agent.repair import AgentSession
from pierre.agent.trace import TraceWriter
from pierre.agents._claim_auditor import AUDIT_MAX_TOKENS, audit_report_claims

from tests.unit._fake_claude import CountingDispatcher, FakeClient, message, text, tool_use

EVIDENCE = {"portfolio_companies": [{"company_name": "Acme", "sector": "fintech"}]}
ANSWER = "They backed Acme, a fintech company."
VERDICT = '{"audits": [{"claim_text": "They backed Acme", "claim_type": "portfolio_company", "verdict": "verified", "evidence": "Acme"}]}'
FABRICATED = '{"audits": [{"claim_text": "They backed Zorb", "claim_type": "portfolio_company", "verdict": "fabricated", "evidence": null}]}'
CUT = '{"audits": [{"claim_text": "They backed Acme", "claim_type": "portfolio_comp'
PROSE = "Here is the audit you asked for:\n" + VERDICT
FENCED = "```json\n" + VERDICT + "\n```"


def _reply(content, stop_reason="end_turn", output_tokens=5):
    m = message(content, stop_reason)
    m["usage"] = {"input_tokens": 4000, "output_tokens": output_tokens}
    return m


def _audit(reply, answer=ANSWER, context=EVIDENCE):
    seen = []
    res = audit_report_claims(answer, context, FakeClient([reply] if reply else []), usage_callback=lambda i, o: seen.append((i, o)))
    return res, seen


def _outcome(res):
    return getattr(res, "outcome", None)


# --- through the auditor ------------------------------------------------------------------------------------------


def test_a_verdict_is_named_a_verdict_and_has_no_error():
    res, seen = _audit(_reply([text(VERDICT)]))
    assert _outcome(res) == "verdict" and res.error is None and res.verified_count == 1
    assert seen == [(4000, 5)]


def test_a_reply_cut_at_the_token_limit_is_a_failed_audit_not_a_clean_one():
    res, seen = _audit(_reply([text(CUT)], "max_tokens", AUDIT_MAX_TOKENS))
    assert _outcome(res) == "cut_at_token_limit"
    assert res.error and "max_tokens" in res.error
    assert res.fabricated_count == 0 and res.audits == []
    # the call was billed: its tokens stay on the result and reach the usage hook
    assert (res.input_tokens, res.output_tokens) == (4000, AUDIT_MAX_TOKENS) and seen == [(4000, AUDIT_MAX_TOKENS)]
    assert res.redacted_report == ANSWER  # the degrade stays: the answer goes through


def test_a_refusal_with_no_text_block_is_a_failed_audit():
    res, seen = _audit(_reply([], "refusal", 0))
    assert _outcome(res) == "refused" and res.error and "refus" in res.error
    assert res.input_tokens == 4000 and seen == [(4000, 0)]


def test_a_reply_with_only_thinking_and_no_text_is_a_refusal_of_a_verdict():
    res, _ = _audit(_reply([{"type": "thinking", "thinking": "..."}], "end_turn", 40))
    assert _outcome(res) == "refused" and res.error


def test_prose_before_the_json_is_not_parseable_and_is_not_extracted():
    res, _ = _audit(_reply([text(PROSE)]))
    assert _outcome(res) == "unparseable" and res.error and "JSONDecodeError" in res.error
    assert res.audits == []


def test_a_json_list_instead_of_an_object_is_not_parseable():
    res, _ = _audit(_reply([text('[{"claim_text": "x"}]')]))
    assert _outcome(res) == "unparseable" and res.error and "not an object" in res.error


def test_an_audits_value_that_is_not_a_list_is_not_parseable():
    res, _ = _audit(_reply([text('{"audits": "none"}')]))
    assert _outcome(res) == "unparseable" and res.error and "not a list" in res.error


def test_an_object_without_an_audits_key_is_not_parseable():
    res, _ = _audit(_reply([text('{"claims": []}')]))
    assert _outcome(res) == "unparseable" and res.error and "audits" in res.error


def test_a_fenced_reply_still_parses_to_a_verdict():
    res, _ = _audit(_reply([text(FENCED)]))
    assert _outcome(res) == "verdict" and res.error is None and res.verified_count == 1


def test_a_valid_empty_audit_list_is_named_apart_from_a_verdict_without_an_error():
    res, _ = _audit(_reply([text('{"audits": []}')]))
    assert _outcome(res) == "no_claims" and res.error is None and res.audits == []


def test_empty_evidence_skips_the_audit_names_it_and_makes_no_call():
    res, seen = _audit(None, context={})
    assert _outcome(res) == "skipped_empty_evidence" and res.error is None
    assert (res.input_tokens, res.output_tokens) == (0, 0) and seen == []


def test_an_empty_answer_skips_the_audit_and_names_it():
    res, seen = _audit(None, answer="")
    assert _outcome(res) == "skipped_empty_answer" and res.error is None and seen == []


def test_a_raised_call_is_named_call_raised(monkeypatch):
    monkeypatch.setattr("pierre.agents._llm_retry.time.sleep", lambda s: None)

    class Down:
        class messages:
            @staticmethod
            def create(**kw):
                raise RuntimeError("down")

    res = audit_report_claims(ANSWER, EVIDENCE, Down())
    assert _outcome(res) == "call_raised" and "down" in res.error


def test_a_refusal_stop_reason_wins_over_a_text_block_that_does_not_parse():
    res, _ = _audit(_reply([text("I can't help with that.")], "refusal"))
    assert _outcome(res) == "refused" and res.error


# --- through the repair loop to the trace -------------------------------------------------------------------------

CFG = LoopConfig(system="sys", tools=[{"name": "echo", "description": "d", "input_schema": {"type": "object", "properties": {}}}])


def _turn(tmp_path, *auditor_replies, context=EVIDENCE, answers=("draft",)):
    """One tool call, the draft, then the auditor's replies interleaved with repair answers. Returns turn and trace record."""
    script = [message([tool_use("t", "echo", n=1)], "tool_use"), message([text(answers[0])]), auditor_replies[0]]
    for ans, rep in zip(answers[1:], auditor_replies[1:]):
        script += [message([text(ans)]), rep]
    client = FakeClient(script)
    session = AgentSession(client, CFG, CountingDispatcher({"echo": lambda **kw: kw}), make_audit_fn(client, context_fn=lambda c, r: context))
    turn = session.ask("q")
    rec = TraceWriter(tmp_path / "t.jsonl", "s", "c").write_turn(0, "q", turn)
    return turn, rec, client


def _loop_failed(tmp_path, reply, outcome):
    turn, rec, client = _turn(tmp_path, reply)
    audit = rec["meta"]["rounds"][0]["audit"]
    assert len(turn.rounds) == 1 and turn.termination is None and len(client.requests) == 3  # no repair round, no retry
    assert audit.get("outcome") == outcome and audit.get("error")
    assert audit["fabricated"] == 0 and audit["claims"] == []
    assert turn.answer == "draft"
    assert rec["meta"]["auditor_usage"][0]["input_tokens"] == 4000  # billed, so written as billed
    return audit


def test_loop_a_cut_reply_is_written_to_the_trace_as_a_failed_audit(tmp_path):
    _loop_failed(tmp_path, _reply([text(CUT)], "max_tokens", AUDIT_MAX_TOKENS), "cut_at_token_limit")


def test_loop_a_refusal_is_written_to_the_trace_as_a_failed_audit(tmp_path):
    _loop_failed(tmp_path, _reply([], "refusal", 0), "refused")


def test_loop_prose_around_the_json_is_written_as_a_failed_audit(tmp_path):
    _loop_failed(tmp_path, _reply([text(PROSE)]), "unparseable")


def test_loop_a_json_list_is_written_as_a_failed_audit(tmp_path):
    _loop_failed(tmp_path, _reply([text("[]")]), "unparseable")


def test_loop_a_skipped_audit_carries_its_outcome_without_an_error(tmp_path):
    turn, rec, client = _turn(tmp_path, None, context={})
    audit = rec["meta"]["rounds"][0]["audit"]
    assert audit.get("outcome") == "skipped_empty_evidence" and "error" not in audit
    assert len(client.requests) == 2 and turn.auditor_calls == 1  # the count stays as it was: a skip is still a record
    assert rec["meta"]["auditor_usage"] == [{"input_tokens": 0, "output_tokens": 0}]


def test_loop_a_verdict_writes_no_outcome_key_so_recorded_traces_stay_byte_identical(tmp_path):
    turn, rec, _ = _turn(tmp_path, _reply([text(FENCED)]))
    audit = rec["meta"]["rounds"][0]["audit"]
    assert "outcome" not in audit and "error" not in audit and audit["verified"] == 1


def test_loop_a_fabricated_verdict_is_still_repaired_and_the_fixed_round_has_no_outcome(tmp_path):
    turn, rec, _ = _turn(tmp_path, _reply([text(FABRICATED)]), _reply([text(VERDICT)]), answers=("draft", "fixed"))
    rounds = rec["meta"]["rounds"]
    assert [r["round"] for r in rounds] == [0, 1] and turn.answer == "fixed"
    assert all("outcome" not in r["audit"] for r in rounds)


def test_loop_a_failed_audit_on_the_repair_round_is_not_read_as_clean(tmp_path):
    turn, rec, _ = _turn(tmp_path, _reply([text(FABRICATED)]), _reply([text(CUT)], "max_tokens", AUDIT_MAX_TOKENS),
                         answers=("draft", "fixed"))
    last = rec["meta"]["rounds"][-1]["audit"]
    assert last.get("outcome") == "cut_at_token_limit" and last.get("error")
    assert turn.termination is None and len(turn.rounds) == 2


def test_the_span_marks_a_reply_failure_as_an_audit_error_and_names_the_outcome(tmp_path, monkeypatch):
    import pytest

    from pierre.agent import obs

    pytest.importorskip("opentelemetry.sdk.trace")
    path = tmp_path / "spans.jsonl"
    monkeypatch.delenv("PIERRE_OTEL_EXPORTER", raising=False)
    monkeypatch.setenv("PIERRE_OTEL_FILE", str(path))
    obs.reset()
    try:
        assert obs.configure() is True
        _turn(tmp_path, _reply([], "refusal", 0))
    finally:
        obs.reset()
    (audit,) = [json.loads(x) for x in path.read_text().splitlines() if json.loads(x)["name"] == "audit"]
    assert audit["status"] == "ERROR" and audit["attributes"]["error.type"] == "audit_error"
    assert audit["attributes"]["pierre.audit.outcome"] == "refused"


def test_the_written_round_is_valid_json_with_sorted_keys(tmp_path):
    _, rec, _ = _turn(tmp_path, _reply([], "refusal", 0))
    line = (tmp_path / "t.jsonl").read_text().splitlines()[0]
    assert json.loads(line)["meta"]["rounds"][0]["audit"]["outcome"] == "refused"


# --- the calibration harness: a fixture whose reply failed is errored, not "not flagged" -----------------------------


def test_a_calibration_fixture_whose_reply_was_refused_is_listed_as_errored_with_its_outcome(capsys):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "analysis" / "claim_auditor_calibration_harness.py"
    spec_ = importlib.util.spec_from_file_location("_cal_harness", path)
    harness = importlib.util.module_from_spec(spec_)
    spec_.loader.exec_module(harness)
    spec = {
        "contexts": {"c": EVIDENCE},
        "fixtures": [
            {"id": "f_refused", "label": "fair_inference", "context_id": "c", "claim": ANSWER},
            {"id": "f_ok", "label": "verified", "context_id": "c", "claim": ANSWER},
        ],
    }
    results = harness._run_fixtures(spec, FakeClient([_reply([], "refusal", 0), _reply([text(VERDICT)])]), None)
    report = harness._build_report(spec, results)
    assert report["errored_fixtures"] == ["f_refused"]
    assert report["no_claim_fixtures"] == ["f_refused"]  # still no claim; now also errored, so --check refuses the run
    by_id = {p["id"]: p for p in report["per_fixture"]}
    assert by_id["f_refused"]["outcome"] == "refused" and "outcome" not in by_id["f_ok"]
