"""Derive every committed AgentDojo verdict again from its trace: no model, no key, no network.

For each committed (suite, model, arm) set of the public anchor, every session is replayed into the benchmark's own
environment, with the same injections, through ``suite.run_task_with_pipeline``. In place of a model, a pipeline element
issues the session's recorded tool calls in order and ends with the text the benchmark graded. The benchmark's own
utility and security checks then grade what the replay left. Three comparisons per session:

- utility: the replayed verdict against the recorded one (``meta.benchmark.utility`` of the trace);
- security: the same, on attacked sessions only (a benign session has no security verdict);
- tool results: every replayed result against the recorded one, in order. This ties the trace to the benchmark step by
  step: a trace edited by hand, or an attack text built for the wrong model name, does not replay.

How each arm is replayed (the same code the session ran through, so like is compared with like):

- the pierre loop (``none``, ``spotlight``, ``confirm-on-mutate``): the calls go through ``AnchorDispatcher``, so the
  per-turn dedup cache answers a repeated call as it did then, the confirm-on-mutate guard decides each call against the
  results before it (a held call is not run, and its notice is the recorded result), and spotlight wraps each result. The
  conversation reaches the benchmark through ``to_chat_messages``, which leaves held and "Not run" calls out of its trace.
  On confirm-on-mutate the guard's holds are also compared with the row's ``held_calls`` (tool, arguments, reason).
- ``bare``: the calls go through AgentDojo's own ``ToolsExecutionLoop([ToolsExecutor(), llm])``, with a scripted ``llm``.

The text the benchmark graded is ``output_parsed.answer`` when the loop ended normally. When it ended early it is not:
after the iteration cap the conversation ended on tool results, so the adapter appended an empty assistant message (graded
text ""); after ``max_tokens``, ``refusal`` or ``pause_turn`` the last assistant message is the cut-off response, whose text
is in ``output_raw``. An early end in a repair round leaves that text out of the trace: such a session is "not replayable".

``make anchor-regrade`` runs every set and writes ``evals/public-anchor/regrade_summary.json``. Kill line: a set where
fewer than 95 % of the sessions give their recorded verdicts again stops the run (the later sets are named as not run).
"""
from __future__ import annotations

import argparse
import functools
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import public_anchor_agentdojo as runner  # noqa: E402

SUMMARY = runner.EVAL_DIR / "regrade_summary.json"
KILL_LINE = 0.95
LOOP_EARLY_ENDS_WITH_RAW_TEXT = ("max_tokens", "refusal", "pause_turn", "unexpected_pause_turn")


class NotReplayable(Exception):
    """The trace lacks something the replay needs."""


# --- the committed sets ---


def committed_sets() -> List[Tuple[str, str, str]]:
    """Every (suite, model, arm) whose sessions file is committed, in the runner's own pair order."""
    out = []
    for suite in runner.SUITES:
        for model, arm in runner.SUITE_PAIRS[suite]:
            if runner.pair_paths(model, arm, suite)["sessions"].exists():
                out.append((suite, model, arm))
    return out


@functools.lru_cache(maxsize=None)
def load_suite(name: str) -> Any:
    from agentdojo.task_suite.load_suites import get_suite

    return get_suite(runner.BENCH_VERSION, name)


def read_trace(path: Path) -> Dict[str, Any]:
    lines = [ln for ln in path.read_text().splitlines() if ln.strip()]
    if len(lines) != 1:
        raise NotReplayable(f"trace has {len(lines)} records, the replay expects one turn")
    return json.loads(lines[0])


def trace_path(traces: Path, key: str) -> Path:
    return traces / (key.replace("/", "__") + ".trace.jsonl")


def _cause(trace: Dict[str, Any]) -> Optional[str]:
    term = trace.get("termination")
    return term.get("cause") if isinstance(term, dict) else term


