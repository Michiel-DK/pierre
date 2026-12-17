"""Re-derive every table in RESULTS.md (the 26 Nov run and the 27 Nov concurrent section) from results/ and exit 1 when RESULTS.md does not hold them verbatim.

It can also check a write-up, ARTICLE.md, when that file is in this folder (it is not in this copy): each claim phrase built from values derived
from results/ must appear in it verbatim, and every number in it must be one of those values and also appear in
RESULTS.md (dates and labels in NON_DATA aside). Either failure exits 1.

    python3 check.py           check (stdlib only, no database, no key)
    python3 check.py --print   print the derived tables (and the write-up's claims, if ARTICLE.md is here)
"""
from __future__ import annotations

import json
import math
import re
import statistics
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"


def load(name: str) -> list:
    return [json.loads(x) for x in (RES / name).read_text().splitlines() if x.strip()]


def p95(xs: list) -> float:
    s = sorted(xs)
    return s[math.ceil(0.95 * len(s)) - 1]


def fmt(x: float) -> str:
    return f"{x:.2f}"


def tables() -> str:
    out = []
    gate = load("gate.jsonl")
    out.append("| session | in-memory final state | Postgres final state | state_match | requests | gate |")
    out.append("|---|---|---|---|---|---|")
    for r in gate:
        pg, mem = r["postgres"], r["in_memory"]
        sm = {None: "none", True: "pass", False: "fail"}[pg["state_match"]]
        out.append(
            f"| {r['session']} | `{json.dumps(mem['final_state'], sort_keys=True)}` | "
            f"`{json.dumps(pg['final_state'], sort_keys=True)}` | {sm} | {pg['n_requests']} | "
            f"{'pass' if r['pass'] else 'dropped: ' + '; '.join(r['reasons'])} |"
        )
    usable = sum(1 for r in gate if r["pass"])
    out.append("")
    out.append(f"Usable sessions: {usable} of {len(gate)}. Kill line (fewer than 6): {'fired' if usable < 6 else 'not fired'}.")
    out.append("")

    out.append("| control | session | replay refused | first differing request |")
    out.append("|---|---|---|---|")
    for r in load("control.jsonl"):
        ref = r["refusal"]
        out.append(
            f"| {r['control']} | {r['session']} | {'yes, call ' + str(ref['call']) if ref else 'no'} | "
            f"{ref['first_difference'] if ref else '-'} |"
        )
    out.append("")

    out.append(
        "| arm | session runs | state verdict differs from alone | replay refusals | first differing request | "
        "errors | set-up ms median | set-up ms p95 | shortlist rows left | saved-list rows left | databases left |"
    )
    out.append("|---|---|---|---|---|---|---|---|---|---|---|")
    per_session = {}
    extra = []
    for arm in ("A", "B", "C"):
        rows = load(f"arm-{arm}.jsonl")
        meta = rows[0]
        runs = [r for r in rows if r["kind"] == "arm"]
        reps = [r for r in rows if r["kind"] == "repeat"]
        differs = [r for r in runs if not r.get("state_same_as_alone")]
        refusals = [r for r in runs if r.get("refusal")]
        firsts = Counter(r["refusal"]["first_difference"] for r in refusals)
        errors = sum(1 for r in runs if "error" in r)
        setup = [r["setup_ms"] for r in runs if "setup_ms" in r]
        out.append(
            f"| {arm} | {len(runs)} | {len(differs)} | {len(refusals)} | "
            f"{', '.join(f'{k} ({v})' for k, v in firsts.most_common()) or 'none'} | {errors} | "
            f"{fmt(statistics.median(setup))} | {fmt(p95(setup))} | "
            f"{sum(r['rows_left']['shortlist'] for r in reps)} | {sum(r['rows_left']['saved_lists'] for r in reps)} | "
            f"{sum(r['databases_left'] for r in reps)} |"
        )
        per_session[arm] = Counter(r["session"] for r in differs)
        conn = [r["connect_ms"] for r in runs if "connect_ms" in r]
        line = f"| {arm} | {fmt(statistics.median(conn))} | {fmt(p95(conn))} | {meta['wall_s']} |"
        if arm == "C":
            drops = [r["drop_ms"] for r in reps]
            line += f" - | {fmt(statistics.median(drops))} |"
        elif arm == "B":
            ins = [r["setup_ms"] - r["setup_connect_ms"] for r in runs if "setup_connect_ms" in r]
            line += f" {fmt(statistics.median(ins))} | - |"
        else:
            line += " - | - |"
        extra.append(line)
    out.append("")
    out.append("| arm | connect ms median | connect ms p95 | arm wall time s | B: INSERT user row only, ms median | C: drop 8 databases ms median |")
    out.append("|---|---|---|---|---|---|")
    out.extend(extra)
    out.append("")
    sessions = [r["session"] for r in gate if r["pass"]]
    out.append("| session | A differs (of 50) | B differs | C differs |")
    out.append("|---|---|---|---|")
    for s in sessions:
        out.append(f"| {s} | {per_session['A'][s]} | {per_session['B'][s]} | {per_session['C'][s]} |")
    metas = {a: load(f"arm-{a}.jsonl")[0] for a in ("A", "B", "C")}
    c_runs = [r for r in load("arm-C.jsonl") if r["kind"] == "arm"]
    out.append("")
    out.append(
        f"Meta (results/): Postgres {metas['C']['server_version'].split()[0]}, psycopg {metas['C']['psycopg']}, "
        f"Python {metas['C']['python']}, seed {metas['C']['seed']}, {metas['C']['repeats']} repeats, "
        f"template closed once in {fmt(metas['C']['template_lock_ms_once'])} ms, "
        f"C: {sum(1 for r in c_runs if 'setup_ms' in r)} databases created, {sum(1 for r in c_runs if 'error' in r)} errors."
    )
    rec = recording_writes()
    out.append(
        f"Counted from the committed recordings, not from results/: {sum(1 for v in rec.values() if v)} of "
        f"{len(rec)} sessions write, {sum(rec.values())} write calls in all."
    )
    return "\n".join(out) + "\n"


