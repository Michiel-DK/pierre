"""What the agent saw and the claim auditor did not, counted over the committed traces. No model call.

Two outputs. The hand-read golden, tests/golden/audit_context_gaps.json, covers the data/agent_eval traces only: they
do not change, so every verdict in it stays read. The canary traces grow every weekday; they are counted in
canary/audit_context_gaps.md, a table decided by code alone (no reading), re-rendered by `make canary`.

For every turn: which fields on tests/unit/audit_context_left_out.json its tool results showed the agent. For every
``fabricated`` and ``unverifiable`` verdict: the claim, and whether it is about a value the agent had been shown that
the auditor's evidence lacked at the time of that audit.

The evidence is rebuilt the way the session built it: from every tool call of the session up to that audit round, with
the audit-context code of the day. Traces recorded before the change of 19 Nov 2026 were audited without other_matches,
geographies and the fund-size keys; they are rebuilt with that older key list.

A verdict is matched by code when a value missing from the evidence occurs in the claim text as a whole token. Every
verdict is also read, and the reading is committed in tests/golden/audit_context_gaps_readings.json: the class it gives
wins, and ``how`` says whether code alone found it. In the canary table a verdict traces to a left-out value when code
finds one, and is "not decided" otherwise; the canary verdicts read on 2026-12-04 keep that reading in a column of their
own (canary/audit_context_gaps_readings.json, frozen: no new canary verdict is read).

    python scripts/analysis/audit_context_gaps.py                   # write tests/golden/audit_context_gaps.json
    python scripts/analysis/audit_context_gaps.py --check           # exit 1 when the committed file differs
    python scripts/analysis/audit_context_gaps.py --table           # print the readable tables
    python scripts/analysis/audit_context_gaps.py --canary          # write canary/audit_context_gaps.md (make canary runs it)
    python scripts/analysis/audit_context_gaps.py --canary --check  # exit 1 when the committed table differs
"""
from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pierre.agent import _audit_context  # noqa: E402
from pierre.agent._audit_coverage import evidence, evidence_texts, leaves, occurs, value_text  # noqa: E402

LEFT_OUT = ROOT / "tests" / "unit" / "audit_context_left_out.json"
OUT = ROOT / "tests" / "golden" / "audit_context_gaps.json"
READINGS = ROOT / "tests" / "golden" / "audit_context_gaps_readings.json"
CANARY_TABLE = ROOT / "canary" / "audit_context_gaps.md"
CANARY_READINGS = ROOT / "canary" / "audit_context_gaps_readings.json"
EVAL_GLOB = "data/agent_eval/traces/*/*.trace.jsonl"
CANARY_GLOB = "canary/runs/*/*/*.trace.jsonl"

# The profile keys before the change of 19 Nov 2026, and the trace sets audited with them: the eval traces (13 Nov)
# and the canary rows of 17, 18 and 19 Nov, all recorded before that change.
OLD_PROFILE_KEYS = ("firm_name", "hq", "stages", "focus_areas", "description", "portfolio_count", "fit_note")
AUDITED_WITH_OLD_KEYS = ("data/agent_eval/traces/", "canary/runs/2026-11-17/", "canary/runs/2026-11-18/", "canary/runs/2026-11-19/")
VERDICTS = ("fabricated", "unverifiable")
# Carried since the change that added this script, so carried by no committed trace's audit: a not-found lookup (a
# tool_errors line) and search_portfolio's similarity (inside the company description). as_audited() takes them out.
ADDED_HERE = ("lookup_firm[not_found].firm_name", "lookup_firm[not_found].message", "search_portfolio.companies[].similarity")
# Carried since the demo sessions were recorded again (5 Dec 2026): a firm's category, the
# members of a saved list and a raise-fit check's count. Every eval trace and every canary row up to RERECORD_DATE was
# audited without them; as_audited() takes them out of those. A canary row dated later was audited with them.
ADDED_WITH_RERECORD = ("check_raise_fit.count", "create_saved_list.firm_slugs[]", "lookup_firm.category")
RERECORD_DATE = "2026-12-05"


@contextlib.contextmanager
def profile_keys(keys: Tuple[str, ...]) -> Iterator[None]:
    saved = _audit_context._PROFILE_KEYS
    _audit_context._PROFILE_KEYS = keys
    try:
        yield
    finally:
        _audit_context._PROFILE_KEYS = saved


def trace_files() -> List[Path]:
    """The traces of the hand-read golden: data/agent_eval only."""
    return sorted(ROOT.glob(EVAL_GLOB))


def canary_trace_files() -> List[Path]:
    return sorted(ROOT.glob(CANARY_GLOB))


