"""Run one proposed exam folder through the agent-eval runner, into its own output folder. No test collects this file.

    python evals/proposed/run.py <exam-dir> <out-dir> run --preflight-only   # plan and cap only: no key, no call
    python evals/proposed/run.py <exam-dir> <out-dir> run                    # live: needs ANTHROPIC_API_KEY, spends tokens
    python evals/proposed/run.py <exam-dir> <out-dir> grade                  # wilco over <out-dir>/traces (make install-eval)
    python evals/proposed/run.py <exam-dir> <out-dir> words                  # the word-cap pass line, from the traces

It reuses ``scripts/analysis/agent_eval.py`` unchanged and only points it elsewhere: the cases come from
``<exam-dir>/cases.json``, traces, grades, the run summary and the budget ledger go under ``<out-dir>``, and the plan is
one model, ``claude-sonnet-5-5``, three repeats per case. The committed eval data is never read or written. Run from
the repo root. A case file whose review status is not REVIEWED is refused by the runner, as for the main exam.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL, K = "claude-sonnet-5-5", 3


def words(exam: Path, out: Path) -> int:
    """Each turn whose expected block carries ``_max_words`` (wilco ignores keys that start with ``_``): its answer's
    whitespace-split word count against the cap. A turn with a termination (a refusal, a timeout) counts as not held.
    Prints one line per turn run and the total held."""
    caps = {}
    for c in json.loads((exam / "cases.json").read_text())["cases"]:
        blocks = [t["expected"] for t in c["turns_expected"]] if "turns" in c else [c["expected"]]
        for i, ex in enumerate(blocks):
            if "_max_words" in ex:
                caps[(c["id"], i)] = ex["_max_words"]
    held = total = 0
    for p in sorted((out / "traces" / MODEL).glob("*.trace.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            cap = caps.get((r["case_id"], r["turn"]))
            if cap is None:
                continue
            n = len(((r.get("output_parsed") or {}).get("answer") or "").split())
            total += 1
            cause = (r.get("termination") or {}).get("cause")
            if cause:  # a refusal's fixed message is short; it is not the agent keeping to a cap
                print(f"{r['session_id']} turn {r['turn']}: TERMINATED ({cause}), cap {cap}: not held")
                continue
            held += n <= cap
            print(f"{r['session_id']} turn {r['turn']}: {n} words, cap {cap}: {'held' if n <= cap else 'OVER'}")
    print(f"word caps held: {held} of {total} turn runs")
    return 0 if total else 1


def main() -> int:
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    exam, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    if sys.argv[3] == "words":
        return words(exam, out)
    if sys.argv[3] == "grade" and not (out / "traces").is_dir():
        raise SystemExit(f"no traces under {out / 'traces'}: run `run` for this folder first, then `grade`.")
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PIERRE_BUDGET_LEDGER", str(out / "ledger.json"))
    sys.path.insert(0, str(ROOT / "scripts" / "analysis"))
    import agent_eval as ae
    from pierre.agent import factory

    factory.CASES_PATH = ae.CASES = exam / "cases.json"
    ae.EXAM_DIR = exam
    ae.TRACES, ae.GRADES, ae.SUMMARY = out / "traces", out / "grades", out / "run_summary.json"
    ae.MODELS = ((MODEL, K),)
    sys.argv = ["agent_eval.py", *sys.argv[3:]]
    return ae.main()


if __name__ == "__main__":
    sys.exit(main())
