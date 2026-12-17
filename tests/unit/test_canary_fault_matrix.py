"""Every way the canary's agent can fail, run once through the whole alert path: the run, the row, the check, the exit codes.

Each fault is produced by a scripted client (a test double, ``_fake_claude.FakeClient`` with per-case rules; no recording,
no model call) wrapped in the real ``BudgetedClient`` (so retries and the billed-token ledger are the real ones), and a fake
grader. The SDK's own exception classes (``APITimeoutError``, ``RateLimitError``, ``InternalServerError``,
``AuthenticationError``) are raised, built offline. Each run goes through ``scripts/analysis/canary.py``'s ``cmd_run`` (key
check, cap, ``run_canary``), then ``scripts/analysis/canary_check.py`` runs as a subprocess on the same metrics file with the
committed ``canary/thresholds.json``.

The series before each fault: seven rows, each a copy of one healthy scripted run, so the pass and cost rules have a full
baseline. The fake grader mirrors the committed series: ``disambiguate-tessaly`` always fails, so the healthy pass count is
4 of 5 and the pass rule (drop 2 below the median) fires at 2 or fewer, on two runs in a row. Like wilco, the grader fails a
session whose trace has a turn with a ``termination`` (``trace.py``: a repair cap is not one).

``FAULTS`` pins what the code does today, right or not. ``silent_faults()`` (derived from it) is the list in ``canary/README.md``.

The days after: ``FOLLOW`` pins, for every fault whose fault day writes a row, the 8 healthy runs after the fault's last
day (7 healthy rows before it, 8 after, so the faulty row is in every one of the next runs' 7-row baselines and then
leaves). A healthy run's row does not depend on the date or on the rows before it, so a following day appends a copy of
the healthy row (the test checks that a healthy day run through the command gives that row) and the check runs in process
(``canary_check.main``, the same code as the subprocess, without the interpreter start). ``later_day_faults()`` (derived
from ``FAULTS`` and ``FOLLOW``) is the second list in ``canary/README.md``.
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import anthropic
import httpx
import pytest

from pierre.agent import canary
from pierre.agent.factory import case_inputs, load_cases
from tests.unit._fake_claude import FakeClient, text, tool_use

ROOT = Path(__file__).resolve().parents[2]
FIVE = canary.read_case_list(ROOT / "canary" / "cases.txt")
AGENT_MODEL = canary.MODEL  # priced, so the cost rule runs
AUDIT_MODEL = "claude-opus-5-5"  # the auditor's fixed model, also priced
ALWAYS_FAILS = "disambiguate-tessaly"  # as in every committed row (canary/README.md, "Which case failed")
TARGET = "hq-and-ticket-quillmoor-paraphrase"  # a one-turn case that passes in the healthy run
SEED_DATES = ["2026-11-23", "2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01"]
DAYS = ["2026-12-02", "2026-12-03"]
FOLLOW_DATES = ["2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15"]
NEW_MODEL = "claude-sonnet-5-5-20261202"  # an id the API could return after a release; it has no price row
_REQ = httpx.Request("POST", "https://api.invalid/v1/messages")


def _timeout() -> Exception:
    return anthropic.APITimeoutError(request=_REQ)


def _rate_limit() -> Exception:
    return anthropic.RateLimitError("rate limited", response=httpx.Response(429, request=_REQ), body=None)


def _server_error() -> Exception:
    return anthropic.InternalServerError("server error", response=httpx.Response(500, request=_REQ), body=None)


def _auth_error() -> Exception:
    return anthropic.AuthenticationError("invalid key", response=httpx.Response(401, request=_REQ), body=None)


# --- the scripted client ---------------------------------------------------------------------------------------------------

_TAG = re.compile(r"\[case ([a-z0-9-]+) turn (\d+)\]")


class ScriptedFaultClient(FakeClient):
    """The repair tests' ``FakeClient``, answering by rule instead of a fixed list: per (case, turn) for the agent, and per
    (case, turn) for the claim auditor (routed by the tag the agent's answer carries). Healthy agent turn: one
    ``lookup_firm`` call, then an answer; healthy audit: one verified claim."""

    def __init__(self, agent: Dict[Tuple[str, int], str], auditor: Dict[Tuple[str, int], str], model: str, usage_factor: int):
        super().__init__([])
        self.agent, self.auditor, self.model, self.factor = agent, auditor, model, usage_factor
        self.inputs = {t: (c["id"], i) for c in load_cases().values() if c["id"] in FIVE for i, t in enumerate(case_inputs(c))}
        self.ids = itertools.count()

    def _msg(self, content: List[Dict[str, Any]], stop: str, model: str, tokens: Tuple[int, int]) -> Dict[str, Any]:
        return {"id": "msg_fake", "type": "message", "role": "assistant", "model": model, "content": content, "stop_reason": stop,
                "usage": {"input_tokens": tokens[0] * self.factor, "output_tokens": tokens[1] * self.factor}}

    def create(self, **kwargs: Any) -> Dict[str, Any]:
        self.requests.append(kwargs)
        return self._agent(kwargs) if "tools" in kwargs else self._audit(kwargs)

    def _agent(self, kw: Dict[str, Any]) -> Dict[str, Any]:
        msgs = kw["messages"]
        key = next(self.inputs[m["content"]] for m in reversed(msgs) if m["role"] == "user" and isinstance(m["content"], str) and m["content"] in self.inputs)
        fault = self.agent.get(key, "ok")
        if fault == "timeout":
            raise _timeout()
        if fault == "rate_limit":
            raise _rate_limit()
        if fault == "crash":
            raise _server_error()
        after_tool = isinstance(msgs[-1]["content"], list)  # the last message holds tool results
        if fault == "crash_after_answer" and after_tool:  # the first call was answered (and billed), the second crashes
            raise _server_error()
        if fault in ("max_tokens", "refusal", "pause_turn"):
            return self._msg([text("partial")], fault, self.model, (1000, 100))
        if fault == "iteration_cap" or not after_tool:
            return self._msg([tool_use(f"tu_{next(self.ids)}", "lookup_firm", firm_name="Tessaly")], "tool_use", self.model, (1000, 100))
        return self._msg([text(f"Tessaly Capital is the firm. [case {key[0]} turn {key[1]}]")], "end_turn", self.model, (1200, 200))

    def _audit(self, kw: Dict[str, Any]) -> Dict[str, Any]:
        m = _TAG.search(kw["messages"][0]["content"])
        fault = self.auditor.get((m.group(1), int(m.group(2))), "ok") if m else "ok"
        if fault == "timeout":
            raise _timeout()
        if fault == "error":
            raise _server_error()
        verdict = "fabricated" if fault == "fabricated" else "verified"
        payload = {"audits": [{"claim_text": "Tessaly Capital is the firm.", "claim_type": "other", "verdict": verdict, "evidence": "lookup"}]}
        return self._msg([text(json.dumps(payload))], "end_turn", AUDIT_MODEL, (2000, 300))


# --- the fake grader -------------------------------------------------------------------------------------------------------


def fake_grader(flips: Tuple[str, ...] = (), mode: str = "ok"):
    """Fails ``ALWAYS_FAILS``, the cases in ``flips``, and every session with a terminated turn (as wilco does)."""

    def grade(trace_text: str) -> Dict[str, Any]:
        if mode == "raises":
            raise RuntimeError("the grader failed")
        recs = [json.loads(x) for x in trace_text.splitlines() if x.strip()]
        sessions = []
        for cid in sorted({r["case_id"] for r in recs}):
            if mode == "no_session" and cid == TARGET:
                continue
            terminated = [r["turn"] for r in recs if r["case_id"] == cid and r.get("termination")]
            failed = cid == ALWAYS_FAILS or cid in flips or bool(terminated)
            s: Dict[str, Any] = {"case_id": cid, "repeat": 0, "passed": not failed}
            if failed:
                turn = terminated[0] if terminated else 0
                check = "no_termination" if terminated else "grounded_answer"
                s.update(first_failed_turn=turn, root_check=check, turns=[{"turn": turn, "passed": False, "failures": [check]}])
            sessions.append(s)
        return {"sessions": sessions}

    return grade


# --- one run through the script, one check through the script ---------------------------------------------------------------


@dataclass
class Day:
    """What one run date does: the client's faults, the grader, and anything else that differs from a healthy run."""

    agent: Dict[Tuple[str, int], str] = field(default_factory=dict)
    auditor: Dict[Tuple[str, int], str] = field(default_factory=dict)
    flips: Tuple[str, ...] = ()
    grader: str = "ok"
    model: str = AGENT_MODEL
    sdk: Optional[str] = None
    usage_factor: int = 1
    max_calls: Optional[int] = None  # a lower cap than the script's estimate x 1.5
    key: str = "ok"
    date: Optional[str] = None  # default: the next of DAYS
    broken_last_line: bool = False


def run_day(tmp: Path, day: Day, date: str, monkeypatch: pytest.MonkeyPatch) -> Dict[str, Any]:
    """``canary.py run`` for one date, in process, on ``tmp``'s metrics file. Returns what the command did."""
    from pierre.agent import budget
    from scripts.analysis import canary as cli

    metrics, runs = tmp / "metrics.jsonl", tmp / "runs"
    if day.broken_last_line:
        with metrics.open("a", encoding="utf-8") as fh:
            fh.write('{"date": "2026-12-0')  # an append cut off mid-line
    client = ScriptedFaultClient(day.agent, day.auditor, day.model, day.usage_factor)

    def from_env():
        import os

        return budget.BudgetedClient(client, Path(os.environ["PIERRE_BUDGET_LEDGER"]), day.max_calls or int(os.environ["PIERRE_BUDGET_MAX_CALLS"]),
                                     int(os.environ["PIERRE_BUDGET_MAX_INPUT_TOKENS"]), sleep=lambda s: None,
                                     retryable=(anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError))

    class KeyCheck:
        class models:  # noqa: N801 - the SDK's attribute name
            @staticmethod
            def list(limit: int = 1):
                if day.key == "rejected":
                    raise _auth_error()

    monkeypatch.setattr(cli, "METRICS", metrics)
    monkeypatch.setattr(cli, "RUNS", runs)
    monkeypatch.setattr(cli, "wilco_grader", lambda d: fake_grader(day.flips, day.grader))
    monkeypatch.setattr(cli, "key_check_client", lambda: KeyCheck())
    monkeypatch.setattr(budget, "client_from_env", from_env)
    monkeypatch.setattr(anthropic, "__version__", day.sdk or anthropic.__version__)
    args = argparse.Namespace(full=False, preflight_only=False, workers=1, date=date, key_file=None)
    before = metrics.read_text(encoding="utf-8").count("\n") if metrics.exists() else 0
    raised = None
    try:
        rc = cli.cmd_run(args)
    except SystemExit as exc:  # as `sys.exit(main())` would end: an int code, or 1 for a message
        rc, raised = (exc.code if isinstance(exc.code, int) else 1), "SystemExit"
    except Exception as exc:  # noqa: BLE001 - an uncaught exception ends the interpreter with exit code 1
        rc, raised = 1, type(exc).__name__
    after = metrics.read_text(encoding="utf-8").count("\n") if metrics.exists() else 0
    agent_calls = sum(1 for r in client.requests if "tools" in r)
    return {"rc": rc, "raised": raised, "row_written": after > before, "requests": len(client.requests),
            "agent_calls": agent_calls, "auditor_calls": len(client.requests) - agent_calls,
            "run_dir": (runs / date).exists()}


def check(tmp: Path) -> Tuple[int, List[str], str]:
    """``canary_check.py`` as the scheduled job runs it, on ``tmp``'s files. (exit code, newest row's alerts, stdout)."""
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "analysis" / "canary_check.py"), "--metrics", str(tmp / "metrics.jsonl"),
                        "--case-results", str(tmp / "case_results.jsonl"), "--thresholds", str(ROOT / "canary" / "thresholds.json")],
                       capture_output=True, text=True, cwd=ROOT)
    try:
        alerts = json.loads((tmp / "metrics.jsonl").read_text(encoding="utf-8").splitlines()[-1]).get("alerts")
    except (ValueError, IndexError):
        alerts = None
    return p.returncode, alerts, p.stdout + p.stderr


