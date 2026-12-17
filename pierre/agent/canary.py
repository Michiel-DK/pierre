"""The scheduled canary: a fixed small set of held-out cases, run live, one row of health metrics per run. Stdlib only.

pierre has no users, so there is no organic traffic to watch. The canary is scheduled traffic: the same few held-out cases
on a timer, so the input is the same in every 5-case row; a change between those rows comes from the model, the SDK,
the tools, the prompt, or from sampling alone (one run per row, k = 1).
The telemetry and the alerts built on this row are real; the traffic is not organic.

``select_cases`` is the rule that picks the cases (first N held-out ids in string order). ``build_row`` turns the trace
records of one run, and its wilco grade, into the metrics row; ``run_canary`` is the whole run behind ``make canary``.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from pierre.agent import cost as cost_mod
from pierre.agent import eval_report
from pierre.agent.eval_run import Session, estimate, run_all

MODEL = "claude-sonnet-5-5"
N_CASES = 5
CAP_FACTOR = 1.5  # the same cap rule as the live eval: the estimate times 1.5
_BILLED_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")


# --- which cases ---------------------------------------------------------------------------------------------------------


def select_cases(cases: Sequence[Dict[str, Any]], n: int = N_CASES) -> List[str]:
    """The rule: the held-out case ids, sorted as plain strings, first ``n``. It reads no grade and no trace."""
    return sorted(c["id"] for c in cases if c.get("split") == "heldout")[:n]


def read_case_list(path: Path) -> List[str]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def validate_case_list(ids: Iterable[str], cases: Dict[str, Dict[str, Any]]) -> None:
    """A canary case must exist and be held-out. The list is committed, so a change to the case file never changes it silently."""
    for cid in ids:
        if cid not in cases:
            raise ValueError(f"canary case {cid!r} is unknown: it is not in the case file")
        if cases[cid].get("split") != "heldout":
            raise ValueError(f"canary case {cid!r} is not held-out (split {cases[cid].get('split')!r})")


# --- statistics ----------------------------------------------------------------------------------------------------------


def percentile(values: Sequence[float], p: int) -> Optional[float]:
    """Nearest rank: the smallest value with at least ``p`` percent of the values at or below it. None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = -(-p * len(ordered) // 100)  # ceil(p * n / 100) in integers
    return ordered[max(rank, 1) - 1]


def _rate(k: int, n: int) -> Optional[float]:
    return round(k / n, 4) if n else None


# --- records -------------------------------------------------------------------------------------------------------------


def load_records(traces_dir: Path, case_ids: Optional[Sequence[str]] = None, repeat: int = 0) -> List[Dict[str, Any]]:
    """Every turn record under ``traces_dir`` (one model's files) for the named cases (all when None) and one repeat."""
    out: List[Dict[str, Any]] = []
    for p in sorted(Path(traces_dir).rglob("*.trace.jsonl")):
        for rec in eval_report.load_jsonl(p):
            if rec.get("repeat", 0) == repeat and (case_ids is None or rec["case_id"] in case_ids):
                out.append(rec)
    return sorted(out, key=lambda r: (r["session_id"], r["turn"]))


def _usage_in(u: Dict[str, Any]) -> int:
    return sum(int(u.get(k) or 0) for k in _BILLED_KEYS)


def turn_cost_usd(rec: Dict[str, Any]) -> Optional[float]:
    """The turn's cost in USD: ``meta.cost`` when the run wrote it (live runs since the cost table), otherwise derived from the
    usage records at the dated list prices, the auditor priced as the fixed judge model. None when any model has no price."""
    meta = rec.get("meta") or {}
    if "cost" in meta:
        return None if meta["cost"] is None else float(meta["cost"]["total_usd"])
    from pierre.agents._claim_auditor import DEFAULT_AUDIT_MODEL

    total = 0.0
    for model, usages in ((rec["model"], meta.get("usage") or []), (DEFAULT_AUDIT_MODEL, meta.get("auditor_usage") or [])):
        for u in usages:
            c = cost_mod.usage_cost(model, u)
            if c is None:
                return None
            total += c
    return total


def _causes(records: Sequence[Dict[str, Any]]) -> Dict[str, int]:
    """Terminated turns by cause (``timeout``, ``max_tokens``, ...), for the alert rules; ``{}`` when none ended that way."""
    out: Dict[str, int] = {}
    for r in records:
        cause = (r.get("termination") or {}).get("cause")
        if cause:
            out[cause] = out.get(cause, 0) + 1
    return dict(sorted(out.items()))


def _joined(values: Iterable[Optional[str]]) -> Optional[str]:
    seen = sorted({v for v in values if v})
    return ",".join(seen) if seen else None


# --- the row -------------------------------------------------------------------------------------------------------------


def pass_count(grade: Dict[str, Any], case_ids: Sequence[str], repeat: int = 0) -> Tuple[int, int]:
    """(passed, graded) over the named cases' sessions of one repeat. A named case with no graded session is an error."""
    by_case = {s["case_id"]: s for s in grade.get("sessions", []) if s.get("repeat", 0) == repeat and s["case_id"] in case_ids}
    missing = [c for c in case_ids if c not in by_case]
    if missing:
        raise ValueError(f"no graded session for {missing}")
    return sum(1 for s in by_case.values() if s["passed"]), len(by_case)


def build_row(records: Sequence[Dict[str, Any]], grade: Dict[str, Any], date: str, case_ids: Sequence[str]) -> Dict[str, Any]:
    n = len(records)
    passed, graded = pass_count(grade, case_ids)
    costs = [turn_cost_usd(r) for r in records]
    priced = None not in costs  # a turn without a price makes the figure null, never a partial one
    lat = [r["meta"]["latency_ms"]["turn"] for r in records if (r["meta"].get("latency_ms") or {}).get("turn") is not None]
    audited = flagged = repaired = 0
    for r in records:
        first, _last, n_rep = eval_report._audits(r)
        repaired += 1 if n_rep else 0
        if first is not None:
            audited += 1
            flagged += 1 if first["fabricated"] else 0
    p50 = percentile(costs, 50) if priced else None  # type: ignore[arg-type]
    p95 = percentile(costs, 95) if priced else None  # type: ignore[arg-type]
    lat95 = percentile(lat, 95) if len(lat) == n else None  # latency of every turn, or none
    return {
        "date": date,
        "pass_count": passed,
        "cases_graded": graded,
        "turns": n,
        "cost_per_turn_usd_p50": None if p50 is None else round(p50, 6),
        "cost_per_turn_usd_p95": None if p95 is None else round(p95, 6),
        "latency_p95_ms": None if lat95 is None else round(lat95, 1),
        "repair_loop_rate": _rate(repaired, n),
        "termination_rate": _rate(sum(1 for r in records if r.get("termination")), n),
        "termination_causes": _causes(records),
        "repair_cap_rate": _rate(sum(1 for r in records if (r["meta"] or {}).get("repair_cap")), n),
        "fabricated_flag_rate": _rate(flagged, audited),
        # the ids the agent calls were answered by. A turn with no answered agent call (meta.usage empty: a timeout before any
        # answer records "unknown", a crash records the id it asked for) adds none; when no turn has one, the id asked for.
        # Since 2026-12-05 (canary/thresholds_added.json)
        "model": _joined(r.get("model") for r in records if (r.get("meta") or {}).get("usage"))
        or _joined((r.get("runtime") or {}).get("model_requested") for r in records),
        "sdk": _joined((r.get("runtime") or {}).get("sdk") for r in records),
        "case_ids": list(case_ids),
        "alerts": [],
    }


def append_row(path: Path, row: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def _dates(path: Path) -> List[str]:
    return [json.loads(x)["date"] for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()] if Path(path).exists() else []


# --- estimates ---------------------------------------------------------------------------------------------------------


def estimate_from_traces(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """What one run of these sessions costs, counted from existing traces: calls, billed input tokens (cache included) and
    list-price USD. Billed tokens are the provider's; the budget ledger counts chars / 4 instead (see ``budget``)."""
    agent = sum(len(r["meta"].get("usage") or []) for r in records)
    aud = sum(len(r["meta"].get("auditor_usage") or []) for r in records)
    costs = [turn_cost_usd(r) for r in records]
    return {
        "sessions": len({r["session_id"] for r in records}),
        "turns": len(records),
        "agent_calls": agent,
        "auditor_calls": aud,
        "calls": agent + aud,
        "billed_input_tokens": sum(_usage_in(u) for r in records for u in (r["meta"].get("usage") or []) + (r["meta"].get("auditor_usage") or [])),
        "output_tokens": sum(int(u.get("output_tokens") or 0) for r in records for u in (r["meta"].get("usage") or []) + (r["meta"].get("auditor_usage") or [])),
        "cost_usd": None if None in costs else round(sum(costs), 4),  # type: ignore[arg-type]
    }


def budget(cases: Dict[str, Dict[str, Any]], case_ids: Sequence[str], model: str = MODEL) -> Dict[str, int]:
    """The run's call and token cap: the live eval's pre-run estimate for these sessions (k=1) times ``CAP_FACTOR``."""
    b = estimate(cases, [Session(c, model, 0) for c in case_ids])
    b["cap_calls"], b["cap_input_tokens"] = int(b["calls"] * CAP_FACTOR), int(b["est_input_tokens"] * CAP_FACTOR)
    return b


# --- the key -------------------------------------------------------------------------------------------------------------

KEY_REJECTED = "FAIL: the key was rejected before any turn; no row written"
KEY_UNREACHABLE = "FAIL: could not reach the API before any turn; no row written"
_KEY_LINE = re.compile(r"^\s*(?:export\s+)?ANTHROPIC_API_KEY\s*=(.*)$")


class KeyFileError(ValueError):
    """The key file has no usable ``ANTHROPIC_API_KEY`` line. The message never holds the key or any part of it."""


def key_from_file(path: Path) -> str:
    """The value of the ``ANTHROPIC_API_KEY`` line of an env file: an optional leading ``export``, surrounding single or
    double quotes and whitespace stripped. The last such line wins, as in a shell."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise KeyFileError(f"the key file {path} cannot be read ({type(exc).__name__})") from None
    value = None
    for line in lines:
        m = _KEY_LINE.match(line)
        if m:
            value = m.group(1).strip()
    if value is None:
        raise KeyFileError(f"the key file {path} has no ANTHROPIC_API_KEY line")
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1].strip()
    if not value:
        raise KeyFileError(f"the ANTHROPIC_API_KEY line in {path} has an empty value")
    return value


def check_key(client: Any) -> Optional[str]:
    """One request that bills no token (the models list, one entry) before any turn. None when the key is accepted,
    otherwise the one ``FAIL:`` line to print. The message names no part of the key."""
    import anthropic

    try:
        client.models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return KEY_REJECTED
    except anthropic.APIConnectionError:  # APITimeoutError included
        return KEY_UNREACHABLE
    except anthropic.APIStatusError as exc:
        return f"FAIL: the key check got HTTP {exc.status_code} ({type(exc).__name__}) before any turn; no row written"
    return None


# --- a run that measured nothing -----------------------------------------------------------------------------------------


class NothingMeasured(RuntimeError):
    """Every turn crashed and no call billed a token: the run is not a measurement, so it writes no row."""


def _billed(records: Sequence[Dict[str, Any]], ledger_path: Optional[Path]) -> int:
    if ledger_path is not None and Path(ledger_path).exists():
        return int(json.loads(Path(ledger_path).read_text(encoding="utf-8")).get("billed_input_tokens") or 0)
    return sum(_usage_in(u) for r in records for u in (r["meta"].get("usage") or []) + (r["meta"].get("auditor_usage") or []))


def first_crash_if_nothing_measured(records: Sequence[Dict[str, Any]], ledger_path: Optional[Path] = None) -> Optional[str]:
    """The first crash's exception type when every turn ended in a crash and nothing was billed; otherwise None."""
    causes = [(r.get("termination") or {}).get("cause") or "" for r in records]
    if not records or not all(c.startswith("crash:") for c in causes) or _billed(records, ledger_path) > 0:
        return None
    return causes[0].split(":", 1)[1]


# --- the run -------------------------------------------------------------------------------------------------------------


def run_canary(
    client: Any,
    cases: Dict[str, Dict[str, Any]],
    case_ids: Sequence[str],
    out_dir: Path,
    date: str,
    grader: Callable[[str], Dict[str, Any]],
    metrics_path: Path,
    workers: int = 3,
    model: str = MODEL,
    ledger_path: Optional[Path] = None,
    case_results_path: Optional[Path] = None,
    readme_path: Optional[Path] = None,
    log: Callable[[str], None] = print,
) -> Dict[str, Any]:
    """Run the cases once each (k=1) live, grade the traces, append one row. A budget abort propagates and appends nothing.
    A run in which every turn crashed and nothing was billed (``ledger_path``'s count, else the traces') raises
    ``NothingMeasured``: no grade, no row, and that date's run folder is removed so a rerun runs every session again.
    With ``case_results_path``, after the row the day's case lines are written from the same grade, and every earlier row
    with committed traces and no lines gets them from the same grader; with ``readme_path`` the case table is rendered
    again. Neither step can take the row back: a failure there is logged, the row stays."""
    if date in _dates(metrics_path):
        raise ValueError(f"metrics.jsonl already has a row for {date}: one row per run date")
    traces_dir = Path(out_dir) / date
    sessions = [Session(c, model, 0) for c in case_ids]
    run_all(client, cases, sessions, traces_dir, workers=workers, live=True)
    records = load_records(traces_dir / model, case_ids)
    crash = first_crash_if_nothing_measured(records, ledger_path)
    if crash is not None:
        n = len(records)
        calls = ""
        if ledger_path is not None and Path(ledger_path).exists():  # the ledger goes with the folder: keep its count here
            calls = f", {json.loads(Path(ledger_path).read_text(encoding='utf-8')).get('calls', 0)} calls sent"
        shutil.rmtree(traces_dir, ignore_errors=True)  # the date has no row (checked above), so the folder is this run's
        raise NothingMeasured(f"FAIL: every turn crashed ({n} of {n}, first error {crash}{calls}) and no call billed a token; no row written, the run folder removed")
    grade = grader(eval_report.concat_traces(traces_dir, model))
    row = build_row(records, grade, date, case_ids)
    append_row(metrics_path, row)
    if case_results_path is not None:
        try:
            fill_case_results(case_results_path, metrics_path, out_dir, grader, model, known={date: grade}, log=log)
            if readme_path is not None and Path(readme_path).exists():
                write_case_table(readme_path, metrics_path, case_results_path)
        except (Exception, SystemExit) as exc:
            log(f"the row is written; the case lines or the table were not ({type(exc).__name__}: {exc})")
    return row


# --- per-case results ----------------------------------------------------------------------------------------------------
# One line per run date and case in canary/case_results.jsonl, so a row's pass_count can be traced to the case that failed.
# A row may arrive without lines (a run from a branch cut before this file existed): nothing here demands that every row has
# them; a later `make canary`, or `canary.py cases`, fills them in from the committed traces.

NOT_GRADED = "not graded per case yet"
TABLE_START = "<!-- case-table:start (rendered by scripts/analysis/canary.py render-table; do not edit by hand) -->"
TABLE_END = "<!-- case-table:end -->"


def case_lines(grade: Dict[str, Any], date: str, case_ids: Sequence[str], repeat: int = 0) -> List[Dict[str, Any]]:
    """The per-case lines of one run, in ``case_ids`` order, from the grade the row was built from. A failed case carries its
    first failed turn, its root check and the failure texts (every failed turn's, in turn order, then the session's)."""
    by_case = {s["case_id"]: s for s in grade.get("sessions", []) if s.get("repeat", 0) == repeat and s["case_id"] in case_ids}
    missing = [c for c in case_ids if c not in by_case]
    if missing:
        raise ValueError(f"no graded session for {missing}")
    out = []
    for cid in case_ids:
        s = by_case[cid]
        line: Dict[str, Any] = {"date": date, "case_id": cid, "passed": bool(s["passed"])}
        if not s["passed"]:
            texts = [f for t in sorted(s.get("turns") or [], key=lambda t: t.get("turn", 0)) if not t.get("passed", True) for f in t.get("failures") or []]
            texts += list(s.get("session_failures") or [])
            line.update(first_failed_turn=s.get("first_failed_turn"), root_check=s.get("root_check"), failures=texts)
        out.append(line)
    return out


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    p = Path(path)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def write_case_results(path: Path, lines: Sequence[Dict[str, Any]], rows: Sequence[Dict[str, Any]]) -> None:
    """Write every line, ordered by date and, within a date, by that row's case order. The same input writes the same bytes."""
    order = {r["date"]: list(r.get("case_ids") or []) for r in rows}

    def key(x: Dict[str, Any]) -> Tuple[str, int, str]:
        ids = order.get(x["date"], [])
        return (x["date"], ids.index(x["case_id"]) if x["case_id"] in ids else len(ids), x["case_id"])

    text = "".join(json.dumps(x, sort_keys=True, ensure_ascii=False) + "\n" for x in sorted(lines, key=key))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    if not Path(path).exists() or Path(path).read_text(encoding="utf-8") != text:
        Path(path).write_text(text, encoding="utf-8")


def fill_case_results(
    results_path: Path,
    metrics_path: Path,
    runs_dir: Path,
    grader: Callable[[str], Dict[str, Any]],
    model: str = MODEL,
    known: Optional[Dict[str, Dict[str, Any]]] = None,
    regrade_all: bool = False,
    log: Callable[[str], None] = print,
) -> List[str]:
    """Give every row whose run folder holds traces its case lines, grading the committed traces again where no grade is
    ``known``. Rows that already have lines are kept (all of them regraded with ``regrade_all``). A date whose grade does
    not give the row's ``pass_count``, or whose grading fails, gets no lines and a note through ``log``; the other dates
    are still written. Returns the dates that were (re)written."""
    rows = read_jsonl(metrics_path)
    have = read_jsonl(results_path)
    graded = {x["date"] for x in have}
    known = known or {}
    done: List[str] = []
    for row in rows:
        date = row["date"]
        if date in graded and not regrade_all and date not in known:
            continue
        ids = list(row.get("case_ids") or [])
        if date in known:
            grade = known[date]
        else:
            if not load_records(Path(runs_dir) / date / model, ids):
                log(f"{date}: no committed traces under {Path(runs_dir).name}/{date}/{model}; {NOT_GRADED}")
                continue
            try:
                grade = grader(eval_report.concat_traces(Path(runs_dir) / date, model))
            except (Exception, SystemExit) as exc:  # the wilco wrapper raises SystemExit; a paid row must outlive it
                log(f"{date}: grading the committed traces failed ({type(exc).__name__}: {exc}); {NOT_GRADED}")
                continue
        try:
            lines = case_lines(grade, date, ids)
        except ValueError as exc:
            log(f"{date}: {exc}; {NOT_GRADED}")
            continue
        passed = sum(1 for x in lines if x["passed"])
        if passed != row.get("pass_count"):
            log(f"{date}: the grade passes {passed} cases, the row says {row.get('pass_count')}; no lines written for this date")
            continue
        have = [x for x in have if x["date"] != date] + lines
        done.append(date)
    write_case_results(results_path, have, rows)
    return done


def _cell(line: Optional[Dict[str, Any]]) -> str:
    if line is None:
        return "not run"
    if line["passed"]:
        return "pass"
    turn = line.get("first_failed_turn")
    return f"`{line.get('root_check')}`" + (f" (turn {turn})" if turn is not None else " (session)")


def render_case_table(rows: Sequence[Dict[str, Any]], lines: Sequence[Dict[str, Any]]) -> str:
    """The case-by-date table (one line per row, one column per case) and the sentences under it, from the rows and the
    case lines only. A row without lines shows as not graded per case yet."""
    by_date: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for x in lines:
        by_date.setdefault(x["date"], {})[x["case_id"]] = x
    cols: List[str] = []
    for r in rows:
        cols += [c for c in r.get("case_ids") or [] if c not in cols]
    out = ["| date | passed | " + " | ".join(f"`{c}`" for c in cols) + " |", "|---|---|" + "---|" * len(cols)]
    ungraded = []
    for r in rows:
        got = by_date.get(r["date"])
        if got is None:
            ungraded.append(r["date"])
            cells = [NOT_GRADED if c in (r.get("case_ids") or []) else "not run" for c in cols]
        else:
            cells = [_cell(got.get(c)) for c in cols]
        out.append(f"| {r['date']} | {r.get('pass_count')} of {r.get('cases_graded')} | " + " | ".join(cells) + " |")
    graded_rows = [r for r in rows if r["date"] in by_date]
    groups: Dict[Tuple[str, Any, Any], List[str]] = {}
    for r in graded_rows:
        for x in by_date[r["date"]].values():
            if not x["passed"]:
                groups.setdefault((x["case_id"], x.get("root_check"), x.get("first_failed_turn")), []).append(r["date"])
    out.append("")
    if not graded_rows:
        out.append("No row is graded per case yet.")
    elif not groups:
        out.append(f"Every case passed in each of the {len(graded_rows)} rows graded per case.")
    else:
        for (cid, check, turn), dates in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0][0])):
            where = f"at turn {turn}" if turn is not None else "on the session"
            span = dates[0] if len(dates) == 1 else f"{dates[0]} to {dates[-1]}"
            out.append(f"`{cid}` failed `{check}` {where} in {len(dates)} of the {len(graded_rows)} rows graded per case ({span}).")
        failing = {k[0] for k in groups}
        rest = [c for c in cols if c not in failing]
        if rest:
            out.append("No other case failed in those rows.")
    if ungraded:
        out.append(f"{len(ungraded)} row{'s' if len(ungraded) != 1 else ''} not graded per case yet ({', '.join(ungraded)}).")
    return "\n".join(out) + "\n"


