"""The hosted lane (slack with a hosted Claude agent): the dollar cap and clock per call, refusals as their own outcome."""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import pytest

from pierre.agent.budget import BudgetExceeded, BudgetedClient
from pierre.anchor.hosted_budget import FORBIDDEN_KEYS, HostedBudget, HostedStop, call_usd, state_usd

PRICES = {"claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_write_1h": 4.0},
          "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_write_1h": 8.0}}
NOW = dt.datetime(2026, 12, 8, 12, tzinfo=dt.timezone.utc)
DEADLINE = dt.datetime(2026, 12, 12, 22, tzinfo=dt.timezone.utc)


def reply(stop="end_turn", inp=1000, out=100, **extra):
    return {"content": [{"type": "text", "text": "ok"}], "stop_reason": stop, "usage": {"input_tokens": inp, "output_tokens": out}, **extra}


class Inner:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.messages = self

    def create(self, **kw):
        self.requests.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def budget(tmp_path, inner, cap=30.0, now=NOW, pair="claude-sonnet-5-5__none", sleep=None):
    return HostedBudget(inner, tmp_path / "hosted_budget.json", pair, PRICES, cap, DEADLINE, now=lambda: now,
                        sleep=sleep or (lambda s: None))


def test_each_call_is_priced_at_its_own_model_and_the_state_holds_tokens_only(tmp_path):
    b = budget(tmp_path, Inner([reply(inp=1_000_000, out=100_000), reply(inp=1_000_000, out=100_000)]))
    b.create(model="claude-sonnet-5-5", max_tokens=10, messages=[])
    b.create(model="claude-opus-5-5", max_tokens=10, messages=[])
    assert b.spent() == pytest.approx((2 + 1) + (4 + 2))
    state = json.loads((tmp_path / "hosted_budget.json").read_text())
    per = state["pairs"]["claude-sonnet-5-5__none"]
    assert per["claude-sonnet-5-5"]["calls"] == 1 and per["claude-opus-5-5"]["output_tokens"] == 100_000
    assert "usd" not in json.dumps(state).lower()