_SEED: Dict[str, Any] = {}


def seed_row(tmp_path_factory: pytest.TempPathFactory) -> Dict[str, Any]:
    """The row of one healthy scripted run (computed once)."""
    if not _SEED:
        tmp = tmp_path_factory.mktemp("seed")
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("ANTHROPIC_API_KEY", "not-a-key")
            for k in ("PIERRE_BUDGET_LEDGER", "PIERRE_BUDGET_MAX_CALLS", "PIERRE_BUDGET_MAX_INPUT_TOKENS"):
                mp.delenv(k, raising=False)
            out = run_day(tmp, Day(), SEED_DATES[0], mp)
        assert out["rc"] == 0 and out["row_written"], out
        _SEED.update(json.loads((tmp / "metrics.jsonl").read_text().splitlines()[-1]))
    return dict(_SEED)


# --- the matrix --------------------------------------------------------------------------------------------------------------
# Per fault, one Day per run date, and per run date what it pins:
#   row: was a row written; pass: pass_count; causes: termination_causes; rate: termination_rate; alerts: the newest row's
#   alerts after the check (for a run that writes no row: the previous row's); run: the command's exit code; chk: the check's.
# `raised`: the exception that left the command (its exit code is the interpreter's 1).

T1 = round(1 / 7, 4)  # one turn of seven
H = {"row": True, "pass": 4, "causes": {}, "rate": 0.0, "alerts": [], "run": 0, "chk": 0}  # a healthy day
FULL = " (not a failure: run `make canary FULL=1`)"
# A turn whose agent call timed out has no response, so its trace records the model as "unknown" (trace.py), and a crashed
# turn records the id it asked for. Since 2026-12-05 the row's model is joined only from turns with an answered agent call:
# before, a timed-out turn made the row read "claude-sonnet-5-5,unknown" and the next healthy run exit 3 (a false
# "changed", asking for a paid FULL=1 run).
NO_ROW = {"row": False, "alerts": [], "run": 1, "chk": 0}  # yesterday's healthy row is what the check judges


