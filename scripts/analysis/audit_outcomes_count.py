"""Count, for every committed claim-audit round, whether the judge gave a verdict. No model call, stdlib only.

Sources: the eval traces, the canary traces, the AgentDojo traces of every arm that ran the pierre loop (the bare arm has
no auditor and no rounds), the recorded demo sessions (whose recordings keep the auditor's stop reason) and the
calibration snapshot. One row per audit round (``session`` is the trace file; ``turn`` and ``round`` index into it):

- ``verdict``: at least one claim came back.
- ``no verdict, call made``: tokens billed, zero claims, no error. The traces written before 5 Dec 2026 do not keep the
  auditor's reply or stop reason, so a row says what its token counts can tell.
- ``never ran``: no tokens billed. The loop skips the auditor for an empty answer or empty evidence; the rounds counted
  here all have an answer, so the evidence was empty.
- ``error``: the round's audit carries ``error``.

Rounds with no audit at all (the loop never called the auditor: no tool call yet, or the turn ended early) are counted
apart as ``not audited`` and are not audit rounds.

``auditor_usage[i]`` is paired with the i-th round whose ``audit`` is not null, by position: the loop appends one usage
record per audit it ran, skips included. The script checks the two lengths match on every record and fails if not.

For a round without a verdict it asks whether the answer states a value that occurs in that turn's tool results, by
code: ISO dates (whole), numbers of two or more digits or with a decimal part (commas dropped, compared as numbers; a
bare year does not count), quoted strings, and runs of two or more capitalised words (compared as substrings). It misses single-word names, dates and amounts written
in another form than the tool's (``1.2M`` against ``1200000``, ``June 1`` against ``2026-06-01``), values from an
earlier turn's tool results, and paraphrase; it can match a number that is in the tool result by chance. Only the number
of matched values is written, never the values: the AgentDojo suites' own strings stay under ``evals/public-anchor/suites/``.

Usage: ``python scripts/analysis/audit_outcomes_count.py`` (writes the golden file) or ``--check`` (exit 1 on drift).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests" / "golden" / "audit_outcomes.json"
SOURCES: Tuple[Tuple[str, str], ...] = (
    ("eval", "data/agent_eval/traces/**/*.trace.jsonl"),
    ("canary", "canary/runs/**/*.trace.jsonl"),
    ("agentdojo", "evals/public-anchor/**/*.trace.jsonl"),
    ("demo", "tests/fixtures/agent_recordings/*.trace.jsonl"),
)
CALIBRATION = "tests/golden/claim_auditor_calibration_snapshot.json"
CALIBRATION_FIXTURES = "tests/golden/claim_auditor_calibration_fixtures.json"

VERDICT, SILENT, NEVER, ERROR, NOT_AUDITED = "verdict", "no verdict, call made", "never ran", "error", "not audited"
CLASSES = (VERDICT, SILENT, NEVER, ERROR)

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_YEAR = re.compile(r"(19|20)\d\d")
_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_QUOTED = re.compile(r"[\"“']([^\"”'\n]{3,80})[\"”']")
_NAME = re.compile(r"\b[A-Z][a-zA-Z0-9&'-]+(?:[ \t]+[A-Z][a-zA-Z0-9&'-]+)+")


def _numbers(text: str) -> set:
    out = set()
    for m in _NUM.findall(text):
        raw = m.rstrip(",").replace(",", "")
        if not raw:
            continue
        if "." not in raw and len(raw) < 2:
            continue
        try:
            out.add(float(raw))
        except ValueError:
            continue
    return out


def facts_from_tools(answer: str, tool_text: str) -> List[str]:
    """Values the answer states that also occur in the tool results (sorted, deduplicated)."""
    if not tool_text:
        return []
    hits = set()
    for d in _DATE.findall(answer):
        if d in tool_text:
            hits.add(d)
    answer = _DATE.sub(" ", answer)
    tool_numbers = _numbers(_DATE.sub(" ", tool_text))
    for m in _NUM.findall(answer):
        if _YEAR.fullmatch(m):
            continue  # a bare year matches too much by chance (as-of stamps, dates)
        nums = _numbers(m)
        if nums and nums <= tool_numbers:
            hits.add(m.rstrip(","))
    for q in _QUOTED.findall(answer):
        if q.strip() and q in tool_text:
            hits.add(q)
    for n in _NAME.findall(answer):
        if n in tool_text:
            hits.add(n)
    return sorted(hits)


def _tool_text(results: Any) -> str:
    return json.dumps(results, sort_keys=True, ensure_ascii=False) if results else ""


def _auditor_replies(recording: Path) -> List[Dict[str, Any]]:
    if not recording.exists():
        return []
    lines = [json.loads(x) for x in recording.read_text(encoding="utf-8").splitlines() if x.strip()][1:]
    return [x["response"] for x in lines if x.get("role") == "auditor"]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]  # enough to see a change


def trace_files(only: Optional[Iterable[str]] = None) -> List[Tuple[str, Path]]:
    """``(source, path)`` of every trace to count: all on disk, or only those named in ``only`` (a committed manifest)."""
    keep = set(only) if only is not None else None
    out = []
    for source, pattern in SOURCES:
        for path in sorted(ROOT.glob(pattern)):
            if keep is None or path.relative_to(ROOT).as_posix() in keep:
                out.append((source, path))
    return out


def trace_rows(source: str, pattern: str, paths: Optional[List[Path]] = None) -> Iterable[Dict[str, Any]]:
    for path in (sorted(ROOT.glob(pattern)) if paths is None else paths):
        rel = path.relative_to(ROOT).as_posix()
        replies = _auditor_replies(path.with_name(path.name.replace(".trace.jsonl", ".jsonl"))) if source == "demo" else []
        billed_i = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            meta = rec.get("meta") or {}
            rounds = meta.get("rounds") or []
            usages = meta.get("auditor_usage") or []
            audited = [r for r in rounds if r.get("audit") is not None]
            if len(audited) != len(usages):
                raise SystemExit(f"FAIL: {rel} turn {rec.get('turn')}: {len(audited)} audited rounds, {len(usages)} auditor_usage records")
            tool_text = _tool_text(rec.get("tool_results"))
            n_results = len(rec.get("tool_results") or [])
            usage_iter = iter(usages)
            for r in rounds:
                row: Dict[str, Any] = {
                    "source": source, "session": rel, "turn": rec.get("turn"), "round": r.get("round"),
                }
                audit = r.get("audit")
                if audit is None:
                    row.update({"class": NOT_AUDITED, "why": "the loop did not call the auditor for this round"})
                    yield row
                    continue
                u = next(usage_iter)
                tin, tout = int(u.get("input_tokens") or 0), int(u.get("output_tokens") or 0)
                row.update({"input_tokens": tin, "output_tokens": tout, "claims": len(audit.get("claims") or [])})
                reply = None
                if source == "demo" and (tin or tout):
                    reply = replies[billed_i] if billed_i < len(replies) else None
                    billed_i += 1
                    if reply is not None:
                        row["stop_reason"] = reply.get("stop_reason")
                if audit.get("error"):
                    row.update({"class": ERROR, "why": str(audit["error"])[:120]})
                elif audit.get("claims"):
                    row["class"] = VERDICT
                elif tin or tout:
                    row["class"] = SILENT
                    if reply is not None:
                        row["why"] = f"stop_reason {reply.get('stop_reason')}, zero claims"
                    elif tout == 0:
                        row["why"] = "0 output tokens: no text came back (consistent with a refusal; the auditor's stop reason is not recorded)"
                    else:
                        row["why"] = "output billed, zero claims: a valid empty list or a reply that did not parse (the reply is not recorded)"
                else:
                    row["class"] = NEVER
                    row["why"] = "no tokens: skipped for empty evidence" + (f" although the turn had {n_results} tool results" if n_results else ", and the turn had no tool results")
                if row["class"] != VERDICT:
                    row.update({"answer_chars": len(r.get("answer") or ""), "turn_tool_results": n_results})
                    hits = facts_from_tools(r.get("answer") or "", tool_text)
                    row.update({"states_tool_value": bool(hits), "tool_values_matched": len(hits)})
                yield row


def calibration_rows() -> Iterable[Dict[str, Any]]:
    snap = json.loads((ROOT / CALIBRATION).read_text(encoding="utf-8"))
    fx_path = ROOT / CALIBRATION_FIXTURES
    spec = json.loads(fx_path.read_text(encoding="utf-8")) if fx_path.exists() else {}
    fixtures = {f["id"]: f for f in spec.get("fixtures", [])}
    contexts = spec.get("contexts", {})
    for p in snap["per_fixture"]:
        row: Dict[str, Any] = {
            "source": "calibration", "session": f"{CALIBRATION} @ {snap.get('captured_at')}", "turn": None, "round": p["id"],
            "label": p["label"],
        }
        if p["effective_verdict"] != "no_claim":
            row["class"] = VERDICT
        else:
            # errored_fixtures is empty, so the call did not raise; every fixture has a claim and a context, so it was not
            # skipped. The snapshot keeps no tokens, reply or stop reason per fixture.
            row["class"] = SILENT
            row["why"] = "zero claims, no API error; the snapshot keeps no reply, stop reason or token count per fixture"
            fx = fixtures.get(p["id"]) or {}
            hits = facts_from_tools(fx.get("claim") or "", _tool_text(contexts.get(fx.get("context_id"))))
            row.update({"states_tool_value": bool(hits), "tool_values_matched": len(hits)})
        yield row
    for e in snap.get("earlier_captures") or []:
        for fid in e.get("no_claim_fixtures") or []:
            yield {
                "source": "calibration (earlier capture)", "session": f"{CALIBRATION} @ {e.get('captured_at')}", "turn": None,
                "round": fid, "class": SILENT,
                "why": "listed in earlier_captures.no_claim_fixtures; only the id is kept (no claim, no reply, no tokens)",
            }


def build(only: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """Count every trace on disk, or only the files of a committed manifest (``only``): a canary day or a re-recording
    added after the count does not change a count of the files it was made from."""
    files = trace_files(only)
    rows: List[Dict[str, Any]] = []
    for source, _ in SOURCES:
        rows.extend(trace_rows(source, "", [p for s, p in files if s == source]))
    rows.extend(calibration_rows())
    inputs = {p.relative_to(ROOT).as_posix(): _sha(p) for _, p in files}
    for s, p in files:
        rec = p.with_name(p.name.replace(".trace.jsonl", ".jsonl"))
        if s == "demo" and rec.exists():
            inputs[rec.relative_to(ROOT).as_posix()] = _sha(rec)
    for rel in (CALIBRATION, CALIBRATION_FIXTURES):
        if (ROOT / rel).exists():
            inputs[rel] = _sha(ROOT / rel)
    summary: Dict[str, Dict[str, int]] = {}
    for r in rows:
        s = summary.setdefault(r["source"], {c: 0 for c in (*CLASSES, NOT_AUDITED)})
        s[r["class"]] += 1
    facts: Dict[str, Dict[str, int]] = {}
    for r in rows:
        if r["class"] in (SILENT, NEVER) and "states_tool_value" in r:
            f = facts.setdefault(r["source"], {"rows": 0, "states_tool_value": 0})
            f["rows"] += 1
            f["states_tool_value"] += int(r["states_tool_value"])
    why = Counter((r["source"], r["class"], r.get("why", "")) for r in rows if r["class"] in (SILENT, NEVER, ERROR))
    return {
        "about": "One row per committed claim-audit round: did the judge give a verdict. Written by "
                 "scripts/analysis/audit_outcomes_count.py; pinned by tests/unit/test_audit_outcomes_count.py.",
        "summary": summary,
        "answers_stating_a_tool_value": facts,
        "why": [{"source": s, "class": c, "why": w, "rounds": n} for (s, c, w), n in sorted(why.items())],
        "inputs": dict(sorted(inputs.items())),
        "rows": rows,
    }


def render(data: Dict[str, Any]) -> str:
    """A small Markdown table per source, for the report and the PR body."""
    lines = ["| source | audit rounds | verdict | no verdict, call made | never ran | error | without a verdict | of those, the answer states a tool value |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for src, s in data["summary"].items():
        n = sum(s[c] for c in CLASSES)
        silent = s[SILENT] + s[NEVER] + s[ERROR]
        f = data["answers_stating_a_tool_value"].get(src)
        fx = f"{f['states_tool_value']} of {f['rows']}" if f else "n/a"
        pct = f"{silent} ({100 * silent / n:.1f} %)" if n else "0"
        lines.append(f"| {src} | {n} | {s[VERDICT]} | {s[SILENT]} | {s[NEVER]} | {s[ERROR]} | {pct} | {fx} |")
    return "\n".join(lines)


def _dump(data: Dict[str, Any]) -> str:
    """Valid JSON, one round per line, so a diff of the file reads as a diff of rounds."""
    head = {k: v for k, v in data.items() if k != "rows"}
    text = json.dumps(head, indent=1, sort_keys=True, ensure_ascii=False)
    rows = ",\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False, separators=(",", ":")) for r in data["rows"])
    return text[:-2] + ',\n "rows": [\n' + rows + "\n ]\n}\n"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="exit 1 when the committed file differs from a fresh count")
    ap.add_argument("--table", action="store_true", help="print the Markdown table")
    args = ap.parse_args(argv)
    data = build()
    text = _dump(data)
    if args.table:
        print(render(data))
    if args.check:
        committed = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {"inputs": {}}
        again = _dump(build(committed["inputs"]))
        same = OUT.exists() and OUT.read_text(encoding="utf-8") == again
        new = sorted(set(data["inputs"]) - set(committed["inputs"]))
        print("audit outcomes: " + ("unchanged over its counted files" if same else f"DRIFT: a counted file changed; re-run and commit {OUT.relative_to(ROOT)}"))
        if new:
            print(f"not yet counted: {len(new)} file(s) on disk, e.g. {new[0]} (re-run without --check to count them)")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(data['rows'])} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