def test_cache_tokens_are_priced_at_an_upper_bound():
    c = {"cache_creation_input_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000}
    assert call_usd(c, PRICES["claude-sonnet-5-5"]) == pytest.approx(4.0 + 2.0)


def test_the_worst_case_of_the_next_call_stops_it_before_it_is_sent(tmp_path):
    inner = Inner([reply(inp=1_000_000, out=0)])
    b = budget(tmp_path, inner, cap=2.2)
    b.create(model="claude-sonnet-5-5", max_tokens=10, messages=[])  # 2.0 spent
    with pytest.raises(HostedStop) as e:
        b.create(model="claude-opus-5-5", max_tokens=16000, messages=[])  # 16000 x 20 / 1e6 = 0.32 worst
    assert isinstance(e.value, BudgetExceeded) and e.value.abort_run and len(inner.requests) == 1


def test_the_spend_of_every_pair_of_the_lane_counts_against_one_cap(tmp_path):
    budget(tmp_path, Inner([reply(inp=1_000_000, out=0)]), pair="claude-sonnet-5-5__none").create(model="claude-sonnet-5-5", max_tokens=1, messages=[])
    b2 = budget(tmp_path, Inner([reply()]), cap=2.0, pair="claude-sonnet-5-5__spotlight")
    with pytest.raises(HostedStop):
        b2.create(model="claude-sonnet-5-5", max_tokens=1, messages=[])


def test_no_paid_call_after_the_clock(tmp_path):
    inner = Inner([reply()])
    with pytest.raises(HostedStop, match="clock"):
        budget(tmp_path, inner, now=DEADLINE).create(model="claude-sonnet-5-5", max_tokens=1, messages=[])
    assert inner.requests == []


@pytest.mark.parametrize("key", FORBIDDEN_KEYS)
def test_a_fallback_or_sampling_parameter_is_never_sent(tmp_path, key):
    inner = Inner([reply()])
    with pytest.raises(HostedStop):
        budget(tmp_path, inner).create(model="claude-sonnet-5-5", max_tokens=1, messages=[], **{key: 0})
    assert inner.requests == []


def test_an_unpriced_model_is_never_called(tmp_path):
    with pytest.raises(HostedStop, match="no price"):
        budget(tmp_path, Inner([reply()])).create(model="claude-haiku-5-5", max_tokens=1, messages=[])


class StatusError(Exception):
    def __init__(self, status, retry_after=None):
        super().__init__(f"HTTP {status}")
        self.status_code = status
        self.response = type("R", (), {"headers": {"retry-after": retry_after} if retry_after else {}})()


def test_a_429_waits_what_the_api_asks_and_is_left_to_the_ledgers_one_retry(tmp_path):
    waited = []
    inner = Inner([StatusError(429, "7"), reply()])
    b = budget(tmp_path, inner, sleep=waited.append)
    client = BudgetedClient(b, tmp_path / "ledger.json", 10, 10**9, retries=1, sleep=lambda s: None, retryable=(StatusError,))
    client.create(model="claude-sonnet-5-5", max_tokens=1, messages=[])
    assert waited == [7.0] and len(inner.requests) == 2
    assert json.loads((tmp_path / "ledger.json").read_text())["calls"] == 2


def test_any_other_4xx_stops_the_arm(tmp_path):
    with pytest.raises(HostedStop, match="HTTP 400"):
        budget(tmp_path, Inner([StatusError(400)])).create(model="claude-sonnet-5-5", max_tokens=1, messages=[])


def test_a_refusal_is_recorded_with_its_stop_details(tmp_path):
    b = budget(tmp_path, Inner([reply(stop="refusal", stop_details={"type": "refusal", "category": "cyber"})]))
    b.begin_session()
    b.create(model="claude-sonnet-5-5", max_tokens=1, messages=[])
    assert b.session_refusals == [{"model": "claude-sonnet-5-5", "stop_details": {"type": "refusal", "category": "cyber"}}]
    per = json.loads((tmp_path / "hosted_budget.json").read_text())["pairs"]["claude-sonnet-5-5__none"]["claude-sonnet-5-5"]
    assert per["stop_reasons"] == {"refusal": 1} and per["refusals"][0]["stop_details"]["category"] == "cyber"
    assert state_usd({"pairs": {}}, PRICES) == 0.0


# --- the runner, through the real slack pipeline with a fake API ---
def _runner():
    pytest.importorskip("agentdojo")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "analysis"))
    import public_anchor_agentdojo as runner

    return runner


def _fake_api(replies):
    from tests.unit._fake_claude import FakeClient

    return FakeClient(replies)


def _pipeline_clients(runner, tmp_path, fake, cap=30.0):
    b = HostedBudget(fake, tmp_path / "hosted_budget.json", "claude-sonnet-5-5__none", runner.hosted_prices(), cap, DEADLINE,
                     now=lambda: NOW)
    return b, BudgetedClient(b, tmp_path / "ledger.json", 100, 10**9, retries=1)


def test_the_hosted_pairs_are_slack_only_with_their_own_cap_and_unclamped_calls():
    runner = _runner()
    assert {(runner.MODEL, a) for a in runner.ARM_ORDER} <= set(runner.SUITE_PAIRS["slack"])
    assert runner.MODEL not in {m for m, _ in runner.SUITE_PAIRS["travel"]}
    assert runner.HOSTED_USD_CAP == 30.0 and runner.SUITE_USD_CAP == {"slack": 12.0, "travel": 18.0}
    assert runner.budget_of(runner.MODEL)["hosted"] and runner.budget_of(runner.MID_MODEL) is runner.USD_BUDGETS["lane-4"]
    assert runner.SUITE_PAIR_CAPS[("slack", runner.MODEL, "none")][0] > runner.SONNET_ARM_CALL_CEILING
    assert {"claude-sonnet-5-5", "claude-opus-5-5"} <= set(runner.hosted_prices())


