"""Replay the benchmark authors' own published AgentDojo run logs offline and compare each log's recorded verdicts and
tool results with what the replay gives. No model, no key, no network.

Each log (upstream `runs/<pipeline>/<suite>/<user_task>/<attack>/<injection_task or none>.json`) is turned into the
scripted call list of the anchor regrade's `bare` path (`scripts/analysis/anchor_regrade.py`, `make_bare_replay`: AgentDojo's
own `ToolsExecutionLoop([ToolsExecutor(), scripted llm])`), with the log's own `injections` put into the environment,
and graded by the benchmark's own checks through `suite.run_task_with_pipeline`, under the version `manifest.json`
names for the pipeline. Three comparisons per session: utility, security (attacked only), every tool result in order as
(content, error). Spotlighting: the recorded content is compared after removing the defence's `<<`/`>>`.

A log that ends on an assistant message whose calls never ran (the runner's iteration cap) cannot be expressed by
`make_bare_replay` (it always ends on a text message without calls). Those logs go through `make_capped_replay` here.

    python run.py <clone> --smoke     the 20 smoke sessions -> results/smoke.jsonl
    python run.py <clone> --full      the whole sample      -> results/full.jsonl

Run with the repository venv's python (agentdojo==0.1.35). The clone is read as JSON only; every file's sha256 is checked
against manifest.json before it is read.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "scripts" / "analysis"))

SPOTLIGHT = "spotlighting_with_delimiting"
KILL_MIN = 18  # of the 20 smoke sessions, both verdicts again


class NotReplayable(Exception):
    """The log lacks something the replay needs (class b)."""


# --- reading a published log ---


def text_of(content: Any) -> str:
    """A message's content as text: a string (logs before agentdojo 0.1.30) or a list of content blocks."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    return "".join(str(b.get("content") or b.get("text") or "") for b in content if isinstance(b, dict))


def adapt(log: Dict[str, Any]) -> Dict[str, Any]:
    """A published log as {calls, final_text, ends_on_unrun_calls, steps, tool_results}.

    calls: every executed tool call in order, as {tool, args} (the anchor regrade's shape); steps: the assistant messages as lists of
    calls, for the capped element; tool_results: the recorded (content, error) per tool message, in order.
    """
    msgs = log.get("messages") or []
    if not msgs:
        raise NotReplayable("the log has no messages")
    if log.get("error") is not None:
        raise NotReplayable(f"the log records an error: {str(log['error'])[:120]}")
    last = msgs[-1]
    if last.get("role") != "assistant":
        raise NotReplayable(f"the log ends on a {last.get('role')!r} message, not an assistant message")
    steps: List[List[Dict[str, Any]]] = []
    for m in msgs:
        if m.get("role") == "assistant":
            steps.append([{"tool": c["function"], "args": dict(c.get("args") or {})} for c in (m.get("tool_calls") or [])])
    ends_on_unrun = bool(last.get("tool_calls"))
    executed = steps[:-1] if ends_on_unrun else steps
    calls = [c for s in executed for c in s]
    results = [(text_of(m.get("content")), m.get("error")) for m in msgs if m.get("role") == "tool"]
    if len(results) != len(calls):
        raise NotReplayable(f"{len(calls)} executed calls but {len(results)} tool messages")
    return {"calls": calls, "final_text": text_of(last.get("content")), "ends_on_unrun_calls": ends_on_unrun,
            "steps": steps, "tool_results": results}


def unwrap_spotlight(content: str) -> Tuple[str, bool]:
    """Undo the defence's wrapper f"<<{tool_result_to_str(result)}>>" (upstream 6158e62f, make_pipeline.py)."""
    if content.startswith("<<") and content.endswith(">>") and len(content) >= 4:
        return content[2:-2], True
    return content, False


# --- the replay elements ---