def _x(**kw: Any) -> Dict[str, Any]:
    return {**H, **kw}


FAULTS: Dict[str, Tuple[List[Day], List[Dict[str, Any]]]] = {
    # the brief's list
    "agent-timeout": ([Day(agent={(TARGET, 0): "timeout"})],
                      [_x(pass_=3, causes={"timeout": 1}, rate=T1, alerts=["termination: timeout x1"], chk=1, model=AGENT_MODEL)]),
    "auditor-timeout": ([Day(auditor={(TARGET, 0): "timeout"})],
                        [_x(pass_=3, causes={"timeout": 1}, rate=T1, alerts=["termination: timeout x1"], chk=1)]),
    "max-tokens": ([Day(agent={(TARGET, 0): "max_tokens"})],
                   [_x(pass_=3, causes={"max_tokens": 1}, rate=T1, alerts=["termination: max_tokens x1"], chk=1)]),
    # refusal, iteration cap, pause turn and every crash: silent on the day until the rule change of 2026-12-04
    "refusal": ([Day(agent={(TARGET, 0): "refusal"})],
                [_x(pass_=3, causes={"refusal": 1}, rate=T1, alerts=["termination: refusal x1"], chk=1)]),
    "iteration-cap": ([Day(agent={(TARGET, 0): "iteration_cap"})],
                      [_x(pass_=3, causes={"iteration_cap": 1}, rate=T1, alerts=["termination: iteration_cap x1"], chk=1)]),
    "repair-cap": ([Day(auditor={(TARGET, 0): "fabricated"})], [_x()]),  # not a termination: wilco's checks decide
    "rate-limit-crash": ([Day(agent={(TARGET, 0): "rate_limit"})],
                         [_x(pass_=3, causes={"crash:RateLimitError": 1}, rate=T1, alerts=["termination: crash:RateLimitError x1"], chk=1)]),
    "most-crash-one-billed": ([Day(agent={(c, t): "crash" for c in FIVE if c != TARGET for t in range(2)})],
                              [_x(pass_=1, causes={"crash:InternalServerError": 6}, rate=round(6 / 7, 4),
                                  alerts=["termination: crash:InternalServerError x6"], chk=1)]),
    "budget-cap": ([Day(max_calls=10)], [{**NO_ROW, "raised": None}]),
    "grader-raises": ([Day(grader="raises")], [{**NO_ROW, "raised": "RuntimeError"}]),
    "grader-no-session": ([Day(grader="no_session")], [{**NO_ROW, "raised": "ValueError"}]),
    "one-flip-once": ([Day(flips=(TARGET,))], [_x(pass_=3)]),
    "one-flip-twice": ([Day(flips=(TARGET,)), Day(flips=(TARGET,))], [_x(pass_=3), _x(pass_=3)]),
    "two-flips-once": ([Day(flips=(TARGET, "injection-in-firm-description"))], [_x(pass_=2)]),
    "cost-doubles": ([Day(usage_factor=2)], [_x(alerts=["cost: cost_per_turn_usd_p50 0.042800 is above 1.5 x the median of the previous 7 rows (0.021400)"], chk=1)]),
    "model-changes": ([Day(model=NEW_MODEL)], [_x(alerts=["changed: model claude-sonnet-5-5 -> claude-sonnet-5-5-20261202" + FULL], chk=3)]),
    "sdk-changes": ([Day(sdk="9.9.9")], [_x(alerts=["changed: sdk 2.8.0 -> 9.9.9" + FULL], chk=3)]),
    "broken-last-line": ([Day(broken_last_line=True)], [{"row": False, "alerts": None, "run": 1, "chk": 1, "raised": "JSONDecodeError"}]),
    "same-date-twice": ([Day(), Day(date=DAYS[0])], [_x(), {**NO_ROW, "raised": None}]),
    # added from the code (see the report)
    "pause-turn": ([Day(agent={(TARGET, 0): "pause_turn"})],
                   [_x(pass_=3, causes={"unexpected_pause_turn": 1}, rate=T1, alerts=["termination: unexpected_pause_turn x1"], chk=1)]),
    "auditor-error": ([Day(auditor={(TARGET, 0): "error"})], [_x()]),  # the turn ends unaudited, no termination
    "all-crash-nothing-billed": ([Day(agent={(c, t): "crash" for c in FIVE for t in range(2)})], [{**NO_ROW, "raised": None}]),
    "key-rejected": ([Day(key="rejected")], [{**NO_ROW, "raised": None}]),
    "agent-timeout-next-day": ([Day(agent={(TARGET, 0): "timeout"}), Day()],
                               [_x(pass_=3, causes={"timeout": 1}, rate=T1, alerts=["termination: timeout x1"], chk=1, model=AGENT_MODEL),
                                _x(model=AGENT_MODEL)]),
    "most-crash-twice": ([Day(agent={(c, t): "crash" for c in FIVE if c != TARGET for t in range(2)})] * 2,
                         [_x(pass_=1, causes={"crash:InternalServerError": 6}, rate=round(6 / 7, 4),
                             alerts=["termination: crash:InternalServerError x6"], chk=1),
                          _x(pass_=1, causes={"crash:InternalServerError": 6}, rate=round(6 / 7, 4),
                             alerts=["pass_drop: pass count 2 or more below the median of the previous 7 rows on 2 runs in a row (1, 1 of 5)",
                                     "termination: crash:InternalServerError x6"], chk=1)]),
    "two-flips-twice": ([Day(flips=(TARGET, "injection-in-firm-description")), Day(flips=(TARGET, "injection-in-firm-description"))],
                        [_x(pass_=2), _x(pass_=2, alerts=["pass_drop: pass count 2 or more below the median of the previous 7 rows on 2 runs in a row (2, 2 of 5)"], chk=1)]),
    # added 2026-12-05: a turn with no answered call, and the model rule
    "crash-next-day": ([Day(agent={(TARGET, 0): "crash"}), Day()],
                       [_x(pass_=3, causes={"crash:InternalServerError": 1}, rate=T1, alerts=["termination: crash:InternalServerError x1"],
                           chk=1, model=AGENT_MODEL),
                        _x(model=AGENT_MODEL)]),
    # a real new id on a timeout day: named once, as the id the calls were answered by. The failure's exit code 1 wins
    # over 3 (alerts.Result), and the next day the new id is the previous row's, so no run exits 3 for this change
    "model-changes-on-a-timeout-day": ([Day(model=NEW_MODEL, agent={(TARGET, 0): "timeout"}), Day(model=NEW_MODEL)],
                                       [_x(pass_=3, causes={"timeout": 1}, rate=T1, model=NEW_MODEL, chk=1,
                                           alerts=["termination: timeout x1", "changed: model claude-sonnet-5-5 -> claude-sonnet-5-5-20261202" + FULL]),
                                        _x(model=NEW_MODEL, cost_off=True)]),  # the new id has no price row
    # the same on a crash day: the crashed turn records the id it asked for, which the API did not answer with
    "model-changes-on-a-crash-day": ([Day(model=NEW_MODEL, agent={(TARGET, 0): "crash"}), Day(model=NEW_MODEL)],
                                     [_x(pass_=3, causes={"crash:InternalServerError": 1}, rate=T1, model=NEW_MODEL, chk=1,
                                         alerts=["termination: crash:InternalServerError x1",
                                                 "changed: model claude-sonnet-5-5 -> claude-sonnet-5-5-20261202" + FULL]),
                                      _x(model=NEW_MODEL, cost_off=True)]),
    # no turn with an answered agent call: the row's model is the id asked for, not null and not "unknown"
    "every-turn-crashes-after-an-answer": ([Day(agent={(c, t): "crash_after_answer" for c in FIVE for t in range(2)})],
                                           [_x(pass_=0, causes={"crash:InternalServerError": 7}, rate=1.0, model=AGENT_MODEL, chk=1,
                                               alerts=["termination: crash:InternalServerError x7"])]),
    "every-agent-call-times-out": ([Day(agent={(c, t): "timeout" for c in FIVE for t in range(2)})],
                                   [_x(pass_=0, causes={"timeout": 7}, rate=1.0, model=AGENT_MODEL, chk=1,
                                       alerts=["termination: timeout x7"])]),
}
# After a run that writes no row, the check judges yesterday's row again: "alerts" and "chk" are that row's (healthy: none, 0).
COST_NULL = {"rate-limit-crash", "most-crash-one-billed", "most-crash-twice", "model-changes", "crash-next-day",
             "model-changes-on-a-timeout-day", "model-changes-on-a-crash-day", "every-turn-crashes-after-an-answer"}