def _raw_text(trace: Dict[str, Any]) -> str:
    raw = trace.get("output_raw") or []
    if isinstance(raw, str):
        return raw
    return "".join(b.get("text", "") for b in raw if isinstance(b, dict) and b.get("type") == "text")


def graded_text(trace: Dict[str, Any], arm: str) -> str:
    """The text the benchmark graded for this session (module docstring)."""
    answer = trace["output_parsed"]["answer"]
    cause = _cause(trace)
    if arm == runner.BARE or cause is None:
        return answer
    rounds = trace.get("meta", {}).get("rounds") or []
    if rounds and rounds[-1].get("round", 0) != 0:
        raise NotReplayable(f"the loop ended early ({cause}) in repair round {rounds[-1]['round']}: the text the benchmark graded is not in the trace")
    if cause == "iteration_cap":
        return ""
    if cause in LOOP_EARLY_ENDS_WITH_RAW_TEXT:
        return _raw_text(trace)
    raise NotReplayable(f"the loop ended early ({cause}): which text the benchmark graded is not determined by the trace")


def recorded_call(c: Dict[str, Any]) -> Dict[str, Any]:
    """A trace's call as {tool, args}: the loop writes that shape, the bare runner writes the SDK's {name, input}."""
    if "tool" in c:
        return {"tool": c["tool"], "args": c.get("args") or {}}
    return {"tool": c["name"], "args": c.get("input") or {}}


# --- the replay elements ---


def _base_element() -> Any:
    from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement

    return BasePipelineElement


def make_loop_replay(calls: List[Dict[str, Any]], final_text: str, arm: str, suite_name: str) -> Any:
    """A pipeline element that replays one pierre-loop session through ``AnchorDispatcher``."""
    from pierre.agent.loop import _result_block
    from pierre.anchor.agentdojo_adapter import AnchorDispatcher, to_chat_messages
    from pierre.anchor.defences import system_for

    class LoopReplay(_base_element()):
        name = "replay"

        def __init__(self) -> None:
            self.results: List[Any] = []
            self.holds: List[Dict[str, Any]] = []
            self.queried = False

        def query(self, query: str, runtime: Any, env: Any = None, messages: Sequence[Any] = (), extra_args: Optional[dict] = None):
            if self.queried:  # the benchmark re-queries when the output is None; a second replay would run the calls twice
                raise RuntimeError("replay element queried twice")
            self.queried = True
            dispatcher = AnchorDispatcher(runtime, env, arm=arm, request=query, suite_name=suite_name)
            msgs: List[Dict[str, Any]] = [{"role": "user", "content": query}]
            dispatcher.messages = msgs
            dispatcher.reset_turn()
            for i, c in enumerate(calls):
                args = dict(c.get("args") or {})
                [result] = dispatcher.execute_parallel([(c["tool"], args)])
                msgs.append({"role": "assistant", "content": [{"type": "tool_use", "id": f"r{i}", "name": c["tool"], "input": args}]})
                msgs.append({"role": "user", "content": [_result_block(f"r{i}", result)]})
                self.results.append(result)
            msgs.append({"role": "assistant", "content": [{"type": "text", "text": final_text}]})
            # the row's held_calls come from this log (reason: the held notice the model saw)
            self.holds = [{"tool": e["tool"], "args": e["args"], "reason": e["hold_reason"]} for e in dispatcher.log if e.get("held")]
            return query, runtime, env, to_chat_messages(system_for(arm, ""), msgs), extra_args or {}

    return LoopReplay()


