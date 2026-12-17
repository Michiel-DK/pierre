"""The 13 Nov run's two call counts: 355 usage records in the traces, 352 calls in the metered ledger.

Pins both counts and the 3 records between them from committed files only (no model call), so a change to the traces,
the ledger or the derivation is noticed. The 3 are auditor records with 0 tokens, written when the claim auditor
skipped a turn whose tool results held no evidence (``_is_context_empty``): not model calls.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from pierre.agent._audit_context import audit_context_from_turn
from pierre.agents._claim_auditor import _is_context_empty, _summarize_context_for_prompt

ROOT = Path(__file__).resolve().parents[2]
TRACES = ROOT / "data" / "agent_eval" / "traces"
PAGE = ROOT / "docs" / "observability" / "cost-of-the-13-nov-run.md"


def _script():
    spec = importlib.util.spec_from_file_location("cost_from_traces", ROOT / "scripts" / "analysis" / "cost_from_traces.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_traces_hold_355_records_the_ledger_352_and_the_3_are_zero_token_auditor_records():
    d = _script().derive()
    assert d["model_calls_in_traces"] == 355
    assert d["model_calls_in_metered_ledger"] == 352
    assert sorted((z["agent_model"], z["case_id"], z["repeat"], z["turn"], z["kind"]) for z in d["zero_token_records"]) == [
        ("claude-sonnet-5-5", "recent-deals-empty-result", r, 0, "auditor") for r in (0, 1, 2)
    ]
    assert d["model_calls_in_traces"] - len(d["zero_token_records"]) == d["model_calls_in_metered_ledger"]
    assert (d["billed_input_tokens_traces"], d["output_tokens_traces"]) == (1_315_233, 145_605)
    assert (d["billed_input_tokens_ledger"], d["output_tokens_ledger"]) == (1_315_233, 145_605)


def test_the_zero_token_records_are_exactly_the_turns_whose_audit_context_is_empty():
    """Re-derive the auditor's skip from each session's committed tool calls and results (the audit corpus is the
    session's calls so far): a turn has a zero-token auditor record if and only if that corpus has no evidence."""
    skipped, zero = [], []
    for path in sorted(TRACES.glob("*/*.trace.jsonl")):
        calls, results = [], []
        for line in path.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            calls += rec["tool_calls"]
            results += rec["tool_results"]
            key = (path.parent.name, rec["case_id"], rec["repeat"], rec["turn"])
            usages = rec["meta"]["auditor_usage"]
            if usages and _is_context_empty(_summarize_context_for_prompt(audit_context_from_turn(calls, results))):
                skipped.append(key)
            zero += [key for u in usages if not u.get("input_tokens") and not u.get("output_tokens")]
    assert len(zero) == 3 and skipped == zero


def test_the_committed_cost_page_is_the_rendered_one():
    mod = _script()
    assert PAGE.read_text(encoding="utf-8") == mod.render(mod.derive())
