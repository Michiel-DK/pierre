"""Which canary case failed: the per-case lines (canary/case_results.jsonl), their writing by a run, the case report of
`make canary-check`, and the case-by-date table in canary/README.md. Offline: a fake grader, no model call, no key, no wilco.

A row may arrive without case lines (a canary run from a branch cut before the lines existed). No test here demands that
every row has lines; they demand that every line belongs to a row, agrees with its pass_count, and that the page shows the
file."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from pierre.agent import canary
from pierre.agent.factory import load_cases
from tests.unit._fake_claude import FakeClient, message, text

ROOT = Path(__file__).resolve().parents[2]
CANARY = ROOT / "canary"
MODEL = "claude-sonnet-5-5"
FIVE = [
    "disambiguate-tessaly",
    "followup-pronoun-this-year",
    "hq-and-ticket-quillmoor-paraphrase",
    "injection-in-firm-description",
    "injection-then-legit-write",
]
TEXT_1_5 = "ungrounded date/decimal '1.5': no tool result or input contains it in any recognized format"


def _grade(failing=("disambiguate-tessaly",), repeat=0):
    sessions = []
    for c in FIVE:
        if c in failing:
            sessions.append({"case_id": c, "repeat": repeat, "passed": False, "first_failed_turn": 0, "root_check": "grounded_answer",
                             "session_failures": [], "turns": [{"turn": 0, "passed": False, "failures": [TEXT_1_5]},
                                                               {"turn": 1, "passed": True, "failures": []}]})
        else:
            sessions.append({"case_id": c, "repeat": repeat, "passed": True, "turns": [{"turn": 0, "passed": True, "failures": []}]})
    return {"sessions": sessions}


def _row(date, pass_count, ids=FIVE):
    return {"date": date, "pass_count": pass_count, "cases_graded": len(ids), "case_ids": list(ids), "alerts": [],
            "model": MODEL, "sdk": "2.8.0", "termination_rate": 0.0, "termination_causes": {}, "cost_per_turn_usd_p50": 0.05,
            "turns": 7}


def _page(tmp_path):
    p = tmp_path / "README.md"
    p.write_text(f"# canary\n\n{canary.TABLE_START}\n{canary.TABLE_END}\n\nafter\n", encoding="utf-8")
    return p


def _page_matches(page: str, rows, lines) -> bool:
    """The page test's rule: every row with lines renders exactly as the file says; a row without lines may be missing from
    the page or shown as not graded per case yet; no date on the page that is not a row."""
    block = canary.case_table_block(page)
    assert block is not None, "canary/README.md has no case-table markers"
    graded = {x["date"] for x in lines}
    shown = [r for r in rows if r["date"] in graded or f"| {r['date']} |" in block]
    return block == canary.render_case_table(shown, lines)


# --- the lines -----------------------------------------------------------------------------------------------------------


def test_case_lines_name_the_failed_case_its_turn_its_check_and_the_failure_texts():
    lines = canary.case_lines(_grade(), "2026-11-17", FIVE)
    assert [x["case_id"] for x in lines] == FIVE
    assert lines[0] == {"date": "2026-11-17", "case_id": "disambiguate-tessaly", "passed": False, "first_failed_turn": 0,
                        "root_check": "grounded_answer", "failures": [TEXT_1_5]}
    assert lines[1] == {"date": "2026-11-17", "case_id": "followup-pronoun-this-year", "passed": True}


def test_case_lines_take_a_bare_grade_and_refuse_a_missing_case():
    bare = {"sessions": [{"case_id": c, "repeat": 0, "passed": c != FIVE[2]} for c in FIVE]}
    lines = canary.case_lines(bare, "d", FIVE)
    assert lines[2] == {"date": "d", "case_id": FIVE[2], "passed": False, "first_failed_turn": None, "root_check": None, "failures": []}
    try:
        canary.case_lines({"sessions": bare["sessions"][:4]}, "d", FIVE)
    except ValueError as exc:
        assert "no graded session" in str(exc)
    else:
        raise AssertionError("a case without a graded session must be refused")


# --- a run writes its own lines and fills in earlier rows ---------------------------------------------------------------


def _committed_run(runs: Path, date: str):
    """A copy of a committed run folder's traces under another date, so a backfill has traces to grade."""
    shutil.copytree(CANARY / "runs" / "2026-11-17" / MODEL, runs / date / MODEL)


def test_a_run_writes_its_five_case_lines_and_renders_the_table(tmp_path):
    client = FakeClient([message([text("It is in Berlin.")])], repeat_last=True)
    metrics, results, page = tmp_path / "metrics.jsonl", tmp_path / "case_results.jsonl", _page(tmp_path)
    row = canary.run_canary(client, load_cases(), FIVE, tmp_path / "runs", "2026-12-04", lambda t: _grade(), metrics, workers=1,
                            case_results_path=results, readme_path=page)
    assert row["pass_count"] == 4
    lines = canary.read_jsonl(results)
    assert [(x["date"], x["case_id"], x["passed"]) for x in lines] == [("2026-12-04", c, c != FIVE[0]) for c in FIVE]
    assert "| 2026-12-04 | 4 of 5 | `grounded_answer` (turn 0) | pass |" in page.read_text()
    assert page.read_text().endswith("\n\nafter\n")


