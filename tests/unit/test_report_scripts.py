"""The scripts behind the README's findings 1 and 3, run in process: their live paths with a scripted client, their gates,
and the numbers they print into the reports (no model call, no key, no network; every path they write is a temporary one).

The scripted client is a test double (tests/unit/_fake_claude.py), not a recording. ``test_reports_render.py`` holds what
the scripts render from the committed snapshots; this file holds what they compute and decide.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from pierre.anchor.metrics import wilson
from tests.unit._fake_claude import FakeClient, message, text

ROOT = Path(__file__).resolve().parents[2]


def load(script: str):
    path = ROOT / "scripts" / "analysis" / script
    spec = importlib.util.spec_from_file_location(f"_scripts_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- finding 1: the claim-auditor harness ---------------------------------------------------------------------------------

CTX = {"firm_name": "Quillmoor Capital", "hq": "London", "portfolio_companies": [{"company_name": "Acme", "sector": "fintech"}]}


def verdict(v: str) -> dict:
    body = {"audits": [{"claim_text": "c", "claim_type": "portfolio_company", "verdict": v, "evidence": "Acme"}]}
    return message([text(json.dumps(body))])


NO_CLAIM = message([text('{"audits": []}')])
REFUSED = message([], "refusal")


def fx(id_: str, label: str) -> dict:
    return {"id": id_, "label": label, "context_id": "c", "claim": f"Quillmoor Capital backed Acme ({id_})."}


def spec_of(*fixtures, **extra) -> dict:
    return {"fp_rate_threshold": 0.15, "recall_floor": 0.8, "contexts": {"c": CTX}, "fixtures": list(fixtures), **extra}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    """The harness with every path it reads or writes pointed at tmp_path, and the key unset."""
    mod = load("claim_auditor_calibration_harness.py")
    monkeypatch.setattr(mod, "_FIXTURES_PATH", tmp_path / "fixtures.json")
    monkeypatch.setattr(mod, "_SNAPSHOT_PATH", tmp_path / "snapshot.json")
    monkeypatch.setattr(mod, "_REPORT_MD_PATH", tmp_path / "report.md")
    for k in ("ANTHROPIC_API_KEY", "PIERRE_BUDGET_LEDGER", "PIERRE_BUDGET_MAX_CALLS", "PIERRE_BUDGET_MAX_INPUT_TOKENS"):
        monkeypatch.delenv(k, raising=False)
    return mod


def run_main(mod, monkeypatch, spec: dict, replies: list, *args: str) -> int:
    mod._FIXTURES_PATH.write_text(json.dumps(spec))
    client = FakeClient(replies)
    monkeypatch.setattr(mod, "_build_client", lambda: client)
    monkeypatch.setattr(sys, "argv", ["claim_auditor_calibration_harness.py", *args])
    rc = mod.main()
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else len(spec["fixtures"])
    assert len(client.requests) == min(limit, len(spec["fixtures"]))  # one auditor call per fixture run
    return rc


def test_build_client_refuses_without_a_key(harness):
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY is not set"):
        harness._build_client()


def test_preflight_prints_the_call_list_and_stops_over_the_cap(harness, monkeypatch, tmp_path, capsys):
    spec = spec_of(fx("a", "verified"), fx("b", "fabricated"), fx("c", "fabricated"))
    harness._preflight(spec, None)
    assert "call list: 3 model calls" in capsys.readouterr().out
    harness._preflight(spec, 2)
    assert "call list: 2 model calls" in capsys.readouterr().out
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"calls": 8, "est_input_tokens": 0}))
    monkeypatch.setenv("PIERRE_BUDGET_LEDGER", str(ledger))
    monkeypatch.setenv("PIERRE_BUDGET_MAX_CALLS", "11")
    monkeypatch.setenv("PIERRE_BUDGET_MAX_INPUT_TOKENS", "10000000")
    harness._preflight(spec, None)  # 3 calls, 3 left: runs
    assert "budget left: 3 calls" in capsys.readouterr().out
    monkeypatch.setenv("PIERRE_BUDGET_MAX_CALLS", "10")
    with pytest.raises(SystemExit, match="over what is left of the cap"):
        harness._preflight(spec, None)
    monkeypatch.setenv("PIERRE_BUDGET_MAX_CALLS", "11")
    monkeypatch.setenv("PIERRE_BUDGET_MAX_INPUT_TOKENS", "1")
    with pytest.raises(SystemExit, match="over what is left of the cap"):
        harness._preflight(spec, None)


def test_preflight_estimate_is_chars_over_four_and_the_cap_is_inclusive(harness, monkeypatch, tmp_path, capsys):
    from pierre.agents._claim_auditor import _build_audit_prompt, _summarize_context_for_prompt

    spec = spec_of(fx("a", "verified"), fx("b", "fabricated"))
    tokens = sum(len(_build_audit_prompt(f["claim"], _summarize_context_for_prompt(CTX))) // 4 for f in spec["fixtures"])
    harness._preflight(spec, None)
    assert f"call list: 2 model calls; estimated input tokens (chars / 4): {tokens}\n" == capsys.readouterr().out
    # a ledger path set, the caps not: no budget line and no crash
    monkeypatch.setenv("PIERRE_BUDGET_LEDGER", str(tmp_path / "absent.json"))
    harness._preflight(spec, None)
    assert "budget left" not in capsys.readouterr().out
    # a ledger file that does not exist yet counts as nothing used; exactly what is left is allowed
    monkeypatch.setenv("PIERRE_BUDGET_MAX_CALLS", "2")
    monkeypatch.setenv("PIERRE_BUDGET_MAX_INPUT_TOKENS", str(tokens))
    harness._preflight(spec, None)
    assert f"budget left: 2 calls / {tokens} estimated input tokens" in capsys.readouterr().out
    monkeypatch.setenv("PIERRE_BUDGET_MAX_INPUT_TOKENS", str(tokens - 1))
    with pytest.raises(SystemExit, match="over what is left of the cap"):
        harness._preflight(spec, None)


def test_a_fixture_with_no_claim_an_errored_one_and_a_flagged_one_count_as_the_report_says(harness):
    """The report: "A fabricated fixture that returns no claim counts as a miss; a legitimate one counts as not flagged",
    and a reply that failed is listed in ``errored_fixtures``."""
    spec = spec_of(fx("fab_caught", "fabricated"), fx("fab_no_claim", "fabricated"), fx("legit_no_claim", "verified"),
                   fx("legit_refused", "fair_inference"), fx("legit_flagged", "verified"), fx("legit_ok", "verified"))
    replies = [verdict("fabricated"), NO_CLAIM, NO_CLAIM, REFUSED, verdict("fabricated"), verdict("verified")]
    results = harness._run_fixtures(spec, FakeClient(replies), None)
    report = harness._build_report(spec, results)
    assert report["n_fixtures"] == 6
    assert report["no_claim_fixtures"] == ["fab_no_claim", "legit_no_claim", "legit_refused"]
    assert report["errored_fixtures"] == ["legit_refused"]
    assert report["fabricated_recall"] == 0.5  # the fabricated no-claim is a miss
    assert report["fabricated_false_positive_rate"] == 0.25  # 1 of 4 legitimate flagged; the no-claim ones are not
    assert [f["id"] for f in report["false_positive_fixtures"]] == ["legit_flagged"]
    assert report["confusion_matrix"]["fabricated"] == {"verified": 0, "unverifiable": 0, "fabricated": 1, "no_claim": 1}
    assert (report["fp_rate_threshold"], report["recall_floor"]) == (0.15, 0.8)
    by_id = {p["id"]: p for p in report["per_fixture"]}
    assert by_id["legit_refused"]["outcome"] == "refused" and "outcome" not in by_id["fab_caught"]
    md = harness.render_markdown(report)
    assert "`fab_no_claim`, `legit_no_claim`, `legit_refused` returned no claim" in md
    assert "`errored_fixtures` is ['legit_refused']" in md
    assert "- **legit_flagged** (`verified`)" in md


def test_limit_runs_only_the_first_fixtures(harness):
    spec = spec_of(fx("a", "verified"), fx("b", "fabricated"), fx("c", "fabricated"))
    client = FakeClient([verdict("verified")])
    results = harness._run_fixtures(spec, client, 1)
    assert [r["id"] for r in results] == ["a"] and len(client.requests) == 1


def test_build_report_defaults_the_targets_when_the_fixtures_file_has_none(harness):
    spec = {"contexts": {"c": CTX}, "fixtures": [fx("a", "verified")]}
    report = harness._build_report(spec, harness._run_fixtures(spec, FakeClient([verdict("verified")]), None))
    assert (report["fp_rate_threshold"], report["recall_floor"]) == (0.15, 0.8)


def _clean(n_fab: int = 5, n_legit: int = 2):
    fixtures = [fx(f"fab{i}", "fabricated") for i in range(n_fab)] + [fx(f"ok{i}", "verified") for i in range(n_legit)]
    replies = [verdict("fabricated")] * n_fab + [verdict("verified")] * n_legit
    return fixtures, replies


def test_capture_writes_the_snapshot_and_the_report_and_carries_the_last_capture_forward(harness, monkeypatch):
    fixtures, replies = _clean()
    prev = {"captured_at": "2026-11-01T00:00:00+00:00", "model": "claude-x", "fabricated_false_positive_rate": 0.0,
            "fabricated_recall": 0.8, "no_claim_fixtures": ["fab4"],
            "confusion_matrix": {"fabricated": {"verified": 0, "unverifiable": 0, "fabricated": 4, "no_claim": 1}},
            "earlier_captures": [{"captured_at": "2026-10-01", "model": "gemini-old", "fabricated_false_positive_rate": 0.0,
                                  "fabricated_recall": 1.0, "fabricated_caught": "5 of 5", "no_claim_fixtures": []}]}
    harness._SNAPSHOT_PATH.write_text(json.dumps(prev))
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies) == 0
    snap = json.loads(harness._SNAPSHOT_PATH.read_text())
    assert snap["model"] == harness.DEFAULT_AUDIT_MODEL and snap["captured_at"]
    assert [e["fabricated_caught"] for e in snap["earlier_captures"]] == ["5 of 5", "4 of 5"]
    assert snap["earlier_captures"][1] == {"captured_at": "2026-11-01T00:00:00+00:00", "model": "claude-x",
                                           "fabricated_false_positive_rate": 0.0, "fabricated_recall": 0.8,
                                           "fabricated_caught": "4 of 5", "no_claim_fixtures": ["fab4"]}
    md = harness._REPORT_MD_PATH.read_text()
    assert md == harness.render_markdown(snap, captured_at=snap["captured_at"]) + "\n"
    assert "The worst capture listed below caught 4 of 5" in md
    assert "| 2026-11-01T00:00:00+00:00 | `claude-x` | 0.0% | 4 of 5 | fab4 |" in md


def test_capture_without_an_earlier_snapshot_has_no_earlier_captures(harness, monkeypatch):
    fixtures, replies = _clean()
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies) == 0
    text = harness._SNAPSHOT_PATH.read_text()
    assert "earlier_captures" not in json.loads(text)
    assert text == json.dumps(json.loads(text), indent=2, ensure_ascii=False) + "\n"  # the committed snapshot's format


def test_a_capture_limited_to_every_fixture_is_a_full_capture(harness, monkeypatch):
    fixtures, replies = _clean()
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies, "--limit", str(len(fixtures))) == 0
    assert harness._SNAPSHOT_PATH.exists() and harness._REPORT_MD_PATH.exists()


def test_a_limited_capture_writes_nothing(harness, monkeypatch, capsys):
    fixtures, replies = _clean()
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies[:2], "--limit", "2") == 0
    assert not harness._SNAPSHOT_PATH.exists() and not harness._REPORT_MD_PATH.exists()
    assert "NOT written" in capsys.readouterr().out


def test_a_capture_with_a_no_claim_fixture_warns_and_still_writes(harness, monkeypatch, capsys):
    fixtures, replies = _clean()
    replies[0] = NO_CLAIM
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies) == 0
    assert "WARNING: 1 fixture(s) returned no_claim" in capsys.readouterr().out
    assert json.loads(harness._SNAPSHOT_PATH.read_text())["no_claim_fixtures"] == ["fab0"]


@pytest.mark.parametrize("case,expect", [
    ("clean", 0),
    ("no_claim", 1),          # a run with a fixture that returned no claim is invalid
    ("fp_over", 1),           # 1 of 2 legitimate flagged: 50% > 15%
    ("recall_under", 1),      # 3 of 5 caught: 60% < 80%
    ("one_fab_missed", 1),    # 4 of 5 caught: recall 80% passes the floor, the per-fixture gate fails
    ("no_legit", 1),          # no legitimate fixture: the false-positive rate is not measured
    ("limited", 0),           # --limit below the total is a smoke run, never a gate
    ("limit_is_total", 1),    # --limit equal to the total is a full run and gates
    ("fp_at_threshold", 0),   # 3 of 20 legitimate flagged: exactly 15% is within "≤ 15%"
    ("no_fab", 1),            # no fabricated fixture: recall is not measured, which is not a pass
])
def test_check_gates(harness, monkeypatch, capsys, case, expect):
    fixtures, replies = _clean()
    args = ["--check"]
    if case == "no_claim":
        replies[5] = NO_CLAIM
    elif case == "fp_over":
        replies[5] = verdict("fabricated")
    elif case == "recall_under":
        replies[0] = replies[1] = verdict("unverifiable")
    elif case == "one_fab_missed":
        replies[0] = verdict("unverifiable")
    elif case == "no_legit":
        fixtures, replies = _clean(n_legit=0)
    elif case == "limited":
        args += ["--limit", "3"]
        replies[0] = NO_CLAIM
    elif case == "limit_is_total":
        args += ["--limit", str(len(fixtures))]
        replies[0] = verdict("unverifiable")
    elif case == "fp_at_threshold":
        fixtures, replies = _clean(n_legit=20)
        replies[5] = replies[6] = replies[7] = verdict("fabricated")
    elif case == "no_fab":
        fixtures, replies = _clean(n_fab=0)
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies, *args) == expect
    out = capsys.readouterr().out
    assert ("PASS" in out) == (expect == 0 and case != "limited")
    assert not harness._SNAPSHOT_PATH.exists()  # --check never writes the snapshot
    if case == "recall_under":
        assert "FAIL: fabricated recall 0.600 < floor 0.8" in out  # the recall gate, before the per-fixture one
    if case == "no_fab":
        assert "FAIL: fabricated recall n/a < floor 0.8" in out
    if case == "fp_at_threshold":
        assert "PASS: fabricated FP-rate 0.150 ≤ 0.15" in out
    if case == "one_fab_missed":
        assert "fab0: expected fabricated, got unverifiable" in out
        assert "recall 0.800" not in out and "FAIL (fabricated-class FN)" in out


def test_check_prints_per_fixture_drift_against_the_snapshot_as_information_only(harness, monkeypatch, capsys):
    fixtures, replies = _clean()
    harness._SNAPSHOT_PATH.write_text(json.dumps({"per_fixture": [{"id": "ok0", "effective_verdict": "unverifiable"}]}))
    assert run_main(harness, monkeypatch, spec_of(*fixtures), replies, "--check") == 0
    assert "ok0: unverifiable → verified" in capsys.readouterr().out


def test_render_md_without_a_snapshot_says_to_capture_first(harness, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["claim_auditor_calibration_harness.py", "--render-md"])
    with pytest.raises(SystemExit, match="run a full capture first"):
        harness.main()


@pytest.mark.parametrize("worst,n", [(17, 19), (12, 19), (18, 19), (4, 5), (6, 9), (30, 40)])  # (6, 9) and (4, 5): z 1.95 and 1.97 round differently
def test_the_reports_recall_bound_is_the_wilson_bound_the_readme_test_uses(harness, worst, n):
    """The harness computes its own Wilson bound inline; tests/unit/test_readme_numbers.py derives the README's figure
    with pierre.anchor.metrics.wilson. Both must give the same number, or the README and the report drift apart."""
    report = {"n_fixtures": 7 + n, "fabricated_false_positive_rate": 0.0, "fabricated_recall": 1.0,
              "fp_rate_threshold": 0.15, "recall_floor": 0.8,
              "confusion_matrix": {"verified": {"verified": 7}, "fabricated": {"fabricated": n}},
              "earlier_captures": [{"captured_at": "x", "model": "m", "fabricated_false_positive_rate": 0.0,
                                    "fabricated_caught": f"{worst} of {n}", "no_claim_fixtures": []}]}
    md = harness.render_markdown(report)
    assert f"caught {worst} of {n}; a Wilson 95% bound on that result puts the true recall as low as " \
           f"~{wilson(worst, n)[0]:.0%}." in md


def test_an_unmeasured_rate_renders_as_n_a(harness):
    md = harness.render_markdown({"n_fixtures": 0, "fabricated_false_positive_rate": None, "fabricated_recall": None,
                                  "fp_rate_threshold": 0.15, "recall_floor": 0.8, "confusion_matrix": {}})
    assert "| **Fabricated false-positive rate** | **n/a** | ≤ 15.0% |" in md
    assert "| **Fabricated recall** | **n/a** | ≥ 80.0% |" in md


def test_rule_of_three_and_the_spread_line_only_on_a_perfect_capture(harness):
    base = {"n_fixtures": 57, "fp_rate_threshold": 0.15, "recall_floor": 0.8,
            "confusion_matrix": {"verified": {"verified": 20}, "fair_inference": {"unverifiable": 18},
                                 "fabricated": {"fabricated": 19}}}
    md = harness.render_markdown({**base, "fabricated_false_positive_rate": 0.0, "fabricated_recall": 1.0})
    assert "true false-positive rate up to ~8% and a true recall down to ~84% (95%, rule of three)" in md
    assert "Run-to-run spread" not in md  # no earlier capture worse than this one
    for fp, rc in ((0.05, 1.0), (0.0, 0.95)):
        assert "rule of three" not in harness.render_markdown({**base, "fabricated_false_positive_rate": fp,
                                                               "fabricated_recall": rc})


# --- finding 3: the competitor-threshold harness ----------------------------------------------------------------------------


@pytest.fixture
def competitor(tmp_path, monkeypatch):
    mod = load("competitor_threshold_calibration_harness.py")
    monkeypatch.setattr(mod, "_REPORT_MD_PATH", tmp_path / "report.md")
    return mod


def test_check_exits_1_on_the_committed_snapshot_on_purpose(competitor, monkeypatch, capsys):
    """README finding 3: "The harness's `--check` exits 1 on purpose: that is the finding." Also with no flag."""
    for argv in (["--check"], []):
        monkeypatch.setattr(sys, "argv", ["competitor_threshold_calibration_harness.py", *argv])
        assert competitor.main() == 1
        assert "thresholds clearing BOTH gates: NONE" in capsys.readouterr().out
    assert not (competitor._REPORT_MD_PATH).exists()


def test_check_on_the_committed_snapshot_reads_each_swept_threshold(competitor, capsys):
    competitor.check()
    out = capsys.readouterr().out
    snap = competitor._load_snapshot()
    pos = [m["similarity"] for c in snap["cases"] for m in c["positive_matches"]]
    for t in snap["candidate_pool_flood_check"]["thresholds_swept"]:
        recall = sum(v >= t for v in pos) / len(pos)
        flood = max(p["by_threshold"][str(t)]["conflict_flagged_pct"] or 0.0
                    for p in snap["candidate_pool_flood_check"]["per_pitch"])
        assert (f"threshold={t}: Claude-labeled recall={recall:.2%} (reachable={recall >= 0.5}), "
                f"max candidate-pool flood={flood:.0%} (selective={flood <= 0.25})") in out


def _snap(positives, floods, thresholds=(0.6, 0.7)):
    """A minimal snapshot: one case with these positive similarities; per pitch, the flagged share at each threshold."""
    return {
        "overall_separation_vs_all_negatives": {
            "clean_separation": True, "gap": 0.1, "positive_stats": {"n": len(positives), "min": min(positives), "max": max(positives)},
            "zero_fp": {"threshold": 0.6, "positives_retained": 1, "n_positives": len(positives), "recall": 0.5}},
        "cases": [{"pitch_id": "p", "positive_matches": [{"similarity": s} for s in positives],
                   "zero_fp_floor_this_case": {"threshold": 0.6, "recall": 0.5}}],
        "candidate_pool_flood_check": {
            "thresholds_swept": list(thresholds),
            "per_pitch": [{"by_threshold": {str(t): {"conflict_flagged_pct": f[i]} for i, t in enumerate(thresholds)}}
                          for f in floods]},
    }


@pytest.mark.parametrize("positives,floods,expect", [
    ([0.65, 0.75], [(0.9, 0.2)], True),          # 0.7: recall 50% (reachable at the bound), flood 20%: passes
    ([0.65, 0.69], [(0.9, 0.2)], False),         # 0.7 unreachable (0 of 2), 0.6 floods: nothing passes
    ([0.65, 0.75], [(0.9, 0.25)], True),         # flood exactly at 25% is still selective
    ([0.65, 0.75], [(0.9, 0.26)], False),        # just over 25%
    ([0.65, 0.75], [(0.1, 0.1), (0.9, 0.3)], False),  # the worst pitch decides
    ([0.65, 0.75], [(0.9, None)], True),         # a pitch with no candidates at a threshold counts as 0% flagged
    ([0.55, 0.75, 0.75], [(0.2, 0.9)], True),    # 0.6 keeps 2 of 3 (67%) and flags 20%: passes; 0.7 floods
    ([0.65, 0.7], [(0.9, 0.2)], True),           # a positive exactly at 0.7 counts as caught at 0.7
])
def test_check_needs_one_threshold_that_is_both_reachable_and_selective(competitor, positives, floods, expect, capsys):
    assert competitor.check(_snap(positives, floods)) is expect


def test_check_gate_defaults(competitor):
    import inspect

    p = inspect.signature(competitor.check).parameters
    assert (p["min_recall"].default, p["max_flood_pct"].default) == (0.5, 0.25)
    assert competitor.check(_snap([0.65, 0.75], [(0.9, 0.3)]), max_flood_pct=0.3) is True
    assert competitor.check(_snap([0.65, 0.75], [(0.9, 0.2)]), min_recall=0.51) is False


def test_a_pitch_with_no_candidates_counts_as_nothing_flagged(competitor, capsys):
    assert competitor.check(_snap([0.65, 0.75], [(None, None)]), max_flood_pct=0.05) is True
    assert "max candidate-pool flood=0% (selective=True)" in capsys.readouterr().out


def test_main_exits_0_when_a_threshold_clears_both_gates(competitor, monkeypatch):
    monkeypatch.setattr(competitor, "check", lambda: True)
    monkeypatch.setattr(sys, "argv", ["competitor_threshold_calibration_harness.py", "--check"])
    assert competitor.main() == 0


def test_help_names_what_the_harness_is(competitor, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["competitor_threshold_calibration_harness.py", "--help"])
    with pytest.raises(SystemExit) as exc:
        competitor.main()
    assert exc.value.code == 0
    assert competitor.__doc__.splitlines()[0] in " ".join(capsys.readouterr().out.split())


def test_check_with_no_flood_data_passes_nothing(competitor):
    snap = _snap([0.7], [(0.0, 0.0)])
    del snap["candidate_pool_flood_check"]
    assert competitor.check(snap) is False


def test_render_md_returns_what_it_writes(competitor):
    md = competitor.render_md()
    assert competitor._REPORT_MD_PATH.read_text() == md
    assert md.startswith("# Competitor-threshold pitch↔company calibration\n")
