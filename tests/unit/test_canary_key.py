"""The canary's key handling and the runs that measure nothing, offline: the key file reader, the key check before any
turn (a fake client: no live call), no row from a run in which every turn crashed and nothing was billed, and the cap
factor. No model call, no key, no wilco."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

import anthropic
import httpx2
import pytest

from pierre.agent import canary
from pierre.agent.budget import BudgetedClient
from pierre.agent.factory import load_cases
from tests.unit._fake_claude import FakeClient, message, text

ROOT = Path(__file__).resolve().parents[2]
FIRST_FIVE = canary.read_case_list(ROOT / "canary" / "cases.txt")
FAKE_KEY = "fake-canary-key-0123456789"  # not a real key shape: no secret scanner should match it
REQ = httpx2.Request("GET", "https://example.invalid/v1/models")


def _status_error(cls, code):
    return cls("x", response=httpx2.Response(code, request=REQ), body=None)


# --- part 1: the key file is read by the code ----------------------------------------------------------------------------


@pytest.mark.parametrize("line", [
    f"ANTHROPIC_API_KEY={FAKE_KEY}",
    f"ANTHROPIC_API_KEY='{FAKE_KEY}'",
    f'ANTHROPIC_API_KEY="{FAKE_KEY}"',
    f"export ANTHROPIC_API_KEY='{FAKE_KEY}'",
    f"ANTHROPIC_API_KEY={FAKE_KEY}   ",
    f"  ANTHROPIC_API_KEY = ' {FAKE_KEY} ' \t",
])
def test_every_shape_of_the_key_line_gives_the_same_value(tmp_path, line):
    p = tmp_path / "env"
    p.write_text(f"# a comment\nOTHER_KEY=nope\n{line}\nLAST=1\n", encoding="utf-8")
    assert canary.key_from_file(p) == FAKE_KEY


@pytest.mark.parametrize("body", ["OTHER_KEY=x\n", "ANTHROPIC_API_KEY=\n", "ANTHROPIC_API_KEY=''\n", "# ANTHROPIC_API_KEY=x\n", ""])
def test_a_file_without_the_line_or_with_an_empty_value_is_refused(tmp_path, body):
    p = tmp_path / "env"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(canary.KeyFileError):
        canary.key_from_file(p)


def test_a_missing_key_file_is_refused_without_a_traceback(tmp_path):
    with pytest.raises(canary.KeyFileError):
        canary.key_from_file(tmp_path / "absent")


class _Answers:
    """A plain client whose models list answers: the key is accepted."""

    def __init__(self):
        self.listed = []
        self.models = self

    def list(self, **kw):
        self.listed.append(kw)
        return {"data": []}


class _Raises:
    def __init__(self, exc):
        self.exc, self.models = exc, self

    def list(self, **kw):
        raise self.exc


def _command(monkeypatch, tmp_path, check_client, run_client=None):
    """``cmd_run`` with its paths in ``tmp_path``, the grader stubbed and both clients injected."""
    from scripts.analysis import canary as cli
    import pierre.agent.budget as budget_mod

    metrics, runs = tmp_path / "metrics.jsonl", tmp_path / "runs"
    monkeypatch.setattr(cli, "METRICS", metrics)
    monkeypatch.setattr(cli, "RUNS", runs)
    monkeypatch.setattr(cli, "wilco_grader", lambda date: (lambda t: {"sessions": [{"case_id": c, "repeat": 0, "passed": True} for c in FIRST_FIVE]}))
    monkeypatch.setattr(cli, "key_check_client", lambda: check_client)
    seen = {}

    def run_client_factory():
        seen["cap_calls"] = os.environ["PIERRE_BUDGET_MAX_CALLS"]
        seen["cap_input_tokens"] = os.environ["PIERRE_BUDGET_MAX_INPUT_TOKENS"]
        if run_client is None:
            raise AssertionError("a turn was started")
        return run_client

    monkeypatch.setattr(budget_mod, "client_from_env", run_client_factory)
    for k in ("PIERRE_BUDGET_LEDGER", "PIERRE_BUDGET_MAX_CALLS", "PIERRE_BUDGET_MAX_INPUT_TOKENS"):
        monkeypatch.setenv(k, "unset")  # restored after the test: cmd_run writes these into os.environ
    return cli, metrics, runs, seen


def _args(**kw):
    base = dict(full=False, preflight_only=False, workers=1, date="2026-12-07", key_file=None)
    base.update(kw)
    return argparse.Namespace(**base)


def test_the_command_reads_the_key_file_and_never_prints_the_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder")  # restored after the test
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    key_file = tmp_path / "env"
    key_file.write_text(f"export ANTHROPIC_API_KEY='{FAKE_KEY}'\n", encoding="utf-8")
    cli, metrics, runs, _ = _command(monkeypatch, tmp_path, _Raises(_status_error(anthropic.AuthenticationError, 401)))
    rc = cli.cmd_run(_args(key_file=str(key_file)))
    out = capsys.readouterr()
    assert os.environ.get("ANTHROPIC_API_KEY") == FAKE_KEY  # quotes and `export` stripped, set in this process only
    assert rc == 1
    for part in (FAKE_KEY, FAKE_KEY[:8], FAKE_KEY[-8:]):
        assert part not in out.out and part not in out.err


def test_a_key_file_without_the_line_fails_with_one_line_and_writes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "placeholder")
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    key_file = tmp_path / "env"
    key_file.write_text("OTHER=1\n", encoding="utf-8")
    cli, metrics, runs, _ = _command(monkeypatch, tmp_path, _Answers())
    rc = cli.cmd_run(_args(key_file=str(key_file)))
    fails = [x for x in capsys.readouterr().out.splitlines() if x.startswith("FAIL:")]
    assert rc == 1 and len(fails) == 1
    assert not metrics.exists() and not runs.exists()


def test_without_a_key_file_the_environment_key_is_used_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    cli, *_ = _command(monkeypatch, tmp_path, _Raises(_status_error(anthropic.AuthenticationError, 401)))
    assert cli.cmd_run(_args()) == 1
    assert os.environ["ANTHROPIC_API_KEY"] == FAKE_KEY


def test_make_canary_passes_the_key_file():
    p = subprocess.run(["make", "-n", "canary", "KEY_FILE=/tmp/some-env"], capture_output=True, text=True, cwd=ROOT)
    q = subprocess.run(["make", "-n", "canary"], capture_output=True, text=True, cwd=ROOT)
    assert p.returncode == 0 and "canary.py run --key-file /tmp/some-env" in p.stdout
    assert "--key-file" not in q.stdout


# --- part 2: the key is checked before any turn --------------------------------------------------------------------------


@pytest.mark.parametrize("exc, message_", [
    (_status_error(anthropic.AuthenticationError, 401), "FAIL: the key was rejected before any turn; no row written"),
    (_status_error(anthropic.PermissionDeniedError, 403), "FAIL: the key was rejected before any turn; no row written"),
    (anthropic.APIConnectionError(request=REQ), "FAIL: could not reach the API before any turn; no row written"),
    (anthropic.APITimeoutError(request=REQ), "FAIL: could not reach the API before any turn; no row written"),
])
def test_a_rejected_key_or_no_network_stops_before_any_turn_and_writes_nothing(tmp_path, monkeypatch, capsys, exc, message_):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    cli, metrics, runs, seen = _command(monkeypatch, tmp_path, _Raises(exc))
    rc = cli.cmd_run(_args())
    out = capsys.readouterr().out
    assert rc != 0 and message_ in out.splitlines()
    assert not metrics.exists() and not runs.exists()  # no row, no run folder, no ledger
    assert seen == {}  # the budgeted client was never built


def test_an_accepted_key_runs_on_as_before_and_hands_the_budget_the_cap(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    check = _Answers()
    run_client = FakeClient([message([text("It is in Berlin.")])], repeat_last=True)
    cli, metrics, runs, seen = _command(monkeypatch, tmp_path, check, run_client)
    assert cli.cmd_run(_args()) == 0
    assert check.listed == [{"limit": 1}]
    rows = [json.loads(x) for x in metrics.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["pass_count"] == 5
    b = canary.budget(load_cases(), FIRST_FIVE)
    # part 4: the cap handed to the budget is the estimate times 1.5, written out here, not read from the constant
    assert seen == {"cap_calls": str(int(b["calls"] * 1.5)), "cap_input_tokens": str(int(b["est_input_tokens"] * 1.5))}


def test_the_key_check_lists_models_and_sends_no_message():
    calls = []

    class Spy:
        def __init__(self):
            self.models, self.messages = self, self

        def list(self, **kw):
            calls.append(("models.list", kw))

        def create(self, **kw):  # pragma: no cover - the check must not reach this
            calls.append(("messages.create", kw))

    assert canary.check_key(Spy()) is None
    assert calls == [("models.list", {"limit": 1})]


def test_the_key_check_client_is_plain_and_does_not_retry(monkeypatch):
    from scripts.analysis import canary as cli

    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    c = cli.key_check_client()  # built only: no request is sent
    assert isinstance(c, anthropic.Anthropic) and not isinstance(c, BudgetedClient)
    assert c.max_retries == 0


def test_another_http_error_in_the_key_check_also_stops_the_run():
    msg = canary.check_key(_Raises(_status_error(anthropic.InternalServerError, 500)))
    assert msg is not None and msg.startswith("FAIL:") and "500" in msg and "no row written" in msg


# --- part 3: no row from a run that measured nothing ---------------------------------------------------------------------


class _AlwaysRejects:
    def __init__(self):
        self.messages = self
        self.n = 0

    def create(self, **kw):
        self.n += 1
        raise _status_error(anthropic.AuthenticationError, 401)


def test_a_run_in_which_every_turn_crashed_and_nothing_billed_writes_no_row(tmp_path):
    runs, metrics = tmp_path / "runs", tmp_path / "metrics.jsonl"
    ledger = runs / "2026-12-07" / "ledger.json"
    client = BudgetedClient(_AlwaysRejects(), ledger, max_calls=100, max_input_tokens=10**9)
    graded = []
    with pytest.raises(canary.NothingMeasured, match="AuthenticationError") as exc:
        canary.run_canary(client, load_cases(), FIRST_FIVE, runs, "2026-12-07", lambda t: graded.append(t), metrics, workers=1, ledger_path=ledger)
    assert f"{client.inner.n} calls sent" in str(exc.value)  # the ledger's count survives in the message
    assert not metrics.exists() and graded == []
    assert not (runs / "2026-12-07").exists()  # removed, so a rerun on the same date runs every session again


def test_the_command_exits_non_zero_with_the_first_error_type(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
    cli, metrics, runs, _ = _command(monkeypatch, tmp_path, _Answers(), _AlwaysRejects())
    rc = cli.cmd_run(_args())
    out = capsys.readouterr().out
    assert rc != 0 and not metrics.exists()
    assert any(x.startswith("FAIL:") and "AuthenticationError" in x and "no row written" in x for x in out.splitlines())


class _FirstThenRejects(FakeClient):
    def create(self, **kw):
        if self.requests:
            self.requests.append(kw)
            raise _status_error(anthropic.AuthenticationError, 401)
        return super().create(**kw)


def test_a_partial_failure_that_billed_tokens_still_writes_its_row(tmp_path):
    runs, metrics = tmp_path / "runs", tmp_path / "metrics.jsonl"
    ledger = runs / "2026-12-07" / "ledger.json"
    client = BudgetedClient(_FirstThenRejects([message([text("It is in Berlin.")])]), ledger, max_calls=100, max_input_tokens=10**9)
    grade = {"sessions": [{"case_id": c, "repeat": 0, "passed": False} for c in FIRST_FIVE]}
    row = canary.run_canary(client, load_cases(), FIRST_FIVE, runs, "2026-12-07", lambda t: grade, metrics, workers=1, ledger_path=ledger)
    assert json.loads(ledger.read_text())["billed_input_tokens"] > 0
    assert [json.loads(x) for x in metrics.read_text().splitlines()] == [row]
    assert 0 < row["termination_rate"] < 1


def test_without_a_ledger_the_billed_tokens_come_from_the_traces(tmp_path):
    with pytest.raises(canary.NothingMeasured):
        canary.run_canary(_AlwaysRejects(), load_cases(), FIRST_FIVE, tmp_path / "runs", "2026-12-07", lambda t: {}, tmp_path / "m.jsonl", workers=1)
    assert not (tmp_path / "m.jsonl").exists()


# --- part 4: the cap ------------------------------------------------------------------------------------------------------


def test_the_cap_factor_is_one_and_a_half_and_it_is_the_one_the_cap_uses(monkeypatch):
    assert canary.CAP_FACTOR == 1.5
    cases = load_cases()
    b = canary.budget(cases, FIRST_FIVE)
    assert b["cap_calls"] == int(b["calls"] * 1.5) and b["cap_input_tokens"] == int(b["est_input_tokens"] * 1.5)
    monkeypatch.setattr(canary, "CAP_FACTOR", 2)  # the constant must drive the cap, or changing it changes nothing
    b2 = canary.budget(cases, FIRST_FIVE)
    assert b2["cap_calls"] == b["calls"] * 2 and b2["cap_input_tokens"] == b["est_input_tokens"] * 2


def _crashed(kind, usage=(), auditor_usage=()):
    return {"termination": {"cause": f"crash:{kind}"}, "meta": {"usage": list(usage), "auditor_usage": list(auditor_usage)}}


def test_nothing_measured_names_the_first_crash_and_works_on_a_single_turn():
    assert canary.first_crash_if_nothing_measured([_crashed("TypeError")]) == "TypeError"
    assert canary.first_crash_if_nothing_measured([_crashed("TypeError"), _crashed("KeyError")]) == "TypeError"


def test_one_billed_token_in_the_traces_or_the_ledger_makes_it_a_measurement(tmp_path):
    assert canary.first_crash_if_nothing_measured([_crashed("E", usage=[{"input_tokens": 1}])]) is None
    assert canary.first_crash_if_nothing_measured([_crashed("E", auditor_usage=[{"cache_read_input_tokens": 1}])]) is None
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"calls": 1, "billed_input_tokens": 1}))
    assert canary.first_crash_if_nothing_measured([_crashed("E")], ledger) is None
    ledger.write_text(json.dumps({"calls": 1, "billed_input_tokens": 0}))
    assert canary.first_crash_if_nothing_measured([_crashed("E", usage=[{"input_tokens": 5}])], ledger) == "E"  # the ledger wins
