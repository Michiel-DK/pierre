"""The committed count of what the agent saw and the auditor did not (tests/golden/audit_context_gaps.json) is what
scripts/analysis/audit_context_gaps.py computes from the committed data/agent_eval traces, and every verdict in it has
been read. The canary traces are counted in canary/audit_context_gaps.md, decided by code: a new canary day changes
that table (re-rendered by `make canary`) and never the hand-read golden."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "analysis"))

import audit_context_gaps as gaps  # noqa: E402


def test_the_script_gives_the_committed_file():
    built = json.dumps(gaps.build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    assert built == gaps.OUT.read_text(encoding="utf-8")


def test_every_fabricated_and_unverifiable_verdict_is_read():
    data = json.loads(gaps.OUT.read_text(encoding="utf-8"))
    assert [v["key"] for v in data["verdicts"] if v["about_left_out_value"] is None] == []
    readings = json.loads(gaps.READINGS.read_text(encoding="utf-8"))["readings"]
    assert sorted(readings) == sorted(v["key"] for v in data["verdicts"])


def test_the_golden_covers_the_eval_traces_only():
    data = json.loads(gaps.OUT.read_text(encoding="utf-8"))
    assert data["verdicts"] and all(v["trace"].startswith("data/agent_eval/traces/") for v in data["verdicts"])
    assert all(p.relative_to(gaps.ROOT).as_posix().startswith("data/agent_eval/traces/") for p in gaps.trace_files())


def test_the_count_covers_every_committed_trace():
    data = json.loads(gaps.OUT.read_text(encoding="utf-8"))
    assert data["summary"]["trace_files"] == len(gaps.trace_files()) > 0
    assert data["summary"]["fabricated"]["total"] == sum(
        1
        for path in gaps.trace_files()
        for line in path.read_text(encoding="utf-8").splitlines()
        for rnd in json.loads(line)["meta"]["rounds"]
        for claim in ((rnd.get("audit") or {}).get("claims") or [])
        if claim["verdict"] == "fabricated"
    )


def test_a_round_is_audited_with_the_calls_made_by_then():
    record = {"tool_calls": [{}, {}], "meta": {"rounds": [{"steps": 2}, {"steps": 2}], "stop_reasons": ["tool_use", "end_turn", "tool_use", "end_turn"]}}
    assert gaps.round_calls(record) == ([1, 2], True)
    record["meta"]["stop_reasons"] = ["tool_use", "end_turn", "end_turn", "end_turn"]
    record["meta"]["rounds"] = [{"steps": 2}, {"steps": 1}, {"steps": 1}]
    assert gaps.round_calls(record) == ([2, 2, 2], True)


def test_the_evidence_of_a_committed_audit_leaves_out_what_this_change_added():
    ev = {
        "portfolio_companies": [{"name": "A", "description": "[Brask Ventures, 2024; similarity 0.5] Arms.", "sector": "robotics"}],
        "tool_errors": [
            'lookup_firm({"firm_name": "X"}): No firm named \'X\' found in the database.',
            'lookup_firm({"firm_name": "Y"}): Tool \'lookup_firm\' encountered an internal error. Please try rephrasing your question.',
        ],
    }
    out = gaps.as_audited(ev)
    assert out["portfolio_companies"][0]["description"] == "[Brask Ventures, 2024] Arms."
    assert out["tool_errors"] == [ev["tool_errors"][1]]


# --- the canary table ---------------------------------------------------------------------------------------------------


def test_the_canary_table_is_a_fresh_render():
    assert gaps.CANARY_TABLE.read_text(encoding="utf-8") == gaps.render_canary(), (
        "canary/audit_context_gaps.md is stale: run `python scripts/analysis/audit_context_gaps.py --canary` "
        "(`make canary` runs it) and commit the table"
    )


def test_the_canary_table_counts_every_canary_trace():
    table = gaps.CANARY_TABLE.read_text(encoding="utf-8")
    fabricated = sum(
        1
        for path in gaps.canary_trace_files()
        for line in path.read_text(encoding="utf-8").splitlines()
        for rnd in json.loads(line)["meta"]["rounds"]
        for claim in ((rnd.get("audit") or {}).get("claims") or [])
        if claim["verdict"] == "fabricated"
    )
    assert f"- canary trace files: {len(gaps.canary_trace_files())};" in table
    assert f"- `fabricated` verdicts: {fabricated};" in table
    assert table.count("\n| fabricated |") == fabricated > 0


def test_the_frozen_canary_readings_are_canary_verdicts():
    """The readings moved out of the golden still name verdicts that exist, so none is shown against the wrong claim."""
    frozen = json.loads(gaps.CANARY_READINGS.read_text(encoding="utf-8"))["readings"]
    keys = {v["key"] for v in gaps._scan(gaps.canary_trace_files(), {}, gaps._left_out_fields())["verdicts"]}
    assert frozen and all(k.startswith("canary/runs/") for k in frozen)
    assert set(frozen) <= keys


def test_a_code_decision_is_yes_only_with_a_hit():
    assert gaps._code_decision([]) == "not decided"
    hits = [{"field": "lookup_firm.firm_id", "value": "x", "kind": "left out"}, {"field": "lookup_firm.other_matches[]", "value": "y", "kind": "added since"}]
    assert gaps._code_decision(hits) == "yes: `lookup_firm.firm_id` (left out), `lookup_firm.other_matches[]` (added since)"


# --- a new canary day ---------------------------------------------------------------------------------------------------

NEEDED = ("data/agent_eval/traces", "canary/runs", "tests/golden", "tests/unit/audit_context_left_out.json",
          "canary/audit_context_gaps.md", "canary/audit_context_gaps_readings.json")


def _fabricated_counts(table: str):
    """(fabricated verdicts, of which traced by code) from the table's summary line."""
    m = re.search(r"- `fabricated` verdicts: (\d+); traced by code to a value the auditor's evidence lacked: (\d+);", table)
    assert m, "no fabricated summary line in the canary table"
    return int(m.group(1)), int(m.group(2))


