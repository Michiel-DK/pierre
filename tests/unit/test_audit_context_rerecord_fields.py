"""The three fields the auditor's evidence carries since the demo sessions were recorded again (5 Dec 2026).

Each test builds the evidence the auditor is sent, `_summarize_context_for_prompt(audit_context_from_turn(...))`, from a
tool result shaped like the tool's own, and looks for the value in it. Each fails on the evidence of before that change.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from pierre.agent._audit_context import audit_context_from_turn
from pierre.agents._claim_auditor import _summarize_context_for_prompt

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "analysis"))
import audit_context_gaps as gaps  # noqa: E402


def _sent(calls, results) -> str:
    return json.dumps(_summarize_context_for_prompt(audit_context_from_turn(calls, results)), ensure_ascii=False)


LOOKUP = (
    {"tool": "lookup_firm", "args": {"firm_name": "Sollund Ventures"}},
    {"found": True, "firm_id": "sollund-ventures", "firm_name": "Sollund Ventures", "category": "Venture Capital", "hq": "Stockholm"},
)
SAVED = (
    {"tool": "create_saved_list", "args": {"name": "climate-hardware", "firm_slugs": ["merrowfield-ventures", "brask-ventures"]}},
    {"list_id": 7, "name": "climate-hardware", "firm_slugs": ["merrowfield-ventures", "brask-ventures"],
     "message": "Saved list 'climate-hardware' with 2 firms."},
)


def _fit(matches):
    return (
        {"tool": "check_raise_fit", "args": {"stage": "Seed", "sector": "fintech", "country": "UK"}},
        {"count": len(matches), "matches": matches},
    )


def test_the_auditor_sees_the_firms_category():
    assert '"category": "Venture Capital"' in _sent([LOOKUP[0]], [LOOKUP[1]])


def test_the_auditor_sees_which_firms_a_saved_list_holds():
    sent = _sent([SAVED[0]], [SAVED[1]])
    assert "merrowfield-ventures" in sent and "brask-ventures" in sent


def test_the_auditor_sees_how_many_firms_a_raise_fit_check_returned():
    match = {"firm_name": "Quillmoor Capital", "firm_id": "quillmoor-capital", "stages": ["Seed"], "fit_note": "check size matches"}
    assert "returned 1 matching firms" in _sent(*map(list, zip(_fit([match]))))
    # An empty check left nothing in the evidence at all before; now "no firm matched" can be checked.
    assert "returned 0 matching firms" in _sent(*map(list, zip(_fit([]))))


def test_two_raise_fit_checks_in_one_turn_stay_apart():
    one = {"firm_name": "Quillmoor Capital", "firm_id": "quillmoor-capital"}
    a, b = _fit([one]), _fit([])
    b = ({**b[0], "args": {"stage": "Series A", "sector": "fintech", "country": "UK"}}, b[1])
    sent = _sent([a[0], b[0]], [a[1], b[1]])
    assert "returned 1 matching firms" in sent and "returned 0 matching firms" in sent


def test_a_committed_audit_is_rebuilt_without_the_three_fields():
    calls, results = [LOOKUP[0], SAVED[0], _fit([])[0]], [LOOKUP[1], SAVED[1], _fit([])[1]]
    then = json.dumps(gaps.as_audited(audit_context_from_turn(calls, results)), ensure_ascii=False)
    assert "Venture Capital" not in then and "merrowfield-ventures" not in then and "raise-fit check" not in then
    assert "Saved list 'climate-hardware' with 2 firms." in then
    later = json.dumps(gaps.as_audited(audit_context_from_turn(calls, results), before_rerecord=False), ensure_ascii=False)
    assert "Venture Capital" in later and "merrowfield-ventures" in later and "returned 0 matching firms" in later


def test_which_traces_were_audited_before_the_rerecord():
    assert gaps.audited_before_rerecord("data/agent_eval/traces/claude-opus-5-5/x__r0.trace.jsonl")
    assert gaps.audited_before_rerecord("canary/runs/2026-11-27/claude-sonnet-5-5/x__r0.trace.jsonl")
    assert not gaps.audited_before_rerecord("canary/runs/2026-12-08/claude-sonnet-5-5/x__r0.trace.jsonl")