def replace_case_table(page: str, table: str) -> str:
    if TABLE_START not in page or TABLE_END not in page:
        raise ValueError("the page has no case-table markers")
    head, rest = page.split(TABLE_START, 1)
    _old, tail = rest.split(TABLE_END, 1)
    return f"{head}{TABLE_START}\n{table}{TABLE_END}{tail}"


def case_table_block(page: str) -> Optional[str]:
    """The rendered text between the markers, or None when the page has none."""
    if TABLE_START not in page or TABLE_END not in page:
        return None
    return page.split(TABLE_START, 1)[1].split(TABLE_END, 1)[0].lstrip("\n")


def write_case_table(readme_path: Path, metrics_path: Path, results_path: Path) -> bool:
    """Render the table into the page. True when the page changed."""
    p = Path(readme_path)
    page = p.read_text(encoding="utf-8")
    new = replace_case_table(page, render_case_table(read_jsonl(metrics_path), read_jsonl(results_path)))
    if new != page:
        p.write_text(new, encoding="utf-8")
        return True
    return False


def case_report(lines: Sequence[Dict[str, Any]], date: str) -> List[str]:
    """What `make canary-check` prints about the cases of one row: each failed case with its turn, check and first failure
    text; or that all passed; or that the row is not graded per case yet."""
    mine = [x for x in lines if x["date"] == date]
    if not mine:
        return [f"cases: {NOT_GRADED}"]
    failed = [x for x in mine if not x["passed"]]
    if not failed:
        return [f"cases: all {len(mine)} passed"]
    out = [f"cases: {len(mine) - len(failed)} of {len(mine)} passed"]
    for x in failed:
        turn = x.get("first_failed_turn")
        first = (x.get("failures") or ["(no failure text)"])[0]
        out.append(f"FAILED case {x['case_id']}: turn {turn if turn is not None else '(session)'}, check {x.get('root_check')}: {first}")
    return out