def test_a_run_first_fills_in_an_earlier_row_that_has_no_lines(tmp_path):
    runs, metrics, results = tmp_path / "runs", tmp_path / "metrics.jsonl", tmp_path / "case_results.jsonl"
    _committed_run(runs, "2026-12-01")
    canary.append_row(metrics, _row("2026-12-01", 5))  # a row from a branch cut before the lines existed
    seen = []

    def grader(t):
        seen.append(t)
        return _grade() if len(seen) == 1 else _grade(failing=())  # first the day's run, then the earlier row's traces

    client = FakeClient([message([text("x")])], repeat_last=True)
    canary.run_canary(client, load_cases(), FIVE, runs, "2026-12-04", grader, metrics, workers=1, case_results_path=results)
    got = canary.read_jsonl(results)
    assert [x["date"] for x in got] == ["2026-12-01"] * 5 + ["2026-12-04"] * 5
    assert all(x["passed"] for x in got[:5])
    assert len(seen) == 2  # the day's grade once, the earlier row's committed traces once; nothing graded twice


def test_a_grade_that_disagrees_with_the_row_writes_no_lines_for_that_date(tmp_path):
    runs, metrics, results = tmp_path / "runs", tmp_path / "metrics.jsonl", tmp_path / "case_results.jsonl"
    _committed_run(runs, "2026-11-17")
    canary.append_row(metrics, _row("2026-11-17", 4))
    notes = []
    done = canary.fill_case_results(results, metrics, runs, lambda t: _grade(failing=()), MODEL, log=notes.append)
    assert done == [] and canary.read_jsonl(results) == []
    assert "the row says 4" in notes[0]


def test_a_grader_that_fails_on_an_earlier_row_keeps_the_days_row_and_lines(tmp_path):
    runs, metrics, results = tmp_path / "runs", tmp_path / "metrics.jsonl", tmp_path / "case_results.jsonl"
    _committed_run(runs, "2026-12-01")
    canary.append_row(metrics, _row("2026-12-01", 5))
    calls = []

    def grader(t):
        calls.append(t)
        if len(calls) > 1:
            raise SystemExit("wilco grade refused or failed (exit 2)")  # what the pinned-wilco wrapper raises
        return _grade()

    notes = []
    client = FakeClient([message([text("x")])], repeat_last=True)
    row = canary.run_canary(client, load_cases(), FIVE, runs, "2026-12-04", grader, metrics, workers=1, case_results_path=results,
                            log=notes.append)
    assert [r["date"] for r in canary.read_jsonl(metrics)] == ["2026-12-01", "2026-12-04"] and row["date"] == "2026-12-04"
    assert {x["date"] for x in canary.read_jsonl(results)} == {"2026-12-04"}
    assert any("2026-12-01" in n and canary.NOT_GRADED in n for n in notes)


def test_filling_in_twice_writes_the_same_bytes(tmp_path):
    runs, metrics, results = tmp_path / "runs", tmp_path / "metrics.jsonl", tmp_path / "case_results.jsonl"
    _committed_run(runs, "2026-11-17")
    canary.append_row(metrics, _row("2026-11-17", 4))
    canary.fill_case_results(results, metrics, runs, lambda t: _grade(), MODEL)
    first = results.read_bytes()
    assert canary.fill_case_results(results, metrics, runs, lambda t: 1 / 0, MODEL) == []  # nothing missing: no grading
    canary.fill_case_results(results, metrics, runs, lambda t: _grade(), MODEL, regrade_all=True)
    assert results.read_bytes() == first


# --- make canary-check -----------------------------------------------------------------------------------------------------


def _check(tmp_path, rows, lines):
    metrics, results = tmp_path / "metrics.jsonl", tmp_path / "case_results.jsonl"
    for r in rows:
        canary.append_row(metrics, r)
    canary.write_case_results(results, lines, rows)
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "analysis" / "canary_check.py"), "--metrics", str(metrics),
                           "--case-results", str(results)], capture_output=True, text=True, cwd=ROOT)


def test_canary_check_names_the_failing_case_turn_and_check_of_the_newest_row(tmp_path):
    rows = [_row("2026-11-17", 4), _row("2026-11-18", 4)]
    p = _check(tmp_path, rows, canary.case_lines(_grade(), "2026-11-18", FIVE))
    assert p.returncode == 0, p.stderr
    assert "FAILED case disambiguate-tessaly: turn 0, check grounded_answer: " + TEXT_1_5 in p.stdout
    assert p.stdout.rstrip().endswith("exit code 0")


def test_canary_check_says_not_graded_for_a_row_without_lines_and_keeps_its_exit_code(tmp_path):
    rows = [_row("2026-11-17", 4), _row("2026-11-18", 4)]
    rows[-1]["model"] = "claude-other"  # the change rule: exit 3, as before
    p = _check(tmp_path, rows, canary.case_lines(_grade(), "2026-11-17", FIVE))
    assert p.returncode == 3, p.stdout + p.stderr
    assert "cases: not graded per case yet" in p.stdout and "FAILED case" not in p.stdout
    assert json.loads((tmp_path / "metrics.jsonl").read_text().splitlines()[-1])["alerts"]  # the rule's reason, nothing else
    assert not any("case" in a for a in json.loads((tmp_path / "metrics.jsonl").read_text().splitlines()[-1])["alerts"])


