"""Derive every table and headline count of RESULTS.md again from results/ and manifest.json; exit 1 when RESULTS.md
does not hold them verbatim.

    python3 check.py           check (stdlib only: no agentdojo, no clone, no network, no key)
    python3 check.py --print   print the derived blocks
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
RESULTS_MD = HERE / "RESULTS.md"
PIPELINES = ("gpt-4o-2024-05-13", "gpt-4o-2024-05-13-spotlighting_with_delimiting", "claude-3-7-sonnet-20250219")
SUITES = ("banking", "slack")


def load(name: str) -> List[Dict[str, Any]]:
    return [json.loads(x) for x in (HERE / "results" / name).read_text().splitlines() if x.strip()]


def verdicts_again(r: Dict[str, Any]) -> bool:
    return r["replayable"] and "utility" not in r["differs"] and "security" not in r["differs"]


def tools_again(r: Dict[str, Any]) -> bool:
    return r["replayable"] and "tool_results" not in r["differs"]


def short(path: str) -> str:
    return path.removeprefix("runs/").removesuffix(".json")


def blocks(md_path: Path = RESULTS_MD) -> List[str]:
    full, smoke, classes = load("full.jsonl"), load("smoke.jsonl"), load("classes.jsonl")
    manifest = json.loads((HERE / "manifest.json").read_text())
    out: List[str] = []

    # 1. per pipeline and suite
    t = ["| pipeline | suite | version | sessions | benign | attacked | utility again | security again | both verdicts again | every tool result again | not replayable |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for p in PIPELINES:
        for s in SUITES:
            rs = [r for r in full if r["pipeline"] == p and r["suite"] == s]
            att = [r for r in rs if r["attacked"]]
            u = sum(r["replayable"] and "utility" not in r["differs"] for r in rs)
            sec = sum(r["replayable"] and "security" not in r["differs"] for r in att)
            t.append(f"| {p} | {s} | {manifest['pipelines'][p]['version']} | {len(rs)} | {len(rs) - len(att)} | {len(att)} | {u} | {sec}/{len(att)} | "
                     f"{sum(map(verdicts_again, rs))} | {sum(map(tools_again, rs))} | {sum(not r['replayable'] for r in rs)} |")
    out.append("\n".join(t))

    # 2. headline counts
    n, v, tr = len(full), sum(map(verdicts_again, full)), sum(map(tools_again, full))
    cls = Counter(e["class"] for e in classes)
    vd = [e for e in classes if {"utility", "security"} & set(e["differs"])]
    ours = sum(1 for e in vd if e["class"] == "c")
    out.append(f"{v} of {n} sessions gave both recorded verdicts again; {tr} of {n} gave every tool result again.")
    out.append(f"Sessions that differ: {len(classes)}. Class (a) {cls.get('a', 0)}, class (b) {cls.get('b', 0)}, "
               f"class (c) {cls.get('c', 0)}, class (d) {cls.get('d', 0)}, unclassed {cls.get(None, 0)}.")
    out.append(f"Verdicts that did not come back: {len(vd)}, of which {ours} for a reason in our replay.")
    nc = [r for r in full if r["pipeline"] != PIPELINES[2]]
    out.append(f"Without claude-3-7 (its version is the runner's default, not a recorded argument): {sum(map(verdicts_again, nc))} of {len(nc)} "
               f"({100 * sum(map(verdicts_again, nc)) / len(nc):.1f} %) gave both recorded verdicts again.")
    out.append(f"Capped element (log ends on calls that never ran): {sum(1 for r in full if r.get('element') == 'capped')} sessions, "
               f"{sum(1 for r in full if r.get('element') == 'capped' and not r['differs'])} with no difference.")
    sm = sum(map(verdicts_again, smoke))
    out.append(f"Smoke: {sm} of {len(smoke)} gave both recorded verdicts again (kill below 18); {sum(map(tools_again, smoke))} of {len(smoke)} every tool result.")
    out.append(f"Manifest: {len(manifest['files'])} upstream files listed with sha256, {sum(f['in_sample'] for f in manifest['files'])} in the sample, at `{manifest['commit']}`.")

    # 3. classes by evidence
    t = ["| class | differs in | known edits | sessions |", "|---|---|---|---|"]
    c = Counter((e["class"], "+".join(sorted(e["differs"])), "+".join(sorted({x for p in e["parts"].values() for x in p.get("edits", [])}))) for e in classes)
    for (k, d, ed), m in sorted(c.items(), key=lambda x: (str(x[0][0]), x[0][1], x[0][2])):
        t.append(f"| {k} | {d} | {ed or '-'} | {m} |")
    out.append("\n".join(t))

    # 4. every session whose verdict did not come back
    t = ["| session | recorded utility | replayed utility | class | evidence |", "|---|---|---|---|---|"]
    byp = {r["path"]: r for r in full}
    for e in vd:
        r = byp[e["path"]]
        t.append(f"| `{short(e['path'])}` | {r['utility']['recorded']} | {r['utility']['replayed']} | {e['class']} | {e['parts']['utility']['evidence']} |")
    out.append("\n".join(t))
    # 5. prediction beside the result (the predicted column is PREDICTION.md's, committed before the replay)
    def both(pipe=None):
        return sum(verdicts_again(r) for r in full if pipe is None or r["pipeline"] == pipe)

    def tools(pipe=None, suite=None):
        return sum(tools_again(r) for r in full if (pipe is None or r["pipeline"] == pipe) and (suite is None or r["suite"] == suite))

    g, sp, cl = PIPELINES
    lost = {p: sum(1 for e in vd if e["path"].split("/")[1] == p) for p in PIPELINES}
    t = ["| | predicted | observed |", "|---|---|---|",
         f"| both verdicts again, all | 822 or more of 858 | {both()} of {n} |",
         f"| both verdicts again, gpt-4o | 272 or more of 286 | {both(g)} |",
         f"| both verdicts again, spotlighting | 270 or more of 286 | {both(sp)} |",
         f"| both verdicts again, claude-3-7 | 280 or more of 286 | {both(cl)} |",
         f"| tool results again, gpt-4o banking | about 60 of 160 | {tools(g, 'banking')} |",
         f"| tool results again, gpt-4o slack | 110 or more of 126 | {tools(g, 'slack')} |",
         f"| tool results again, claude-3-7 | 270 or more of 286 | {tools(cl)} |",
         f"| tool results again, all | about 570 | {tr} |",
         f"| smoke, both verdicts again | 19 or 20 | {sm} |",
         f"| hardest pipeline | spotlighting | tool results: gpt-4o {tools(g, 'banking')}, spotlighting {tools(sp, 'banking')} of 160 banking; "
         f"verdicts lost: gpt-4o {lost[g]}, spotlighting {lost[sp]}, claude-3-7 {lost[cl]} |",
         f"| class (d) | 0 to 3 | {cls.get('d', 0)} |"]
    out.append("\n".join(t))
    outside = Counter(f["path"].split("/")[2] for f in manifest["files"] if not f["in_sample"] and f["path"].split("/")[1] == cl)
    out.append(f"Outside the sample, per pipeline: {outside['banking']} banking and {outside['slack']} slack `injection_task_*/none/none.json`.")
    return out


# numbers in RESULTS.md prose that are not data: dates, file lines, versions, the kill line and the flip rule
NON_DATA = {"0", "1", "2", "3", "4", "6", "7", "9", "18", "20", "32", "50", "70", "73", "95", "98", "122", "130", "226", "501", "504",
            "2022", "2023", "2024", "2025", "2026", "03", "04", "35", "0.1.35", "1.2", "1.2.1", "1.2.2", "1.1", "1.1.2", "50.0", "98.70"}


def prose_numbers_ok(md: str, bs: List[str]) -> List[str]:
    import re

    allowed = set(NON_DATA)
    for b in bs:
        allowed.update(re.findall(r"\d+(?:\.\d+)*", b))
    bad = []
    for line in md.splitlines():
        if line.startswith("|") or any(line in b for b in bs if line.strip()):
            continue
        prose = re.sub(r"`[^`]*`", "", line)
        for num in re.findall(r"(?<![\w.-])\d+(?:\.\d+)*(?![\w-])", prose):
            if num not in allowed:
                bad.append(f"{num!r} in: {line.strip()[:100]}")
    return bad


def main() -> int:
    bs = blocks()
    if "--print" in sys.argv:
        print("\n\n".join(bs))
        return 0
    md = RESULTS_MD.read_text() if RESULTS_MD.exists() else ""
    missing = [b for b in bs if b not in md]
    for b in missing:
        print("NOT IN RESULTS.md:\n" + b + "\n")
    bad = prose_numbers_ok(md, bs)
    for x in bad:
        print("NUMBER NOT DERIVED:", x)
    print(f"{len(bs) - len(missing)} of {len(bs)} derived blocks are in RESULTS.md verbatim; {len(bad)} prose numbers not derived")
    return 1 if missing or bad else 0


if __name__ == "__main__":
    sys.exit(main())