def round_calls(record: Dict[str, Any]) -> Tuple[List[int], bool]:
    """How many of the turn's tool calls each audit round had been made by then, and whether that split is exact.

    The trace keeps the turn's calls in order and each round's model-call count (``steps``), with one stop reason per
    model call. When every ``tool_use`` stop made exactly one call, the split is exact. When repair rounds made no call,
    every call came before round 0's audit. Otherwise every round is given the whole turn (the superset).
    """
    rounds, stops, n = record["meta"]["rounds"], record["meta"].get("stop_reasons") or [], len(record["tool_calls"])
    uses, at = [], 0
    for r in rounds:
        uses.append(sum(1 for s in stops[at:at + r["steps"]] if s == "tool_use"))
        at += r["steps"]
    if sum(uses) == n:
        return [sum(uses[: i + 1]) for i in range(len(rounds))], True
    if sum(uses[1:]) == 0:
        return [n] * len(rounds), True
    return [n] * len(rounds), False


def audited_before_rerecord(rel: str) -> bool:
    """Whether the trace at ``rel`` was audited before ADDED_WITH_RERECORD: every eval trace, canary rows up to RERECORD_DATE."""
    if rel.startswith("canary/runs/"):
        return rel.split("/")[2] <= RERECORD_DATE
    return True


def as_audited(ev: Dict[str, Any], before_rerecord: bool = True) -> Dict[str, Any]:
    """The evidence without what ADDED_HERE added (and, before the re-record, ADDED_WITH_RERECORD): what the auditor was sent."""
    ev = json.loads(json.dumps(ev))
    if before_rerecord:
        ev["firm_profiles"] = [
            {k: v for k, v in p.items() if k != "category"} for p in ev.get("firm_profiles") or [] if p.get("firm_name") != "(raise-fit check)"
        ]
        ev["actions_taken"] = [re.sub(r"(^Saved list .*) Firms: .*$", r"\1", a, count=1) for a in ev.get("actions_taken") or []]
    for company in ev.get("portfolio_companies") or []:
        company["description"] = re.sub(r"; similarity [^\]]*\]", "]", company.get("description") or "", count=1)
    ev["tool_errors"] = [e for e in ev.get("tool_errors") or [] if not (e.startswith("lookup_firm(") and "): No firm named " in e)]
    return ev


def _gap_values(calls, results, keys, before_rerecord: bool = True) -> List[Tuple[str, Any, str]]:
    """(field, value, kind) for every value the session had shown the agent that the evidence of the day lacked."""
    with profile_keys(keys):
        then = evidence_texts(as_audited(evidence(calls, results), before_rerecord))
    now = evidence_texts(evidence(calls, results))
    left_out = set(json.loads(LEFT_OUT.read_text(encoding="utf-8"))["fields"])
    out, seen = [], set()
    for call, result in zip(calls, results):
        for field, value in leaves(call["tool"], result):
            if value_text(value) is None or (field, value_text(value)) in seen or occurs(value, then):
                continue
            seen.add((field, value_text(value)))
            if field in left_out:
                kind = "left out"
            elif occurs(value, now):
                kind = "added since"  # carried today, not at the time of this audit
            else:
                kind = "cut"  # a carried field whose value the auditor's summary cut (a row cap or a length cap)
            out.append((field, value, kind))
    return out


def _claim_hits(claim: str, gaps: List[Tuple[str, Any, str]]) -> List[Dict[str, Any]]:
    return [
        {"field": f, "value": value_text(v), "kind": k}
        for f, v, k in gaps
        if len(value_text(v)) > 1 and occurs(v, [claim])
    ]


def _left_out_fields() -> Dict[str, Dict[str, Any]]:
    left_out = json.loads(LEFT_OUT.read_text(encoding="utf-8"))["fields"]
    left_out.update({f: {"reason": "fact", "why": "carried since this change"} for f in ADDED_HERE})
    left_out.update({f: {"reason": "fact", "why": "carried since the re-record of 5 Dec 2026"} for f in ADDED_WITH_RERECORD})
    return left_out


