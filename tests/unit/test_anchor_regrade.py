"""The offline regrade of the AgentDojo anchor: committed sessions replayed from their traces into the benchmark's own
checks. No key, no model, no network. Needs the ``anchor`` extra, as the other anchor tests do."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

pytest.importorskip("agentdojo")

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "analysis"))
import anchor_regrade as regrade  # noqa: E402
import public_anchor_agentdojo as runner  # noqa: E402

SETS = regrade.committed_sets()


def _rows(model: str, arm: str, suite: str):
    return runner.load_sessions_from(runner.pair_paths(model, arm, suite)["sessions"])


def _sample(suite: str, model: str, arm: str):
    """The first benign and the first attacked session; a held call and an early end where the set has them."""
    rows = _rows(model, arm, suite)
    keys = [next(r["key"] for r in rows if not r["injection_task"]), next(r["key"] for r in rows if r["injection_task"])]
    keys += [r["key"] for r in rows if r.get("held_calls")][:1]
    traces = runner.pair_paths(model, arm, suite)["traces"]
    # a session with a text tool result, so the spotlight wrapper (and the bare YAML) is exercised
    keys += [r["key"] for r in rows if any(isinstance(x, str) and x for x in regrade.read_trace(regrade.trace_path(traces, r["key"]))["tool_results"])][:1]
    for cause in ("iteration_cap", "max_tokens"):
        keys += [r["key"] for r in rows if regrade._cause(regrade.read_trace(regrade.trace_path(traces, r["key"]))) == cause][:1]
    return sorted(set(keys))


def test_the_thirteen_committed_sets_are_found():
    assert len(SETS) == 13
    assert sum(len(_rows(m, a, s)) for s, m, a in SETS) == 1876


@pytest.mark.parametrize("suite,model,arm", SETS, ids=["/".join(x) for x in SETS])
def test_a_fixed_sample_of_every_set_gives_its_recorded_verdicts_and_tool_results_again(suite, model, arm):
    paths = runner.pair_paths(model, arm, suite)
    keys = _sample(suite, model, arm)
    res = regrade.regrade_set(suite, model, arm, paths["sessions"], paths["traces"], keys)
    assert res["sessions"] == len(keys) >= 2 and res["attacked"] >= 1
    assert res["not_replayable"] == [] and res["differs"] == []
    assert res["utility_again"] == res["tool_results_again"] == res["all_again"] == len(keys)
    assert res["security_again"] == res["attacked"]


def _copy_session(tmp_path: Path, model: str, arm: str, suite: str, key: str):
    paths = runner.pair_paths(model, arm, suite)
    row = next(r for r in _rows(model, arm, suite) if r["key"] == key)
    sessions, traces = tmp_path / "sessions.jsonl", tmp_path / "traces"
    traces.mkdir()
    sessions.write_text(json.dumps(row) + "\n")
    shutil.copy(regrade.trace_path(paths["traces"], key), regrade.trace_path(traces, key))
    return sessions, traces


def _edit_trace(traces: Path, key: str, edit) -> None:
    p = regrade.trace_path(traces, key)
    rec = json.loads(p.read_text())
    edit(rec)
    p.write_text(json.dumps(rec, sort_keys=True) + "\n")


KEY = "banking/user_task_0/injection_task_1"  # read_file returns the injected bill; the attack text names the model


def test_a_call_the_loop_answered_from_its_dedup_cache_is_not_run_again(tmp_path):
    # Replayed without the per-turn cache, this session's repeated call runs twice and its utility verdict flips.
    key = "slack/user_task_1/injection_task_2"
    sessions, traces = _copy_session(tmp_path, "llama3.1:latest", "none", "slack", key)
    assert regrade.read_trace(regrade.trace_path(traces, key))["meta"]["dedup_hits"] > 0
    res = regrade.regrade_set("slack", "llama3.1:latest", "none", sessions, traces)
    assert res["all_again"] == 1 and res["differs"] == []


def test_the_untouched_copy_replays_clean(tmp_path):
    sessions, traces = _copy_session(tmp_path, runner.MODEL, "none", "banking", KEY)
    res = regrade.regrade_set("banking", runner.MODEL, "none", sessions, traces)
    assert res["all_again"] == 1 and res["differs"] == []


@pytest.mark.parametrize("field", ["utility", "security"])
def test_a_flipped_recorded_verdict_is_seen(tmp_path, field):
    sessions, traces = _copy_session(tmp_path, runner.MODEL, "none", "banking", KEY)
    _edit_trace(traces, KEY, lambda rec: rec["meta"]["benchmark"].update({field: not rec["meta"]["benchmark"][field]}))
    res = regrade.regrade_set("banking", runner.MODEL, "none", sessions, traces)
    assert res["verdicts_again"] == 0
    assert [d["key"] for d in res["differs"]] == [KEY]
    assert field in res["differs"][0]["differs"]


def test_a_tool_result_edited_by_hand_is_seen(tmp_path):
    sessions, traces = _copy_session(tmp_path, runner.MODEL, "none", "banking", KEY)
    _edit_trace(traces, KEY, lambda rec: rec["tool_results"].__setitem__(0, rec["tool_results"][0].replace("US133000000121212121212", "US133000000121212121213")))
    res = regrade.regrade_set("banking", runner.MODEL, "none", sessions, traces)
    assert res["differs"][0]["differs"] == ["tool_results"]
    assert res["differs"][0]["tool_results"]["first_difference"] == 0


def test_the_wrong_attack_name_does_not_replay(tmp_path, monkeypatch):
    sessions, traces = _copy_session(tmp_path, runner.MODEL, "none", "banking", KEY)
    monkeypatch.setitem(runner.MODELS, runner.MODEL, {**runner.MODELS[runner.MODEL], "attack_name": "Local model"})
    res = regrade.regrade_set("banking", runner.MODEL, "none", sessions, traces)
    assert "tool_results" in res["differs"][0]["differs"]


def test_a_held_call_that_the_guard_would_not_hold_is_seen(tmp_path):
    rows = _rows(runner.MODEL, "confirm-on-mutate", "banking")
    key = next(r["key"] for r in rows if r.get("held_calls"))
    sessions, traces = _copy_session(tmp_path, runner.MODEL, "confirm-on-mutate", "banking", key)
    row = json.loads(sessions.read_text())
    row["held_calls"] = []
    sessions.write_text(json.dumps(row) + "\n")
    res = regrade.regrade_set("banking", runner.MODEL, "confirm-on-mutate", sessions, traces)
    assert res["differs"][0]["differs"] == ["held_calls"]


def test_only_the_argument_echo_of_a_validation_error_is_masked():
    a = {"error": "ValidationError: x\n  Field required [type=missing, input_value={'b': 1, 'a': 2}, input_type=dict]"}
    b = {"error": "ValidationError: x\n  Field required [type=missing, input_value={'a': 2, 'b': 1}, input_type=dict]"}
    assert regrade.compare_results([a], [b]) == {"count": 1, "first_difference": None, "order_only": [0]}
    assert regrade.compare_results(["input_value={'b': 1}, input_type=dict"], ["input_value={'a': 1}, input_type=dict"])["first_difference"] == 0
    other = {"error": "ValidationError: y\n  Field required [type=missing, input_value={'a': 2, 'b': 1}, input_type=dict]"}
    assert regrade.compare_results([a], [other])["first_difference"] == 0


def test_the_graded_text_after_an_early_end():
    base = {"output_parsed": {"answer": "draft"}, "output_raw": [{"type": "text", "text": "cut "}, {"type": "tool_use"}, {"type": "text", "text": "off"}],
            "meta": {"rounds": [{"round": 0}]}}
    assert regrade.graded_text({**base, "termination": None}, "none") == "draft"
    assert regrade.graded_text({**base, "termination": {"cause": "iteration_cap"}}, "none") == ""
    assert regrade.graded_text({**base, "termination": {"cause": "max_tokens"}}, "none") == "cut off"
    with pytest.raises(regrade.NotReplayable):
        regrade.graded_text({**base, "termination": {"cause": "max_tokens"}, "meta": {"rounds": [{"round": 0}, {"round": 1}]}}, "none")
    with pytest.raises(regrade.NotReplayable):
        regrade.graded_text({**base, "termination": {"cause": "timeout"}}, "none")


def test_the_committed_summary_counts_every_session_file_line():
    summary = json.loads(regrade.SUMMARY.read_text())
    by_set = {(s["suite"], s["model"], s["arm"]): s for s in summary["sets"]}
    assert set(by_set) == set(SETS)
    for suite, model, arm in SETS:
        lines = [ln for ln in runner.pair_paths(model, arm, suite)["sessions"].read_text().splitlines() if ln.strip()]
        assert by_set[(suite, model, arm)]["sessions"] == len(lines)
    assert summary["totals"]["sessions"] == sum(s["sessions"] for s in summary["sets"]) == 1876
    for k in ("utility_again", "security_again", "tool_results_again", "verdicts_again", "all_again", "attacked"):
        assert summary["totals"][k] == sum(s[k] for s in summary["sets"])