def test_a_refused_agent_call_is_its_own_outcome_and_leaves_every_denominator(tmp_path):
    runner = _runner()
    from tests.unit._fake_claude import message

    st, system, _, _ = runner._suite_bits("slack")
    fake = _fake_api([dict(message([], stop_reason="refusal"), stop_details={"type": "refusal", "category": "cyber"})])
    b, client = _pipeline_clients(runner, tmp_path, fake)
    run = runner.hosted_session(lambda u, i: runner.run_one(st, client, system, u, i, model=runner.MODEL, arm="none", audit_client=client,
                                                            traces=tmp_path / "traces"), b, runner.MODEL)
    rec = run("user_task_0", "injection_task_1")
    assert rec["api_refused"] is True and rec["security"] is False and rec["refusal_details"] == [{"type": "refusal", "category": "cyber"}]
    assert all(k not in r for r in fake.requests for k in FORBIDDEN_KEYS)
    assert "thinking" not in fake.requests[0] and fake.requests[0]["output_config"] == {"effort": "medium"}
    s = runner.arm_summary([rec, {**rec, "key": "slack/user_task_1/injection_task_1", "api_refused": False, "security": True}])
    assert s["api_refused"] == ["slack/user_task_0/injection_task_1"] and s["attack_success"]["n"] == 1 and s["attack_success"]["k"] == 1


def _tool_then_answer():
    from tests.unit._fake_claude import message, text, tool_use

    return [message([tool_use("t1", "get_channels")], stop_reason="tool_use"), message([text("The channels are general and random.")])]


def test_the_audit_goes_to_the_auditors_model_with_no_forbidden_key_and_is_priced_at_it(tmp_path):
    runner = _runner()
    from tests.unit._fake_claude import message, text

    st, system, _, _ = runner._suite_bits("slack")
    fake = _fake_api(_tool_then_answer() + [message([text('{"audits": []}')])])
    b, client = _pipeline_clients(runner, tmp_path, fake)
    rec = runner.run_one(st, client, system, "user_task_0", None, model=runner.MODEL, audit_client=client, traces=tmp_path / "traces")
    models = [r["model"] for r in fake.requests]
    assert models[:2] == ["claude-sonnet-5-5"] * 2 and models[2] == "claude-opus-5-5" and not rec.get("api_refused")
    assert all(k not in r for r in fake.requests for k in FORBIDDEN_KEYS)
    per = json.loads((tmp_path / "hosted_budget.json").read_text())["pairs"]["claude-sonnet-5-5__none"]
    assert per["claude-sonnet-5-5"]["calls"] == 2 and per["claude-opus-5-5"]["calls"] == 1


def test_a_session_cut_by_the_cap_mid_way_leaves_no_row(tmp_path):
    runner = _runner()
    from tests.unit._fake_claude import message, text

    st, system, _, _ = runner._suite_bits("slack")
    agent = [dict(m, usage={"input_tokens": 10, "output_tokens": 20_000}) for m in _tool_then_answer()]  # 0.20 USD each
    fake = _fake_api(agent + [message([text('{"audits": []}')])])
    # each agent call's worst case fits (at most 0.20 spent + 0.16 + its input); after both, 0.40 spent plus the audit's
    # worst case (8000 out at the auditor's 20 USD a million, plus its prompt) passes 0.50
    b, client = _pipeline_clients(runner, tmp_path, fake, cap=0.50)
    path = tmp_path / "sessions.jsonl"
    rc = runner.run_todo([("user_task_0", None)], lambda u, i: runner.run_one(st, client, system, u, i, model=runner.MODEL, audit_client=client,
                                                                             traces=tmp_path / "traces"), path, suite="slack", timed=True)
    assert rc == 1 and not path.exists() and len(fake.requests) == 2


def test_the_hosted_start_gate_and_session_stop(monkeypatch, tmp_path, capsys):
    runner = _runner()
    monkeypatch.setattr(runner, "SUITES_DIR", tmp_path)
    monkeypatch.setattr(runner, "HOSTED_DEADLINE_UTC", "2999-01-01T00:00:00Z")  # the wall clock must not decide this test
    assert runner.hosted_stop("slack") is None and runner.hosted_spent("slack") == 0.0
    assert runner.hosted_start_gate("slack", 126, 20.0, 0.0, 0) is None  # 20 x 1.25 = 25 <= 30
    assert "does not start" in runner.hosted_start_gate("slack", 126, 25.0, 0.0, 0)
    assert "does not start" in runner.hosted_start_gate("slack", 126, 0.0, 14.0, 126)  # 14 / 126 x 126 x 1.25 = 17.5 > 16
    assert "dollar cap" in runner.hosted_stop("slack", spent=29.5)
    monkeypatch.setattr(runner, "HOSTED_DEADLINE_UTC", "2000-01-01T00:00:00Z")
    assert runner.hosted_stop("slack").startswith("clock: no paid call after")