def _scan(paths: List[Path], readings: Dict[str, Any], left_out: Dict[str, Any]) -> Dict[str, Any]:
    turns_by_field = {f: 0 for f in left_out}
    turns, turns_any, inexact = 0, 0, 0
    verdicts: List[Dict[str, Any]] = []
    for path in paths:
        rel = path.relative_to(ROOT).as_posix()
        keys = OLD_PROFILE_KEYS if rel.startswith(AUDITED_WITH_OLD_KEYS) else _audit_context._PROFILE_KEYS
        calls: List[Dict[str, Any]] = []
        results: List[Any] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            turns += 1
            shown = {
                field
                for call, result in zip(record["tool_calls"], record["tool_results"])
                for field, value in leaves(call["tool"], result)
                if value not in (None, "")
            }
            for field in shown & set(left_out):
                turns_by_field[field] += 1
            turns_any += bool(shown & set(left_out))
            made, exact = round_calls(record)
            for rnd, n_calls in zip(record["meta"]["rounds"], made):
                claims = [c for c in ((rnd.get("audit") or {}).get("claims") or []) if c["verdict"] in VERDICTS]
                if not claims:
                    continue
                inexact += not exact
                all_calls, all_results = calls + record["tool_calls"][:n_calls], results + record["tool_results"][:n_calls]
                gaps = _gap_values(all_calls, all_results, keys, audited_before_rerecord(rel))
                for i, claim in enumerate(rnd["audit"]["claims"]):
                    if claim["verdict"] not in VERDICTS:
                        continue
                    key = f"{rel}:{record['turn']}:{rnd['round']}:{i}"
                    hits = _claim_hits(claim["claim_text"], gaps)
                    reading = readings.get(key, {})
                    verdicts.append(
                        {
                            "key": key,
                            "trace": rel,
                            "turn": record["turn"],
                            "round": rnd["round"],
                            "verdict": claim["verdict"],
                            "claim": claim["claim_text"],
                            "auditor_evidence": claim.get("evidence"),
                            "code_hits": hits,
                            "about_left_out_value": reading.get("about_left_out_value"),
                            "gap_kind": reading.get("gap_kind"),
                            "how": ("code" if hits else "read") if reading.get("about_left_out_value") else "read",
                            "note": reading.get("note"),
                            "split_exact": exact,
                        }
                    )
            calls += record["tool_calls"]
            results += record["tool_results"]
    return {"turns_by_field": turns_by_field, "turns": turns, "turns_any": turns_any, "inexact": inexact, "verdicts": verdicts}


def build() -> Dict[str, Any]:
    """The hand-read golden: the data/agent_eval traces, every verdict read in READINGS."""
    left_out = _left_out_fields()
    readings = json.loads(READINGS.read_text(encoding="utf-8"))["readings"] if READINGS.exists() else {}
    scan = _scan(trace_files(), readings, left_out)
    verdicts = scan["verdicts"]
    summary: Dict[str, Any] = {
        "trace_files": len(trace_files()),
        "turns": scan["turns"],
        "turns_showing_a_left_out_field": scan["turns_any"],
        "audit_rounds_with_inexact_call_split": scan["inexact"],
    }
    for v in VERDICTS:
        rows = [r for r in verdicts if r["verdict"] == v]
        summary[v] = {
            "total": len(rows),
            "about_left_out_value": sum(1 for r in rows if r["about_left_out_value"]),
            "of_which_still_left_out_today": sum(1 for r in rows if r["about_left_out_value"] and r["gap_kind"] == "left out"),
            "unread": sum(1 for r in rows if r["about_left_out_value"] is None),
        }
    return {
        "about": "Generated by scripts/analysis/audit_context_gaps.py from the committed data/agent_eval traces; do not edit by hand.",
        "summary": summary,
        "turns_by_left_out_field": {
            f: {
                "turns": scan["turns_by_field"][f],
                "reason": left_out[f]["reason"],
                "carried_since_this_change": f in ADDED_HERE,
                "carried_since_rerecord": f in ADDED_WITH_RERECORD,
            }
            for f in sorted(scan["turns_by_field"])
        },
        "verdicts": verdicts,
    }


def _cell(text: Any) -> str:
    return str(text if text is not None else "").replace("|", "/").replace("\n", " ")


def _code_decision(hits: List[Dict[str, Any]]) -> str:
    """Whether code traces the claim to a value the agent was shown and the auditor's evidence lacked at the time."""
    if not hits:
        return "not decided"
    kinds = {"left out": "left out", "added since": "added since", "cut": "cut by a cap"}
    fields = sorted({(h["field"], kinds[h["kind"]]) for h in hits})
    return "yes: " + ", ".join(f"`{f}` ({k})" for f, k in fields)