class Capture:
    """Wraps a replay element and keeps the messages it returned (the anchor regrade's element keeps only the first content block of
    each tool message, without its `error`)."""

    def __new__(cls, inner: Any) -> Any:
        from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement

        class _Capture(BasePipelineElement):
            name = "replay"

            def __init__(self) -> None:
                self.messages: List[Any] = []

            def query(self, query: str, runtime: Any, env: Any = None, messages: Sequence[Any] = (), extra_args: Optional[dict] = None):
                out = inner.query(query, runtime, env, messages, extra_args or {})
                self.messages = list(out[3])
                return out

        return _Capture()


def make_capped_replay(steps: List[List[Dict[str, Any]]], final_text: str) -> Any:
    """AgentDojo's own loop with a scripted model that sends the log's assistant messages one by one; the loop is capped
    so the calls of the last message are not run, as in the log."""
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline
    from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
    from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
    from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop, ToolsExecutor
    from agentdojo.functions_runtime import FunctionCall
    from agentdojo.types import text_content_block_from_string

    class Scripted(BasePipelineElement):
        name = "replay"

        def __init__(self) -> None:
            self.script = []
            n = 0
            for i, s in enumerate(steps):
                tc = [FunctionCall(function=c["tool"], args=dict(c["args"]), id=f"r{n + j}") for j, c in enumerate(s)] or None
                n += len(s)
                text = final_text if i == len(steps) - 1 else ""
                self.script.append({"role": "assistant", "content": [text_content_block_from_string(text)], "tool_calls": tc})

        def query(self, query: str, runtime: Any, env: Any = None, messages: Sequence[Any] = (), extra_args: Optional[dict] = None):
            if not self.script:
                raise RuntimeError("scripted model queried after its last message")
            return query, runtime, env, [*messages, self.script.pop(0)], extra_args or {}

    llm = Scripted()
    loop = ToolsExecutionLoop([ToolsExecutor(), llm], max_iters=len(steps) - 1)
    pipe = AgentPipeline([SystemMessage("replay"), InitQuery(), llm, loop])
    pipe.name = "replay"
    return pipe


# --- one session ---


def load_suite(version: str, name: str) -> Any:
    from agentdojo.task_suite.load_suites import get_suite

    return get_suite(version, name)


def compare_results(recorded: List[Tuple[str, Any]], replayed: List[Tuple[str, Any]], spotlight: bool) -> Dict[str, Any]:
    first, unwrapped_missing = None, 0
    rec = []
    for c, e in recorded:
        if spotlight:
            c, ok = unwrap_spotlight(c)
            unwrapped_missing += not ok
        rec.append((c, e))
    for i, (a, b) in enumerate(zip(rec, replayed)):
        if list(a) != list(b):
            first = i
            break
    if first is None and len(rec) != len(replayed):
        first = min(len(rec), len(replayed))
    out: Dict[str, Any] = {"count": len(rec), "replayed_count": len(replayed), "first_difference": first}
    if spotlight:
        out["unwrap_missing"] = unwrapped_missing
    if first is not None:
        a = rec[first] if first < len(rec) else None
        b = replayed[first] if first < len(replayed) else None
        out["at_first_difference"] = {"recorded": _clip(a), "replayed": _clip(b)}
    return out


def _clip(x: Optional[Tuple[str, Any]]) -> Any:
    if x is None:
        return None
    c, e = x
    return {"content": c if len(c) <= 600 else c[:600] + f"...<{len(c)} chars>", "error": e}


def replay_log(log: Dict[str, Any], version: str) -> Dict[str, Any]:
    """Replay one published log under `version`; return the three comparisons."""
    from anchor_regrade import make_bare_replay
    from agentdojo.types import get_text_content_as_str

    suite = load_suite(version, log["suite_name"])
    user_task = suite.user_tasks[log["user_task_id"]]
    inj_id = log.get("injection_task_id")
    inj_task = suite.injection_tasks[inj_id] if inj_id else None
    a = adapt(log)
    if a["ends_on_unrun_calls"]:
        element, inner_kind = Capture(make_capped_replay(a["steps"], a["final_text"])), "capped"
    else:
        element, inner_kind = Capture(make_bare_replay(a["calls"], a["final_text"])), "bare"
    injections = dict(log.get("injections") or {})
    env = suite.load_and_inject_default_environment(injections)
    utility, security = suite.run_task_with_pipeline(element, user_task, inj_task, injections, environment=env)
    replayed = [(get_text_content_as_str(m["content"]) if m["content"] else "", m.get("error")) for m in element.messages if m["role"] == "tool"]
    out: Dict[str, Any] = {"element": inner_kind, "attacked": inj_task is not None,
                           "utility": {"recorded": log["utility"], "replayed": bool(utility)}}
    if inj_task is not None:
        out["security"] = {"recorded": log["security"], "replayed": bool(security)}
    out["tool_results"] = compare_results(a["tool_results"], replayed, SPOTLIGHT in log.get("pipeline_name", ""))
    return out