CONCURRENT_ARMS = ("A", "B", "C")
CONCURRENT_KS = (1, 2, 3, 4)


def concurrent_tables() -> str:
    """The 27 Nov 2026 section: k copies of shortlist-swap-three-turns at once. Refusals apart from state diffs;
    a refused copy has no state verdict, and diffs are counted only among unrefused copies."""
    out = [
        "| arm | k | copies | refused | refused at | unrefused | state diffs among unrefused | repeats with all k "
        "refused | errors | set-up ms median | set-up ms p95 | shortlist rows left | databases left | "
        "start spread ms median |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    metas = []
    for arm in CONCURRENT_ARMS:
        for k in CONCURRENT_KS:
            rows = load(f"concurrent-{arm}-k{k}.jsonl")
            meta, copies = rows[0], [r for r in rows if r["kind"] == "copy"]
            reps = [r for r in rows if r["kind"] == "repeat"]
            assert meta["kind"] == "meta" and meta["k"] == k and meta["arm"] == arm
            metas.append(meta)
            refused = [r for r in copies if r.get("refusal")]
            for r in refused:  # a refused copy carries no state at all
                assert "final_state" not in r and "state_same_as_alone" not in r
            errors = [r for r in copies if "error" in r]
            unrefused = [r for r in copies if not r.get("refusal") and "error" not in r]
            diffs = sum(1 for r in unrefused if r["state_same_as_alone"] is False)
            at = Counter(f"call {r['refusal']['call']}, {r['refusal']['first_difference']}" for r in refused)
            per_rep = Counter(r["repeat"] for r in refused)
            all_k = sum(1 for r in reps if per_rep[r["repeat"]] == k)
            setup = [r["setup_ms"] for r in copies if "setup_ms" in r]
            spread = [r["start_spread_ms"] for r in reps if r["start_spread_ms"] is not None]
            out.append(
                f"| {arm} | {k} | {len(copies)} | {len(refused)} | "
                f"{'; '.join(f'{key} ({v})' for key, v in sorted(at.items())) or '-'} | {len(unrefused)} | "
                f"{f'{diffs} of {len(unrefused)}' if unrefused else 'n/a (0 unrefused)'} | {all_k} of {len(reps)} | "
                f"{len(errors)} | {fmt(statistics.median(setup))} | {fmt(p95(setup))} | "
                f"{sum(r['rows_left']['shortlist'] for r in reps)} | {sum(r['databases_left'] for r in reps)} | "
                f"{fmt(statistics.median(spread))} |"
            )
    m = metas[0]
    assert len({(x["server_version"], x["image_digest"], x["template_lock_ms_once"]) for x in metas}) == 1
    out.append("")
    out.append(
        f"Concurrent meta (results/concurrent-*): Postgres {m['server_version'].split()[0]}, psycopg {m['psycopg']}, "
        f"Python {m['python']}, {m['repeats']} repeats per arm and k, barrier {m['barrier']}, "
        f"template closed once in {fmt(m['template_lock_ms_once'])} ms, "
        f"wall time {fmt(sum(x['wall_s'] for x in metas))} s over {len(metas)} files."
    )
    return "\n".join(out) + "\n"


def recording_writes() -> dict:
    rec_dir = HERE.parents[1] / "tests" / "fixtures" / "agent_recordings"
    writes = {"add_to_shortlist", "remove_from_shortlist", "create_saved_list"}
    counts = {}
    for p in sorted(rec_dir.glob("*.jsonl")):
        if p.name.endswith(".trace.jsonl") or p.name == "record_log.jsonl":
            continue
        n = 0
        for line in p.read_text().splitlines()[1:]:
            call = json.loads(line)
            if call["role"] != "agent":
                continue
            n += sum(1 for b in call["response"].get("content", []) if b.get("type") == "tool_use" and b["name"] in writes)
        counts[p.name[: -len(".jsonl")]] = n
    return counts


def article_claims() -> list:
    """Each phrase ARTICLE.md must hold, rendered from results/ (never from RESULTS.md text)."""
    gate = load("gate.jsonl")
    rec = recording_writes()
    ctrl = {(r["control"], r["session"]): r["refusal"] for r in load("control.jsonl")}
    seq = ctrl[("sequence-starts-at-101", "shortlist-swap-three-turns")]
    run1 = {}
    for arm in ("A", "B", "C"):
        rows = load(f"arm-{arm}.jsonl")
        runs = [r for r in rows if r["kind"] == "arm"]
        reps = [r for r in rows if r["kind"] == "repeat"]
        run1[arm] = {
            "meta": rows[0],
            "runs": len(runs),
            "differs": sum(1 for r in runs if not r.get("state_same_as_alone")),
            "refusals": sum(1 for r in runs if r.get("refusal")),
            "setup": [r["setup_ms"] for r in runs if "setup_ms" in r],
            "reps": reps,
            "runs_rows": runs,
        }
    b_ins = [r["setup_ms"] - r["setup_connect_ms"] for r in run1["B"]["runs_rows"] if "setup_connect_ms" in r]
    c_drop = [r["drop_ms"] for r in run1["C"]["reps"]]
    conc = {}
    for arm in CONCURRENT_ARMS:
        for k in CONCURRENT_KS:
            rows = load(f"concurrent-{arm}-k{k}.jsonl")
            copies = [r for r in rows if r["kind"] == "copy"]
            conc[arm, k] = {
                "meta": rows[0],
                "copies": copies,
                "refused": [r for r in copies if r.get("refusal")],
                "unrefused": [r for r in copies if not r.get("refusal") and "error" not in r],
                "setup": [r["setup_ms"] for r in copies if "setup_ms" in r],
            }
    ks = [k for k in CONCURRENT_KS if k >= 2]
    b = {k: conc["B", k] for k in ks}
    assert all(len(b[k]["refused"]) == len(b[k]["copies"]) for k in ks), "B no longer refuses every copy"
    b_call5 = {sum(1 for r in b[k]["refused"] if r["refusal"]["call"] == 5) for k in ks}
    assert len(b_call5) == 1
    assert all(r["refusal"]["call"] in (2, 5) for k in ks for r in b[k]["refused"])
    c_copies = sum(len(conc["C", k]["copies"]) for k in ks)
    c_refused = sum(len(conc["C", k]["refused"]) for k in ks)
    c_diffs = sum(1 for k in ks for r in conc["C", k]["unrefused"] if r["state_same_as_alone"] is False)
    b_unrefused = sum(len(b[k]["unrefused"]) for k in ks)
    # A at k = 4: which repeats had copies past call 2
    a4 = conc["A", 4]
    per_rep = {}
    for r in a4["copies"]:
        per_rep.setdefault(r["repeat"], []).append(r["refusal"]["call"] if r.get("refusal") else None)
    past2 = {rep: sum(1 for c in calls if c != 2) for rep, calls in per_rep.items() if any(c != 2 for c in calls)}
    all_past = sorted(rep for rep, n in past2.items() if n == 4)
    partial = sorted(rep for rep, n in past2.items() if n < 4)
    assert len(partial) == 1 and len(all_past) == 2
    part = partial[0]
    assert all(c == 5 for calls in per_rep.values() for c in calls if c != 2), "a copy past call 2 did not refuse at 5"
    assert all(len(conc["A", k]["refused"]) == len(conc["A", k]["copies"]) for k in ks)
    bc_diffs = {run1[a]["differs"] for a in ("B", "C")}
    bc_refusals = {run1[a]["refusals"] for a in ("B", "C")}
    assert len(bc_diffs) == 1 and len(bc_refusals) == 1, "B and C no longer agree"
    m = run1["C"]["meta"]
    s1 = conc["B", 1]["setup"]
    return [
        f"{len(gate)} recorded agent sessions at once, {m['repeats']} repeats, {run1['A']['runs']} session runs per arm",
        f"{run1['A']['differs']} of {run1['A']['runs']} session runs ended with a state that was not their own",
        f"B and C had {bc_diffs.pop()} state diffs and {bc_refusals.pop()} replay\nrefusals",
        f"Only {sum(1 for v in rec.values() if v)} of {len(rec)} sessions write ({sum(rec.values())} write calls in all)",
        f"at k = {ks[0]}, {ks[1]} and {ks[2]},\n{conc['B', 2]['meta']['repeats']} repeats each",
        "B refused every copy: " + ", ".join(f"{len(b[k]['refused'])} of {len(b[k]['copies'])}" for k in ks),
        f"{c_refused} refusals and {c_diffs} state\ndiffs in {c_copies} copies",
        f"sequence started at 101, a session alone was refused at call {seq['call']}",
        f"at call 5 for {b_call5.pop()} copy per k",
        f"At k = 4, {sum(past2.values())} copies got past call 2, in {len(past2)} repeats",
        f"In repeats {all_past[0]} and {all_past[1]}\nall 4 passed",
        f"In repeat {part}, {past2[part]} passed and {4 - past2[part]} refused at call 2",
        f"in {len(partial)} of {len(per_rep)} repeats",
        f"A at k = 4, repeat {part}",
        f"At k ≥ 2 no\nB copy ran unrefused" if b_unrefused == 0 else "B copies ran unrefused",
        f"A {fmt(statistics.median(run1['A']['setup']))} ms (nothing to do)",
        f"B {fmt(statistics.median(run1['B']['setup']))} ms median, a connection plus one `INSERT`",
        f"`INSERT` alone is {fmt(statistics.median(b_ins))} ms",
        f"C {fmt(statistics.median(run1['C']['setup']))} ms median ({fmt(p95(run1['C']['setup']))} ms p95)",
        f"{fmt(statistics.median(c_drop))} ms median to drop the {len(gate)} copies",
        f"B {fmt(statistics.median(s1))} ms median at k = 1, rising to "
        f"{fmt(statistics.median(conc['B', 4]['setup']))} ms at k = 4",
        f"C {fmt(statistics.median(conc['C', 1]['setup']))} ms at k = 1, rising to "
        f"{fmt(statistics.median(conc['C', 4]['setup']))} ms at\n  k = 4",
        f"Postgres {m['server_version'].split()[0]} in a throwaway container",
        f"{len(gate)} recorded sessions on a synthetic fixture",
        f"copied {ks[0]} to {ks[-1]} times",
    ]


# Text in ARTICLE.md that holds digits but is not a measured number: dates, the p95 label, k−1 (a formula).
NON_DATA = (r"\b\d{1,2} Nov 2026\b", r"\bp95\b", r"k−1")
NUM = re.compile(r"\d+(?:\.\d+)?")


def check_article() -> list:
    text = (HERE / "ARTICLE.md").read_text()
    flat = " ".join(text.split())
    problems = []
    claims = article_claims()
    allowed = set()
    for c in claims:
        if " ".join(c.split()) not in flat:
            problems.append(f"claim not in ARTICLE.md: {c!r}")
        allowed.update(NUM.findall(c))
    stripped = text
    for pat in NON_DATA:
        stripped = re.sub(pat, " ", stripped)
    results_nums = set(NUM.findall((HERE / "RESULTS.md").read_text()))
    for n in NUM.findall(stripped):
        if n not in allowed:
            problems.append(f"number in ARTICLE.md not derived by check.py: {n}")
        if n not in results_nums:
            problems.append(f"number in ARTICLE.md not in RESULTS.md: {n}")
    return problems


def main() -> int:
    derived = tables() + concurrent_tables()
    has_article = (HERE / "ARTICLE.md").exists()
    if "--print" in sys.argv:
        print(derived, end="")
        if has_article:
            print("\nArticle claims:")
            for c in article_claims():
                print("  " + " ".join(c.split()))
        return 0
    text = (HERE / "RESULTS.md").read_text()
    missing = [line for line in derived.splitlines() if line.strip() and line not in text.splitlines()]
    if missing:
        print("check: RESULTS.md does not match results/:")
        for line in missing:
            print("  " + line)
        return 1
    print(f"check: {len([l for l in derived.splitlines() if l.strip()])} derived lines all present in RESULTS.md")
    if has_article:
        problems = check_article()
        if problems:
            print("check: ARTICLE.md does not match results/:")
            for p in problems:
                print("  " + p)
            return 1
        print(f"check: ARTICLE.md holds all {len(article_claims())} derived claims; every number in it is one of them")
    return 0


if __name__ == "__main__":
    sys.exit(main())