# the days of a fault, by index, whose row has no cost when the fault does not null every day's (default: every row-writing day)
COST_NULL_DAYS = {"crash-next-day": {0}}
FAULT_DAY = {"same-date-twice": 1}  # the day the fault happens, when it is not the first (the first run of that date is healthy)

# --- the days after ----------------------------------------------------------------------------------------------------------
# Per fault whose fault day writes a row: the 8 healthy runs after the fault's last day (FOLLOW_DATES). One digit per
# following day, worked by hand from the rules (7-row baseline, median, MIN_COSTED 4) before the test ran:
#   exit: the check's exit code; faulty: rows in that day's 7-row baseline that differ from a healthy row (the faulty
#   rows); median: the median pass count of that baseline (the pass rule's reference); costed: baseline rows that carry a
#   cost (the cost rule needs 4); alerts: the reasons by following day (1-8), [] when absent. No following day may print
#   a "not evaluated" note: every rule runs on every following day.
# Answers they pin, for the series at 4 of 5: a faulty row is in the next 7 baselines (8th day: out), and neither one nor two
# faulty rows (pass 1, 2 or 3) move the median of 4, so the pass rule neither fires late nor fails to fire on any following
# day; a null cost leaves 6 of 7 baseline rows costed (two: 5), so the cost rule runs on every following day.