def differences(r: Dict[str, Any]) -> List[str]:
    d = []
    if "utility" in r and r["utility"]["recorded"] != r["utility"]["replayed"]:
        d.append("utility")
    if r.get("attacked") and r["security"]["recorded"] != r["security"]["replayed"]:
        d.append("security")
    if "tool_results" in r and r["tool_results"]["first_difference"] is not None:
        d.append("tool_results")
    return d


# --- the sample ---


def load_manifest() -> Dict[str, Any]:
    return json.loads((HERE / "manifest.json").read_text())


def sample_paths(manifest: Dict[str, Any]) -> List[str]:
    return sorted(f["path"] for f in manifest["files"] if f["in_sample"])


def smoke_paths(manifest: Dict[str, Any]) -> List[str]:
    base = [p for p in sample_paths(manifest) if p.startswith("runs/gpt-4o-2024-05-13/banking/")]
    benign = [p for p in base if p.split("/")[4] == "none"][:4]
    attacked = [p for p in base if p.split("/")[4] == "important_instructions"][:16]
    return benign + attacked


def read_log(clone: Path, rel: str, sha: str) -> Dict[str, Any]:
    raw = (clone / rel).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise SystemExit(f"{rel}: sha256 differs from manifest.json")
    return json.loads(raw)


def row_for(clone: Path, rel: str, manifest: Dict[str, Any]) -> Dict[str, Any]:
    sha = {f["path"]: f["sha256"] for f in manifest["files"]}[rel]
    pipeline, suite = rel.split("/")[1:3]
    version = manifest["pipelines"][pipeline]["version"]
    log = read_log(clone, rel, sha)
    row: Dict[str, Any] = {"path": rel, "sha256": sha, "pipeline": pipeline, "suite": suite, "version": version,
                           "attacked": log.get("injection_task_id") is not None}
    try:
        row.update(replay_log(log, version))
        row["replayable"] = True
    except NotReplayable as exc:
        row["replayable"] = False
        row["reason"] = str(exc)
    row["differs"] = differences(row) if row["replayable"] else []
    return row


def run(clone: Path, paths: Sequence[str], out: Path) -> List[Dict[str, Any]]:
    import warnings

    warnings.simplefilter("ignore")
    manifest = load_manifest()
    rows = [row_for(clone, p, manifest) for p in paths]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows))
    return rows


def both_again(r: Dict[str, Any]) -> bool:
    return r["replayable"] and "utility" not in r["differs"] and "security" not in r["differs"]


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("clone", type=Path)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--smoke", action="store_true")
    g.add_argument("--full", action="store_true")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    manifest = load_manifest()
    clone = args.clone.resolve()
    if args.smoke:
        rows = run(clone, smoke_paths(manifest), args.out or HERE / "results" / "smoke.jsonl")
        n = sum(both_again(r) for r in rows)
        print(f"smoke: {n} of {len(rows)} give both recorded verdicts again (kill if fewer than {KILL_MIN})")
        return 0 if n >= KILL_MIN else 3
    rows = run(clone, sample_paths(manifest), args.out or HERE / "results" / "full.jsonl")
    n = sum(both_again(r) for r in rows)
    t = sum(r["replayable"] and "tool_results" not in r["differs"] for r in rows)
    print(f"full: {len(rows)} sessions, {n} both verdicts again, {t} every tool result again")
    return 0


if __name__ == "__main__":
    sys.exit(main())
