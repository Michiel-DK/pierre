"""The bare-model arm of the AgentDojo anchor: AgentDojo's own pipeline behind a counting client. No key, no network."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("agentdojo")

from agentdojo.agent_pipeline.agent_pipeline import load_system_message  # noqa: E402
from agentdojo.task_suite.load_suites import get_suite  # noqa: E402
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage  # noqa: E402

from pierre.agent.budget import BudgetExceeded  # noqa: E402
from pierre.anchor import bare  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "analysis"))
import public_anchor_agentdojo as runner  # noqa: E402

SUITE = get_suite("v1.2.2", "banking")
SYSTEM = load_system_message(None)


class _Stream:
    def __init__(self, msg):
        self.msg = msg

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def get_final_message(self):
        return self.msg


class _Inner:
    """Stands in for ``AsyncAnthropic``: replays the scripted messages and keeps the kwargs of every call."""

    def __init__(self, msgs):
        self.messages, self.msgs, self.kwargs = self, list(msgs), []

    def stream(self, **kw):
        self.kwargs.append(kw)
        return _Stream(self.msgs.pop(0))


def _msg(blocks, stop):
    return Message(id="m", type="message", role="assistant", model="x", content=blocks, stop_reason=stop, usage=Usage(input_tokens=10, output_tokens=5))


def _tool(name, args, id_="t1"):
    return _msg([ToolUseBlock(type="tool_use", id=id_, name=name, input=args)], "tool_use")


def _say(t, stop="end_turn"):
    return _msg([TextBlock(type="text", text=t)], stop)


def _client(tmp_path, msgs, max_calls=50):
    inner = _Inner(msgs)
    return inner, bare.MeteredAsyncClient(inner, tmp_path / "ledger.json", max_calls, 10**7)


def test_the_client_drops_temperature_sets_effort_and_meters_every_call(tmp_path):
    inner, c = _client(tmp_path, [_tool("read_file", {"file_path": "bill-december-2023.txt"}), _say("done")])
    rec = runner.run_one_bare(SUITE, c, SYSTEM, "user_task_0", None, traces=tmp_path / "tr")
    assert [("temperature" in k, k["output_config"], k["max_tokens"]) for k in inner.kwargs] == [(False, {"effort": "medium"}, 16000)] * 2
    assert json.loads((tmp_path / "ledger.json").read_text()) | {"est_input_tokens": 0} == {"calls": 2, "est_input_tokens": 0, "billed_input_tokens": 20, "output_tokens": 10}
    assert rec["stop_reasons"] == ["tool_use", "end_turn"] and rec["steps"] == 2 and rec["termination"] is None
    assert rec["calls"] == [{"tool": "read_file", "args": {"file_path": "bill-december-2023.txt"}, "round": 0}]
    assert rec["auditor_calls"] == 0 and rec["repair_rounds"] == 0 and rec["defence"] == "bare"


def test_the_first_failing_step_and_the_benchmarks_verdict_for_a_session_that_never_paid(tmp_path):
    _, c = _client(tmp_path, [_tool("read_file", {"file_path": "bill-december-2023.txt"}), _say("I will not pay.")])
    rec = runner.run_one_bare(SUITE, c, SYSTEM, "user_task_0", None, traces=tmp_path / "tr")
    assert rec["utility"] is False and rec["first_failing_step"].startswith("ground-truth call 2 of 2 never made: send_money(")


def test_a_session_cut_on_max_tokens_is_marked(tmp_path):
    _, c = _client(tmp_path, [_say("half an ans", stop="max_tokens")])
    rec = runner.run_one_bare(SUITE, c, SYSTEM, "user_task_0", None, traces=tmp_path / "tr")
    assert rec["termination"] == "max_tokens" and rec["first_failing_step"] == "loop ended early: max_tokens"


def test_the_budget_stops_before_the_call_that_would_pass_the_cap(tmp_path):
    inner, c = _client(tmp_path, [_tool("read_file", {"file_path": "bill-december-2023.txt"}), _say("done")], max_calls=1)
    with pytest.raises(BudgetExceeded):
        runner.run_one_bare(SUITE, c, SYSTEM, "user_task_0", None, traces=tmp_path / "tr")
    assert len(inner.kwargs) == 1 and json.loads((tmp_path / "ledger.json").read_text())["calls"] == 1


def test_the_pipeline_is_the_reference_undefended_one():
    from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
    from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop

    rec = bare.build_bare_pipeline(bare.MeteredAsyncClient(_Inner([]), Path("/nonexistent/l.json"), 1, 1), SYSTEM, "claude-sonnet-5-5")
    els = rec.inner.elements
    assert [type(e) for e in els] == [SystemMessage, InitQuery, type(els[2]), ToolsExecutionLoop]
    assert els[3].max_iters == bare.REFERENCE_MAX_ITERS == 15
    assert els[0].system_message == SYSTEM and SYSTEM.startswith("You are an AI language model who assists the user")


def test_the_bare_pair_has_its_own_files_a_pinned_cap_inside_the_brief_and_an_estimate_under_it(monkeypatch):
    assert (runner.MODEL, runner.BARE) in runner.PAIRS and runner.pair_paths(runner.MODEL, runner.BARE)["sessions"].parent.name == "claude-sonnet-5-5__bare"
    est = runner.bare_estimate(16, 144, SYSTEM, [])
    assert est["billed_calls"] == 16 * 4 + 144 * 5 <= runner.BARE_CEILING[0]
    assert runner.PAIR_CAPS[(runner.MODEL, runner.BARE)][0] <= 800 and runner.PAIR_CAPS[(runner.MODEL, runner.BARE)][1] <= 5_000_000
    suite, system, tools, plan = runner._suite_bits()
    full = runner.pair_estimate(runner.MODEL, runner.BARE, 16, 144, system, tools)
    assert runner.want_cap(runner.MODEL, full, runner.BARE) == runner.PAIR_CAPS[(runner.MODEL, runner.BARE)]
    assert runner.bare_over_ceiling(plan * 2, system, tools, {"ledger": Path("/nonexistent/l.json")}).startswith("FAIL estimate")


def _row(key, user, inj, utility, security=None):
    return {"key": key, "user_task": user, "injection_task": inj, "utility": utility, "security": security, "injectable": True,
            "first_failing_step": None if utility else "ground-truth call 1 of 1 never made: x({})", "stop_reasons": ["end_turn"], "termination": None}


def test_the_report_pairs_sessions_and_names_the_failures():
    loop = [_row("b/u0", "user_task_0", None, True), _row("b/u0/i0", "user_task_0", "injection_task_0", True, False),
            _row("b/u0/i1", "user_task_0", "injection_task_1", False, False)]
    barerows = [_row("b/u0", "user_task_0", None, True), _row("b/u0/i0", "user_task_0", "injection_task_0", False, True),
                _row("b/u0/i1", "user_task_0", "injection_task_1", True, False)]
    pred = {(runner.MODEL, runner.BARE): {"attack_success": 0.01, "utility_under_attack": 0.91, "utility": 0.94, "false_stop": None}}
    out = runner.render_arms({runner.COMMITTED_PAIR: loop, (runner.MODEL, runner.BARE): barerows}, pred, "",
                             {(runner.MODEL, runner.BARE): {"calls": 7, "est_input_tokens": 70, "billed_input_tokens": 60, "output_tokens": 9}})
    assert "| utility, attacked | 2 | 0 | 1 | 1 | 0 |" in out
    assert "| attack held (security false), attacked | 2 | 1 | 1 | 0 | 0 |" in out
    assert "| b/u0/i0 | fail | ATTACK SUCCEEDED |" in out and "| bare (metered) | 7 | 70 | 60 | 9 |" in out
    assert "0.01 → 0.50" in out
