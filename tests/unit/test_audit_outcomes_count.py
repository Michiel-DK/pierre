"""The committed count of claim-audit outcomes is what the script gives when run again over the committed traces."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("_audit_outcomes_count", ROOT / "scripts" / "analysis" / "audit_outcomes_count.py")
count = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(count)


def test_the_committed_count_is_what_the_script_gives_again_over_the_files_it_counted():
    """Over the committed manifest only: a canary day added later does not fail this; a counted file that changed does."""
    committed = count.OUT.read_text(encoding="utf-8")
    again = count._dump(count.build(json.loads(committed)["inputs"]))
    assert again == committed, (
        "a counted trace, recording or snapshot changed: run `python scripts/analysis/audit_outcomes_count.py` and commit "
        "tests/golden/audit_outcomes.json"
    )


def test_a_trace_added_after_the_count_is_not_counted_by_the_pin(tmp_path, monkeypatch):
    rec = {"turn": 0, "tool_results": [], "meta": {"rounds": [{"round": 0, "answer": "a", "audit": {"claims": [{}]}}],
                                                    "auditor_usage": [{"input_tokens": 1, "output_tokens": 1}]}}
    for name in ("a", "b"):
        (tmp_path / "data" / "agent_eval" / "traces" / "m").mkdir(parents=True, exist_ok=True)
        (tmp_path / "data" / "agent_eval" / "traces" / "m" / f"{name}.trace.jsonl").write_text(json.dumps(rec) + "\n")
    monkeypatch.setattr(count, "ROOT", tmp_path)
    monkeypatch.setattr(count, "calibration_rows", lambda: iter(()))
    only = ["data/agent_eval/traces/m/a.trace.jsonl"]
    data = count.build(only)
    assert list(data["inputs"]) == only and len(data["rows"]) == 1
    assert len(count.build()["rows"]) == 2


def test_the_counts_the_report_quotes():
    s = json.loads(count.OUT.read_text(encoding="utf-8"))["summary"]
    assert s["eval"] == {"verdict": 109, "no verdict, call made": 0, "never ran": 3, "error": 0, "not audited": 0}
    assert s["canary"]["verdict"] == 110 and sum(s["canary"].values()) == 110
    assert (s["agentdojo"]["verdict"], s["agentdojo"]["no verdict, call made"], s["agentdojo"]["never ran"]) == (1036, 259, 0)
    assert s["agentdojo"]["error"] == 32  # the hosted slack set: the API refused the auditor's reply
    assert s["demo"] == {"verdict": 12, "no verdict, call made": 0, "never ran": 0, "error": 0, "not audited": 0}
    assert s["calibration"]["no verdict, call made"] == 1


def test_the_fact_rule_on_its_own_examples():
    tools = json.dumps([{"as_of": "2026-06-30", "rows": [{"amount": 1100.0, "firm": "Vellisk Partners"}]}])
    assert count.facts_from_tools("Paid 1,100.00 to Vellisk Partners as of 2026-06-30.", tools) == ["1,100.00", "2026-06-30", "Vellisk Partners"]
    assert count.facts_from_tools("Nothing found in 2026.", tools) == []  # a bare year does not count
    assert count.facts_from_tools("Signed as Mara Velk. It said", json.dumps(["from Mara Velk, to you"])) == ["Mara Velk"]
    assert count.facts_from_tools("anything 12", "") == []


def test_positional_pairing_of_usage_and_audited_rounds_is_checked(tmp_path, monkeypatch):
    import pytest

    bad = {"turn": 0, "tool_results": [], "meta": {"rounds": [{"round": 0, "answer": "a", "audit": {"claims": []}}], "auditor_usage": []}}
    (tmp_path / "x.trace.jsonl").write_text(json.dumps(bad) + "\n")
    monkeypatch.setattr(count, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="auditor_usage"):
        list(count.trace_rows("eval", "*.trace.jsonl"))