@pytest.fixture
def repo_copy(tmp_path, monkeypatch):
    """The files the count reads, copied to a temp dir, with the module pointed at the copy."""
    for rel in NEEDED:
        src, dst = gaps.ROOT / rel, tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if src.is_dir() else shutil.copyfile)(src, dst)
    root = gaps.ROOT
    for name in ("ROOT", "OUT", "READINGS", "LEFT_OUT", "CANARY_TABLE", "CANARY_READINGS"):
        monkeypatch.setattr(gaps, name, tmp_path / getattr(gaps, name).relative_to(root))
    return tmp_path


def test_a_new_canary_trace_changes_the_table_and_not_the_golden(repo_copy):
    golden_before = gaps.OUT.read_text(encoding="utf-8")
    table_before = gaps.CANARY_TABLE.read_text(encoding="utf-8")
    # One synthetic canary trace: a committed turn whose slug claim is called fabricated.
    src = repo_copy / "canary/runs/2026-11-30/claude-sonnet-5-5/followup-pronoun-this-year__r0.trace.jsonl"
    record = json.loads(src.read_text(encoding="utf-8").splitlines()[0])
    claim = record["meta"]["rounds"][0]["audit"]["claims"][0]
    assert "nimbrel-capital" in claim["claim_text"]
    claim["verdict"] = "fabricated"
    new = repo_copy / "canary/runs/2099-01-02/claude-sonnet-5-5/synthetic__r0.trace.jsonl"
    new.parent.mkdir(parents=True)
    new.write_text(json.dumps(record) + "\n", encoding="utf-8")

    # The golden tests stay green and the golden is unchanged.
    test_the_script_gives_the_committed_file()
    test_every_fabricated_and_unverifiable_verdict_is_read()
    test_the_golden_covers_the_eval_traces_only()
    test_the_count_covers_every_committed_trace()
    assert json.dumps(gaps.build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n" == golden_before

    # The table changes: stale until re-rendered, then the new verdict is counted and decided by code, with no reading.
    table = gaps.render_canary()
    assert table != table_before
    with pytest.raises(AssertionError):
        test_the_canary_table_is_a_fresh_render()
    assert _fabricated_counts(table) == tuple(n + 1 for n in _fabricated_counts(table_before))
    row = next(line for line in table.splitlines() if "2099-01-02" in line)
    assert row.startswith("| fabricated | 2099-01-02/claude-sonnet-5-5/synthetic__r0 | 0.0 |")
    assert row.endswith("| yes: `lookup_firm.firm_id` (left out) | - |")
    gaps.CANARY_TABLE.write_text(table, encoding="utf-8")  # what `make canary` does
    test_the_canary_table_is_a_fresh_render()
    test_the_canary_table_counts_every_canary_trace()


# --- a field dropped from the auditor's evidence -------------------------------------------------------------------------


@pytest.mark.parametrize("key", ["firm_name", "focus_areas", "description", "other_matches"])
def test_a_profile_key_dropped_from_the_evidence_turns_a_committed_file_red(key, monkeypatch):
    """The four keys whose loss turned the single golden red before the split still turn a committed file red: the golden
    for other_matches, the canary table for all four (the canary traces after 19 Nov are audited with today's keys)."""
    from pierre.agent import _audit_context

    monkeypatch.setattr(_audit_context, "_PROFILE_KEYS", tuple(k for k in _audit_context._PROFILE_KEYS if k != key))
    golden_same = json.dumps(gaps.build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n" == gaps.OUT.read_text(encoding="utf-8")
    table_same = gaps.render_canary() == gaps.CANARY_TABLE.read_text(encoding="utf-8")
    assert not (golden_same and table_same)
    assert not table_same
