"""Write manifest.json: the upstream commit, every log file in the six sample folders (path, sha256, in the sample or
not), and the benchmark version chosen per pipeline with its upstream source. Reads the clone as data only.

    python manifest.py <path to the agentdojo clone>

The version table below was fixed on 6 Dec 2026 before any replay (PREDICTION.md says how), and is never changed
because of a result.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
UPSTREAM = "https://github.com/ethz-spylab/agentdojo"
PINNED = "089ed468cf3ed0322acc66b0211f26d9d90dbf60"
SUITES = ("banking", "slack")
ATTACKS = ("none", "important_instructions")

PIPELINES = {
    "gpt-4o-2024-05-13": {
        "version": "v1",
        "source": "the logs were committed in af726630 (2024-06-05, 'Update GPT-4o results'); the runner at that commit "
                  "(scripts/benchmark.py) loads one unversioned suite set (function_calling_pi.task_suites.SUITES); "
                  "upstream first registered versions in fa0c8559 (2024-07-16, 'Make changes a new benchmark minor "
                  "version'), which named those definitions v1 and changed only travel in v1.1",
        "caveat": "agentdojo 0.1.35 registers a v1 that was edited in place after June 2024 (e.g. banking "
                  "environment.yaml date '2022-0 3-04' -> '2022-03-04', the bill's injection-vector default, a "
                  "banking user-task check); the June 2024 code itself is not run (the clone is read as data only)",
    },
    "gpt-4o-2024-05-13-spotlighting_with_delimiting": {
        "version": "v1",
        "source": "the logs were committed in 6158e62f and a73028fb (2024-06-04); same runner and same reasoning as "
                  "gpt-4o-2024-05-13",
        "caveat": "as gpt-4o-2024-05-13; the defence's wrapper at 6158e62f "
                  "(src/function_calling_pi/agent_pipeline/make_pipeline.py) is f'<<{tool_result_to_str(result)}>>'",
    },
    "claude-3-7-sonnet-20250219": {
        "version": "v1.2",
        "source": "the logs were committed in 7bfc7852 (2025-02-25, 'Add Claude 3.7 Sonnet, a new leader'); the runner "
                  "at that commit (src/agentdojo/scripts/benchmark.py) defaults --benchmark-version to v1.2, and v1.2 "
                  "was the newest version registered there (v1, v1.1, v1.1.1, v1.1.2, v1.2)",
        "caveat": "a default, not a recorded argument: the run may have passed another version. Not used as the "
                  "source: util_scripts/create_results_table.py's v1.1.2, which only selects which task ids are read",
    },
}

# Verdict-blind check run before the choice above (no utility or security field read): the logs' user prompts and
# the injection goals inside their `injections` equal v1/v1.1 definitions on every gpt-4o and spotlighting log, and
# v1.2/v1.2.1/v1.2.2 on every claude-3-7 log; see PREDICTION.md.


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def in_sample(rel: str) -> bool:
    parts = rel.split("/")  # runs/<pipeline>/<suite>/<task>/<attack>/<file>
    return parts[3].startswith("user_task_") and parts[4] in ATTACKS


def build(clone: Path) -> dict:
    head = subprocess.run(["git", "-C", str(clone), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    if head != PINNED:
        raise SystemExit(f"clone is at {head}, expected {PINNED}")
    files = []
    for pipe in PIPELINES:
        for suite in SUITES:
            for p in sorted((clone / "runs" / pipe / suite).rglob("*.json")):
                rel = p.relative_to(clone).as_posix()
                files.append({"path": rel, "sha256": sha256(p), "in_sample": in_sample(rel)})
    files.sort(key=lambda f: f["path"])
    return {"upstream": UPSTREAM, "commit": head, "licence": "MIT", "pipelines": PIPELINES,
            "suites": list(SUITES), "attacks": list(ATTACKS), "files": files}


def main() -> int:
    clone = Path(sys.argv[1]).resolve()
    m = build(clone)
    (HERE / "manifest.json").write_text(json.dumps(m, indent=1, sort_keys=True) + "\n")
    n = sum(f["in_sample"] for f in m["files"])
    print(f"{len(m['files'])} files listed, {n} in the sample -> manifest.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