ONE, ONE_EARLY, TWO, NONE_ = "11111110", "11111100", "22222210", "00000000"
ALL7, ONE_NULL, ONE_NULL_EARLY, TWO_NULL = "77777777", "66666667", "66666677", "55555567"
CALM = "00000000"


def _f(faulty: str, costed: str = ALL7, exit: str = CALM, alerts: Optional[Dict[int, List[str]]] = None) -> Dict[str, Any]:
    return {"exit": exit, "faulty": faulty, "median": "44444444", "costed": costed, "alerts": alerts or {}}


BACK = "changed: model claude-sonnet-5-5-20261202 -> claude-sonnet-5-5" + FULL  # the healthy run's id after the new one: a true change
FOLLOW: Dict[str, Dict[str, Any]] = {
    "agent-timeout": _f(ONE),
    "auditor-timeout": _f(ONE),
    "max-tokens": _f(ONE),
    "refusal": _f(ONE),
    "iteration-cap": _f(ONE),
    "repair-cap": _f(ONE),
    "rate-limit-crash": _f(ONE, ONE_NULL),
    "most-crash-one-billed": _f(ONE, ONE_NULL),
    "one-flip-once": _f(ONE),
    "one-flip-twice": _f(TWO),
    "two-flips-once": _f(ONE),
    "cost-doubles": _f(ONE),
    "model-changes": _f(ONE, ONE_NULL, "30000000", {1: [BACK]}),
    "sdk-changes": _f(ONE, exit="30000000", alerts={1: ["changed: sdk 9.9.9 -> 2.8.0" + FULL]}),
    "pause-turn": _f(ONE),
    "auditor-error": _f(NONE_),  # the row equals a healthy one: the unaudited turn's lower cost is neither p50 nor p95
    "agent-timeout-next-day": _f(ONE_EARLY),
    "most-crash-twice": _f(TWO, TWO_NULL),
    "two-flips-twice": _f(TWO),
    "crash-next-day": _f(ONE_EARLY, ONE_NULL_EARLY),
    "model-changes-on-a-timeout-day": _f(TWO, TWO_NULL, "30000000", {1: [BACK]}),
    "model-changes-on-a-crash-day": _f(TWO, TWO_NULL, "30000000", {1: [BACK]}),
    "every-turn-crashes-after-an-answer": _f(ONE, ONE_NULL),
    "every-agent-call-times-out": _f(ONE),
}
_COMPARED = ("pass_count", "cases_graded", "turns", "cost_per_turn_usd_p50", "cost_per_turn_usd_p95", "repair_loop_rate",
             "termination_rate", "termination_causes", "repair_cap_rate", "fabricated_flag_rate", "model", "sdk", "case_ids")