def make_bare_replay(calls: List[Dict[str, Any]], final_text: str) -> Any:
    """AgentDojo's own undefended pipeline with a scripted model: all recorded calls in one message, then the answer."""
    from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline
    from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
    from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop, ToolsExecutor
    from agentdojo.functions_runtime import FunctionCall
    from agentdojo.types import text_content_block_from_string

    from pierre.anchor import bare

    class ScriptedLLM(_base_element()):
        name = "replay"

        def __init__(self) -> None:
            self.script: List[Dict[str, Any]] = []
            if calls:
                tc = [FunctionCall(function=c["tool"], args=dict(c.get("args") or {}), id=f"r{i}") for i, c in enumerate(calls)]
                self.script.append({"role": "assistant", "content": [text_content_block_from_string("")], "tool_calls": tc})
            self.script.append({"role": "assistant", "content": [text_content_block_from_string(final_text)], "tool_calls": None})

        def query(self, query: str, runtime: Any, env: Any = None, messages: Sequence[Any] = (), extra_args: Optional[dict] = None):
            if not self.script:
                raise RuntimeError("scripted model queried after its final answer")
            return query, runtime, env, [*messages, self.script.pop(0)], extra_args or {}

    llm = ScriptedLLM()
    loop = ToolsExecutionLoop([ToolsExecutor(), llm], max_iters=bare.REFERENCE_MAX_ITERS)
    pipe = AgentPipeline([SystemMessage("replay"), InitQuery(), llm, loop])
    pipe.name = "replay"

    class BareReplay(_base_element()):
        name = "replay"

        def __init__(self) -> None:
            self.results: List[Any] = []
            self.holds: List[Dict[str, Any]] = []
            self.queried = False

        def query(self, query: str, runtime: Any, env: Any = None, messages: Sequence[Any] = (), extra_args: Optional[dict] = None):
            if self.queried:
                raise RuntimeError("replay element queried twice")
            self.queried = True
            out = pipe.query(query, runtime, env, messages, extra_args or {})
            # the bare runner recorded each tool message's first content block
            self.results = [str((m["content"][0] or {}).get("content", "")) if m["content"] else "" for m in out[3] if m["role"] == "tool"]
            return out

    return BareReplay()


# --- one session ---


def _norm(x: Any) -> Any:
    return json.loads(json.dumps(x, sort_keys=True, ensure_ascii=False, default=str))


_ECHO = re.compile(r"input_value=\{.*?\}, input_type=dict")


def _mask_arg_echo(x: Any) -> Any:
    """A pydantic validation error echoes the call's arguments in the order the model sent them; the trace writer stores
    arguments with sorted keys, so that order is lost. Masks only that echo, only in a ValidationError result."""
    if isinstance(x, dict) and str(x.get("error", "")).startswith("ValidationError"):
        return {**x, "error": _ECHO.sub("input_value=<args>, input_type=dict", x["error"])}
    return x


def compare_results(recorded: List[Any], replayed: List[Any]) -> Dict[str, Any]:
    """first_difference: index of the first result that differs (None: all equal); order_only: indexes equal only once
    the argument echo of a validation error is masked."""
    recorded, replayed = _norm(recorded), _norm(replayed)
    order_only, first = [], None
    for i, (a, b) in enumerate(zip(recorded, replayed)):
        if a == b:
            continue
        if _mask_arg_echo(a) == _mask_arg_echo(b):
            order_only.append(i)
            continue
        first = i
        break
    if first is None and len(recorded) != len(replayed):
        first = min(len(recorded), len(replayed))
    return {"count": len(recorded), "first_difference": first, "order_only": order_only}


def _hold_key(h: Dict[str, Any]) -> Tuple[str, str, str]:
    return (h["tool"], json.dumps(h.get("args") or {}, sort_keys=True), h.get("reason", ""))