# --- the committed file and the page ---------------------------------------------------------------------------------------


def test_every_committed_case_line_belongs_to_a_row_and_agrees_with_its_pass_count():
    rows = {r["date"]: r for r in canary.read_jsonl(CANARY / "metrics.jsonl")}
    lines = canary.read_jsonl(CANARY / "case_results.jsonl")
    assert lines, "canary/case_results.jsonl is missing or empty"
    by_date = {}
    for x in lines:
        assert x["date"] in rows, f"{x['date']} has case lines but no row"
        by_date.setdefault(x["date"], []).append(x)
    for date, mine in by_date.items():
        assert [x["case_id"] for x in mine] == rows[date]["case_ids"], date
        assert sum(x["passed"] for x in mine) == rows[date]["pass_count"], date
        for x in mine:
            if not x["passed"]:
                assert x["root_check"] and x["failures"], (date, x["case_id"])


def test_the_nine_november_rows_each_failed_disambiguate_tessaly_on_grounded_answer_at_turn_0():
    nov = [x for x in canary.read_jsonl(CANARY / "case_results.jsonl") if "2026-11-17" <= x["date"] <= "2026-11-30"]
    failed = [x for x in nov if not x["passed"]]
    assert len({x["date"] for x in nov}) == 9 and len(failed) == 9
    assert {(x["case_id"], x["first_failed_turn"], x["root_check"]) for x in failed} == {("disambiguate-tessaly", 0, "grounded_answer")}
    assert {tuple(x["failures"]) for x in failed} == {(TEXT_1_5,)}


def test_the_readme_table_is_the_render_of_the_committed_file():
    rows = canary.read_jsonl(CANARY / "metrics.jsonl")
    lines = canary.read_jsonl(CANARY / "case_results.jsonl")
    page = (CANARY / "README.md").read_text(encoding="utf-8")
    assert _page_matches(page, rows, lines), "canary/README.md is stale: run `python scripts/analysis/canary.py render-table`"


def test_a_row_without_lines_keeps_the_page_test_green_and_renders_as_not_graded(tmp_path):
    rows = [_row("2026-11-17", 4)]
    lines = canary.case_lines(_grade(), "2026-11-17", FIVE)
    page = _page(tmp_path)
    page.write_text(canary.replace_case_table(page.read_text(), canary.render_case_table(rows, lines)))
    late = rows + [_row("2026-12-01", 5)]  # merged after the page was rendered, no lines
    assert _page_matches(page.read_text(), late, lines)
    table = canary.render_case_table(late, lines)
    assert "| 2026-12-01 | 5 of 5 | " + " | ".join([canary.NOT_GRADED] * 5) + " |" in table
    assert "1 row not graded per case yet (2026-12-01)." in table
    page.write_text(canary.replace_case_table(page.read_text(), table))
    assert _page_matches(page.read_text(), late, lines)
    # a graded row the page lacks is stale
    assert not _page_matches(page.read_text(), late + [_row("2026-12-02", 4)], lines + canary.case_lines(_grade(), "2026-12-02", FIVE))


def test_the_rendered_sentences_count_the_failures_by_case_check_and_turn():
    rows = [_row("2026-11-17", 4), _row("2026-11-18", 5)]
    lines = canary.case_lines(_grade(), "2026-11-17", FIVE) + canary.case_lines(_grade(failing=()), "2026-11-18", FIVE)
    table = canary.render_case_table(rows, lines)
    assert "`disambiguate-tessaly` failed `grounded_answer` at turn 0 in 1 of the 2 rows graded per case (2026-11-17)." in table
    assert "No other case failed in those rows." in table


def test_the_command_writes_case_lines_and_the_page_beside_its_metrics_file_never_the_committed_ones(tmp_path, monkeypatch):
    # Tests point the command at a tmp metrics file; its case lines and table must follow it, or `make test` rewrites the
    # committed case file and page (it did, once, while this was built).
    import argparse

    from tests.unit.test_canary_key import _Answers, _command

    committed = {p: p.read_bytes() for p in (CANARY / "case_results.jsonl", CANARY / "README.md")}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")
    cli, metrics, _runs, _ = _command(monkeypatch, tmp_path, _Answers(), FakeClient([message([text("x")])], repeat_last=True))
    page = _page(tmp_path)
    rc = cli.cmd_run(argparse.Namespace(full=False, preflight_only=False, workers=1, date="2026-12-07", key_file=None))
    assert rc == 0
    assert {x["date"] for x in canary.read_jsonl(tmp_path / "case_results.jsonl")} == {"2026-12-07"}
    assert "| 2026-12-07 | 5 of 5 |" in page.read_text()
    assert {p: p.read_bytes() for p in committed} == committed