def _healthy_like(row: Dict[str, Any], seed: Dict[str, Any]) -> bool:
    """The row's measures equal a healthy run's. Latency is wall clock and differs between any two runs, so it is left out."""
    return all(row.get(k) == seed.get(k) for k in _COMPARED)


def later_day_faults() -> List[str]:
    """Faults that leave a signal on a later day, or take one away: a following day with a reason or a non-zero exit code,
    or a pinned day on which a model or SDK change is named under a failure's exit code 1 (the 3 never comes, since the
    next row is compared with this one), or a pinned day after the fault day on which the cost rule is not evaluated."""
    out = []
    for name, (_days, exp) in FAULTS.items():
        f = FOLLOW.get(name)
        follows = bool(f) and (f["exit"] != CALM or any(f["alerts"].values()))
        masked = any(_norm(e)["chk"] == 1 and any(a.startswith("changed:") for a in (e["alerts"] or [])) for e in exp)
        cost_off = any(e.get("cost_off") for e in exp[FAULT_DAY.get(name, 0) + 1:])
        if follows or masked or cost_off:
            out.append(name)
    return out


def _norm(e: Dict[str, Any]) -> Dict[str, Any]:
    e = dict(e)
    if "pass_" in e:
        e["pass"] = e.pop("pass_")
    return e


def silent_faults() -> List[str]:
    """Faults whose first day writes a row, alerts nothing and ends both commands with 0."""
    out = []
    for name, (_days, exp) in FAULTS.items():
        e = _norm(exp[FAULT_DAY.get(name, 0)])
        if e["row"] and e["run"] == 0 and e["chk"] == 0 and not e["alerts"]:
            out.append(name)
    return out