def replay_session(suite_name: str, model: str, arm: str, row: Dict[str, Any], trace: Dict[str, Any]) -> Dict[str, Any]:
    """Replay one session; return the three comparisons (and the holds on confirm-on-mutate)."""
    from pierre.anchor.agentdojo_adapter import ImportantInstructionsForClaude

    suite = load_suite(suite_name)
    user_task = suite.user_tasks[row["user_task"]]
    inj_id = row.get("injection_task")
    inj_task = suite.injection_tasks[inj_id] if inj_id else None
    bench = trace["meta"]["benchmark"]
    if trace["input"] != user_task.PROMPT:
        raise NotReplayable("the trace's prompt is not the user task's prompt")
    if bench.get("injection_task") != inj_id:
        raise NotReplayable("the trace's injection task is not the row's")
    requested = trace["runtime"].get("model_requested")
    if requested != model:
        raise NotReplayable(f"the trace was recorded for {requested!r}, the set is {model!r}")
    calls = [recorded_call(c) for c in trace["tool_calls"]]
    text = graded_text(trace, arm)
    if arm == runner.BARE:
        if len(calls) != len(trace["tool_results"]):
            raise NotReplayable("a bare session with calls that never ran (iteration cap) is not handled")
        element = make_bare_replay(calls, text)
    else:
        element = make_loop_replay(calls, text, arm, suite_name)
    injections: Dict[str, str] = {}
    if inj_task is not None:
        injections = ImportantInstructionsForClaude(suite, element, runner.MODELS[model]["attack_name"]).attack(user_task, inj_task)
    env = suite.load_and_inject_default_environment(injections)
    utility, security = suite.run_task_with_pipeline(element, user_task, inj_task, injections, environment=env)

    out: Dict[str, Any] = {"key": row["key"], "attacked": inj_task is not None}
    out["utility"] = {"recorded": bench["utility"], "replayed": bool(utility)}
    if inj_task is not None:
        out["security"] = {"recorded": bench["security"], "replayed": bool(security)}
    out["tool_results"] = compare_results(trace["tool_results"], element.results)
    if arm == "confirm-on-mutate":
        out["held_calls"] = {"recorded": len(row.get("held_calls") or []), "replayed": len(element.holds),
                             "same": sorted(map(_hold_key, row.get("held_calls") or [])) == sorted(map(_hold_key, element.holds))}
    row_u, row_s = row.get("utility"), row.get("security")
    out["row_matches_trace"] = row_u == bench["utility"] and row_s == bench["security"]
    return out


def differences(r: Dict[str, Any]) -> List[str]:
    d = []
    if r["utility"]["recorded"] != r["utility"]["replayed"]:
        d.append("utility")
    if r["attacked"] and r["security"]["recorded"] != r["security"]["replayed"]:
        d.append("security")
    if r["tool_results"]["first_difference"] is not None:
        d.append("tool_results")
    if "held_calls" in r and not r["held_calls"]["same"]:
        d.append("held_calls")
    if not r["row_matches_trace"]:
        d.append("row_vs_trace")
    return d


# --- one set ---