def render_canary() -> str:
    """canary/audit_context_gaps.md: the canary traces, decided by code. No hand reading is needed for a new row."""
    left_out = _left_out_fields()
    frozen = json.loads(CANARY_READINGS.read_text(encoding="utf-8"))["readings"] if CANARY_READINGS.exists() else {}
    files = canary_trace_files()
    scan = _scan(files, {}, left_out)
    verdicts = scan["verdicts"]
    decided = {v: sum(1 for r in verdicts if r["verdict"] == v and r["code_hits"]) for v in VERDICTS}
    totals = {v: sum(1 for r in verdicts if r["verdict"] == v) for v in VERDICTS}
    lines = [
        "# canary: what the agent saw and the claim auditor did not",
        "",
        "Generated by `python scripts/analysis/audit_context_gaps.py --canary` from `canary/runs/`; do not edit by hand.",
        "`make canary` re-renders it, and a test compares it with a fresh render. No model call. The hand-read count over",
        "the `data/agent_eval` traces is `tests/golden/audit_context_gaps.json`.",
        "",
        f"- canary trace files: {len(files)}; turns: {scan['turns']}; turns that showed the agent at least one left-out field: {scan['turns_any']}",
        f"- audit rounds whose tool calls could not be split exactly (given the whole turn's calls): {scan['inexact']}",
    ]
    for v in VERDICTS:
        lines.append(f"- `{v}` verdicts: {totals[v]}; traced by code to a value the auditor's evidence lacked: {decided[v]}; not decided by code: {totals[v] - decided[v]}")
    lines += [
        "",
        "A verdict traces to a value when that value, shown to the agent by a tool and missing from the auditor's evidence at the",
        "time of the audit, occurs in the claim as a whole token. `left out`: a field on `tests/unit/audit_context_left_out.json`;",
        "`added since`: carried today, not at the time; `cut by a cap`: a carried field whose value the summary cut. \"not decided\":",
        "code finds no such value; the claim may still be about one (a paraphrase, a count). The last column is the reading of",
        "2026-12-04 (`canary/audit_context_gaps_readings.json`, frozen); later rows have none.",
        "",
        "## Canary turns that showed each left-out field",
        "",
        "| left-out field | reason | canary turns that showed it |",
        "|---|---|---:|",
    ]
    for f in sorted(scan["turns_by_field"], key=lambda f: (-scan["turns_by_field"][f], f)):
        since = " (carried since 4 Dec 2026)" if f in ADDED_HERE else " (carried since 5 Dec 2026)" if f in ADDED_WITH_RERECORD else ""
        lines.append(f"| `{f}`{since} | {left_out[f]['reason']} | {scan['turns_by_field'][f]} |")
    lines += [
        "",
        "## `fabricated` and `unverifiable` canary verdicts",
        "",
        "| verdict | trace | turn.round | claim | traces to a left-out value (code) | read on 2026-12-04 |",
        "|---|---|---|---|---|---|",
    ]
    for r in verdicts:
        trace = r["trace"].replace("canary/runs/", "").replace(".trace.jsonl", "")
        split = "" if r["split_exact"] else " (whole turn's calls)"
        reading = frozen.get(r["key"])
        read = "-" if reading is None else ({True: f"yes ({reading['gap_kind']})", False: "no"}[reading["about_left_out_value"]] + f": {reading['note']}")
        lines.append(f"| {r['verdict']} | {trace} | {r['turn']}.{r['round']}{split} | {_cell(r['claim'])} | {_code_decision(r['code_hits'])} | {_cell(read)} |")
    return "\n".join(lines) + "\n"


def render(data: Dict[str, Any]) -> str:
    lines = ["| left-out field | reason | turns that showed it |", "|---|---|---:|"]
    for f, row in sorted(data["turns_by_left_out_field"].items(), key=lambda kv: (-kv[1]["turns"], kv[0])):
        since = " (carried since this change)" if row["carried_since_this_change"] else " (carried since the re-record)" if row.get("carried_since_rerecord") else ""
        lines.append(f"| `{f}`{since} | {row['reason']} | {row['turns']} |")
    lines += ["", "| verdict | trace | turn.round | claim | about a left-out value | how | note |", "|---|---|---|---|---|---|---|"]
    for r in data["verdicts"]:
        trace = r["trace"].replace("data/agent_eval/traces/", "eval/").replace(".trace.jsonl", "")
        about = {True: f"yes ({r['gap_kind']})", False: "no", None: "unread"}[r["about_left_out_value"]]
        claim = r["claim"].replace("|", "/").replace("\n", " ")
        lines.append(f"| {r['verdict']} | {trace} | {r['turn']}.{r['round']} | {claim} | {about} | {r['how']} | {(r['note'] or '').replace('|', '/')} |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--table", action="store_true")
    ap.add_argument("--canary", action="store_true", help="the canary table (canary/audit_context_gaps.md) instead of the golden")
    args = ap.parse_args()
    if args.canary:
        table = render_canary()
        if args.check:
            same = CANARY_TABLE.exists() and CANARY_TABLE.read_text(encoding="utf-8") == table
            print("same" if same else f"differs: {CANARY_TABLE.relative_to(ROOT)}")
            return 0 if same else 1
        CANARY_TABLE.write_text(table, encoding="utf-8")
        print(f"wrote {CANARY_TABLE.relative_to(ROOT)}")
        return 0
    text = json.dumps(build(), indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    if args.table:
        print(render(json.loads(text)))
        return 0
    if args.check:
        same = OUT.exists() and OUT.read_text(encoding="utf-8") == text
        print("same" if same else f"differs: {OUT.relative_to(ROOT)}")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