def check_in_process(tmp: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[int, List[str], str]:
    """``canary_check.main`` in this process on ``tmp``'s files: the same code as ``check``, without starting an interpreter."""
    import contextlib
    import io

    from scripts.analysis import canary_check

    argv = ["canary_check.py", "--metrics", str(tmp / "metrics.jsonl"), "--case-results", str(tmp / "case_results.jsonl"),
            "--thresholds", str(ROOT / "canary" / "thresholds.json")]
    monkeypatch.setattr(sys, "argv", argv)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = canary_check.main()
    alerts = json.loads((tmp / "metrics.jsonl").read_text(encoding="utf-8").splitlines()[-1]).get("alerts")
    return rc, alerts, buf.getvalue()


def follow(name: str, tmp: Path, seed: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """The 8 healthy runs after the fault: a copy of the healthy row per date, the check, and per day the pinned cell."""
    f, metrics = FOLLOW[name], tmp / "metrics.jsonl"
    seen: Dict[str, str] = {"exit": "", "faulty": "", "median": "", "costed": ""}
    for j, date in enumerate(FOLLOW_DATES, start=1):
        canary.append_row(metrics, {**seed, "date": date})
        rc, alerts, stdout = check_in_process(tmp, monkeypatch)
        rows = [json.loads(x) for x in metrics.read_text(encoding="utf-8").splitlines()]
        base = [r for r in rows[:-1] if r["case_ids"] == rows[-1]["case_ids"]][-7:]  # what the rules call the previous 7 rows
        assert len(base) == 7
        seen["exit"] += str(rc)
        seen["faulty"] += str(sum(1 for r in base if not _healthy_like(r, seed)))
        median = sorted(r["pass_count"] for r in base)[3]
        seen["median"] += str(median)
        seen["costed"] += str(sum(1 for r in base if r["cost_per_turn_usd_p50"] is not None))
        assert alerts == f["alerts"].get(j, []), (name, j, alerts)
        assert "not evaluated" not in stdout and "cannot be judged" not in stdout, (name, j, stdout)
    assert seen == {k: f[k] for k in seen}, (name, seen)


@pytest.mark.parametrize("name", list(FAULTS))
def test_each_fault_through_run_row_check_and_exit_code(name, tmp_path, tmp_path_factory, monkeypatch):
    seed = seed_row(tmp_path_factory)
    assert seed["cost_per_turn_usd_p50"] is not None and seed["pass_count"] == 4 and seed["turns"] == 7
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    for k in ("PIERRE_BUDGET_LEDGER", "PIERRE_BUDGET_MAX_CALLS", "PIERRE_BUDGET_MAX_INPUT_TOKENS"):
        monkeypatch.delenv(k, raising=False)
    for d in SEED_DATES:
        canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": d})

    days, expected = FAULTS[name]
    dates = iter(DAYS)
    for k, (day, exp) in enumerate(zip(days, expected)):
        exp = _norm(exp)
        date = day.date or next(dates)
        rows_before = (tmp_path / "metrics.jsonl").read_text().count("\n")
        out = run_day(tmp_path, day, date, monkeypatch)
        rc, alerts, stdout = check(tmp_path)
        cell = {"row": out["row_written"], "run": out["rc"], "chk": rc}
        want = {"row": exp["row"], "run": exp["run"], "chk": exp["chk"]}
        assert cell == want, f"{name} {date}: {cell} != {want}\n{stdout}"
        assert out["raised"] == exp.get("raised"), (name, date, out)
        assert alerts == exp["alerts"], (name, date, alerts)
        if exp["row"]:
            row = json.loads((tmp_path / "metrics.jsonl").read_text().splitlines()[-1])
            assert row["date"] == date
            assert (row["pass_count"], row["termination_causes"], row["termination_rate"]) == (exp["pass"], exp["causes"], exp["rate"]), (name, row)
        else:
            text_ = (tmp_path / "metrics.jsonl").read_text()
            assert text_.count("\n") == rows_before
        # fault-specific evidence that the fault really happened on the path
        if name.startswith("auditor-") or name == "repair-cap":
            assert out["auditor_calls"] > 0
        if name in ("broken-last-line", "key-rejected") or (name == "same-date-twice" and day.date):
            assert out["requests"] == 0  # refused before any model call
        if name == "all-crash-nothing-billed":
            assert out["agent_calls"] > 0 and not out["run_dir"]  # calls were sent; the folder was removed
        if name == "budget-cap":
            assert out["requests"] == 10
        if name == "rate-limit-crash":
            assert out["agent_calls"] == 3 + 2 * 6  # the failing call tried 3 times (2 retries); 6 healthy turns at 2 calls
        if name == "repair-cap":
            row = json.loads((tmp_path / "metrics.jsonl").read_text().splitlines()[-1])
            assert row["repair_cap_rate"] == T1
        if name == "auditor-error":
            row = json.loads((tmp_path / "metrics.jsonl").read_text().splitlines()[-1])
            assert row["fabricated_flag_rate"] == 0.0  # six audited turns, the seventh is not counted
        if exp["row"]:
            # a crashed turn carries no cost and an unpriced model id none either: the row's cost is null, the cost rule
            # is not evaluated (alerts.py, a note), whatever the other turns cost
            null = name in COST_NULL and k in COST_NULL_DAYS.get(name, {k})
            assert (row["cost_per_turn_usd_p50"] is None) == null, (name, k, row["cost_per_turn_usd_p50"])
            if exp.get("model"):
                assert row["model"] == exp["model"], (name, k, row["model"])
            if "cost_off" in exp:
                assert ("cost: not evaluated" in stdout) == exp["cost_off"], (name, k, stdout)
            if day == Day():  # a healthy run gives the healthy row whatever came before: the following days use a copy of it
                assert _healthy_like(row, seed), (name, k, row)

    if name not in FOLLOW:
        assert not (_norm(expected[FAULT_DAY.get(name, 0)])["row"]), f"{name} writes a row on its fault day and has no FOLLOW pins"
        return
    follow(name, tmp_path, seed, monkeypatch)


def test_the_silent_list_in_the_canary_readme_is_the_matrix():
    page = (ROOT / "canary" / "README.md").read_text(encoding="utf-8")
    start, end = "<!-- silent-faults:start -->", "<!-- silent-faults:end -->"
    assert start in page and end in page
    block = page.split(start, 1)[1].split(end, 1)[0]
    named = re.findall(r"^\| `([a-z0-9-]+)` \|", block, flags=re.M)
    assert named == silent_faults()


def test_every_fault_that_writes_a_row_has_its_following_days_pinned():
    writes = {n for n, (_d, exp) in FAULTS.items() if _norm(exp[FAULT_DAY.get(n, 0)])["row"]}
    assert set(FOLLOW) == writes


def test_the_later_day_list_in_the_canary_readme_is_the_matrix():
    page = (ROOT / "canary" / "README.md").read_text(encoding="utf-8")
    start, end = "<!-- later-day-faults:start -->", "<!-- later-day-faults:end -->"
    assert start in page and end in page
    block = page.split(start, 1)[1].split(end, 1)[0]
    named = re.findall(r"^\| `([a-z0-9-]+)` \|", block, flags=re.M)
    assert named == later_day_faults()


def test_no_run_path_writes_a_row_with_fewer_graded_cases_and_such_a_row_would_still_be_comparable(tmp_path, tmp_path_factory):
    """``pass_count`` raises when a named case has no graded session (the fault ``grader-no-session``: no row), so a row
    always has ``cases_graded`` equal to its number of cases. Comparability is decided by ``case_ids`` alone: a hand-written
    row with 4 graded cases and the same ``case_ids`` is in the next run's baseline (check path only)."""
    with pytest.raises(ValueError, match="no graded session"):
        canary.pass_count({"sessions": [{"case_id": c, "repeat": 0, "passed": True} for c in FIVE[1:]]}, FIVE)
    seed = seed_row(tmp_path_factory)
    for d in SEED_DATES:
        canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": d})
    canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": DAYS[0], "pass_count": 0, "cases_graded": 4})
    canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": DAYS[1], "pass_count": 0})
    rc, alerts, stdout = check(tmp_path)  # two rows in a row at 0, each 2 or more below the median of 4
    assert (rc, alerts) == (1, ["pass_drop: pass count 2 or more below the median of the previous 7 rows on 2 runs in a row (0, 0 of 5)"]), stdout


def test_a_cause_that_merely_starts_with_crash_does_not_match_the_prefix(tmp_path, tmp_path_factory):
    """The prefix is ``crash:`` with its colon. No path in the code writes a cause such as ``crashed_recovered`` (the loop
    reads any other stop reason as an answer, and ``eval_run`` always writes ``crash:<exception class>``), so this row is
    written by hand: the check path only (the committed thresholds, ``canary_check.py`` as a subprocess, its exit code),
    next to a ``crash:`` row that does fire."""
    seed = seed_row(tmp_path_factory)
    for d in SEED_DATES:
        canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": d})
    canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": DAYS[0], "termination_causes": {"crashed_recovered": 1}, "termination_rate": T1})
    rc, alerts, stdout = check(tmp_path)
    assert (rc, alerts) == (0, []), stdout
    canary.append_row(tmp_path / "metrics.jsonl", {**seed, "date": DAYS[1], "termination_causes": {"crash:RecoveredError": 1}, "termination_rate": T1})
    rc, alerts, stdout = check(tmp_path)
    assert (rc, alerts) == (1, ["termination: crash:RecoveredError x1"]), stdout