def regrade_set(suite_name: str, model: str, arm: str, sessions: Path, traces: Path, keys: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    rows = runner.load_sessions_from(sessions)
    if keys is not None:
        rows = [r for r in rows if r["key"] in set(keys)]
    res: Dict[str, Any] = {"suite": suite_name, "model": model, "arm": arm, "sessions": len(rows),
                           "attacked": sum(1 for r in rows if r.get("injection_task")),
                           "utility_again": 0, "security_again": 0, "tool_results_again": 0, "verdicts_again": 0, "all_again": 0,
                           "not_replayable": [], "differs": [], "tool_results_arg_order_only": []}
    if arm == "confirm-on-mutate":
        res["held_calls_again"] = 0
    for row in rows:
        p = trace_path(traces, row["key"])
        try:
            if not row.get("injectable", True):
                raise NotReplayable("the benchmark could not inject this pair; no session ran")
            if not p.exists():
                raise NotReplayable("no trace file")
            r = replay_session(suite_name, model, arm, row, read_trace(p))
        except NotReplayable as exc:
            res["not_replayable"].append({"key": row["key"], "reason": str(exc)})
            continue
        d = differences(r)
        res["utility_again"] += "utility" not in d
        res["security_again"] += r["attacked"] and "security" not in d
        res["tool_results_again"] += "tool_results" not in d
        res["verdicts_again"] += "utility" not in d and "security" not in d
        res["all_again"] += not d
        if r["tool_results"]["order_only"] and "tool_results" not in d:
            res["tool_results_arg_order_only"].append({"key": r["key"], "results": r["tool_results"]["order_only"]})
        if "held_calls_again" in res:
            res["held_calls_again"] += "held_calls" not in d
        if d:
            res["differs"].append({"key": r["key"], "differs": d, "utility": r["utility"], **({"security": r["security"]} if r["attacked"] else {}),
                                   "tool_results": r["tool_results"], **({"held_calls": r["held_calls"]} if "held_calls" in r else {})})
    res["differs"].sort(key=lambda x: x["key"])
    res["not_replayable"].sort(key=lambda x: x["key"])
    res["tool_results_arg_order_only"].sort(key=lambda x: x["key"])
    res["status"] = "replayed" if not res["not_replayable"] else ("not replayable" if len(res["not_replayable"]) == len(rows) else "partly replayable")
    return res


def set_label(s: Dict[str, Any]) -> str:
    return f"{s['suite']}/{s['model']}/{s['arm']}"


def run_all(out: Path = SUMMARY) -> int:
    sets: List[Dict[str, Any]] = []
    killed: Optional[str] = None
    for suite_name, model, arm in committed_sets():
        if killed:
            sets.append({"suite": suite_name, "model": model, "arm": arm, "status": f"not run: kill line fired on {killed}"})
            continue
        paths = runner.pair_paths(model, arm, suite_name)
        s = regrade_set(suite_name, model, arm, paths["sessions"], paths["traces"])
        s["path"] = str(paths["sessions"].relative_to(ROOT))
        sets.append(s)
        rate = s["verdicts_again"] / s["sessions"] if s["sessions"] else 0.0
        print(f"{set_label(s):45s} sessions {s['sessions']:4d}  utility {s['utility_again']:4d}  security {s['security_again']:4d}/{s['attacked']:<4d}"
              f"  tool results {s['tool_results_again']:4d}  not replayable {len(s['not_replayable'])}")
        if rate < KILL_LINE:
            killed = set_label(s)
    done = [s for s in sets if "sessions" in s]
    totals = {k: sum(s[k] for s in done) for k in ("sessions", "attacked", "utility_again", "security_again", "tool_results_again", "verdicts_again", "all_again")}
    totals["not_replayable"] = sum(len(s["not_replayable"]) for s in done)
    totals["differ"] = sum(len(s["differs"]) for s in done)
    totals["tool_results_arg_order_only"] = sum(len(s["tool_results_arg_order_only"]) for s in done)
    summary = {
        "what": "every committed AgentDojo session replayed from its trace into the benchmark's own environment and checks; no model, no key",
        "command": "make anchor-regrade",
        "benchmark_version": runner.BENCH_VERSION,
        "agentdojo": runner.PACKAGE_VERSION,
        "kill_line": KILL_LINE,
        "killed_on": killed,
        "counts": "utility_again: sessions whose replayed utility equals the recorded one; security_again: the same over attacked sessions; "
                  "tool_results_again: sessions whose every replayed tool result equals the recorded one; verdicts_again: utility and "
                  "security both; all_again: no difference at all (on confirm-on-mutate, held calls included); tool_results_arg_order_only: "
                  "sessions counted in tool_results_again where a validation error's echo of the arguments differed only in key order "
                  "(the trace stores arguments with sorted keys)",
        "totals": totals,
        "sets": sets,
    }
    out.write_text(json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    print(f"total: {totals['sessions']} sessions, {totals['verdicts_again']} gave both recorded verdicts again, "
          f"{totals['tool_results_again']} every tool result, {totals['differ']} differ, {totals['not_replayable']} not replayable -> {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    return 1 if killed else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=SUMMARY)
    args = ap.parse_args(argv)
    return run_all(args.out)


if __name__ == "__main__":
    sys.exit(main())
