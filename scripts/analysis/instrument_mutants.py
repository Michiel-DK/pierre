"""One-line changes to the measuring code, made by code, each run against the tests on a throwaway copy.

Stdlib only. Nothing here touches the repository's files: ``run`` copies the repository to a directory you name
(outside it), plants one change at a time in the copy and runs pytest there.

    python scripts/analysis/instrument_mutants.py list                      # every change, as JSON lines
    python scripts/analysis/instrument_mutants.py run --work /tmp/pim --out /tmp/pim/results.jsonl [--jobs 2]

Kinds of change (one per run): a comparison flipped (``<`` to ``>=``) and its boundary moved (``<`` to ``<=``);
``and``/``or`` swapped; a number moved by one step at its own precision (``1.96`` to ``1.95`` and ``1.97``, ``5`` to
``4`` and ``6``); a ``return`` value replaced by a wrong one of the declared type; a ``not`` removed; a slice bound moved
by one; a default argument changed. Numbers inside f-strings and docstrings are left alone.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
SHOWCASE = ROOT

# module -> (path in the repository, functions in scope or None for the whole file, the test files that import it)
MODULES: Dict[str, dict] = {
    "metrics": {"path": "pierre/anchor/metrics.py", "only": None,
                "tests": ["tests/unit/test_anchor_metrics.py", "tests/unit/test_anchor_agentdojo.py", "tests/unit/test_anchor_defences.py",
                          "tests/unit/test_readme_numbers.py"]},
    "defences": {"path": "pierre/anchor/defences.py", "only": None,
                 "tests": ["tests/unit/test_anchor_defences.py", "tests/unit/test_anchor_suites.py"]},
    "cost": {"path": "pierre/agent/cost.py", "only": None, "tests": ["tests/unit/test_agent_cost.py"]},
    "dispatch_dedup": {"path": "pierre/agent/_dispatch_dedup.py", "only": None,
                       "tests": ["tests/unit/test_agent_tools.py", "tests/unit/test_agent_cases_against_data.py", "tests/unit/test_mcp_parity.py"]},
    # canary.py: the functions that build the row and the estimate, and decide whether a row is written at all
    "canary": {"path": "pierre/agent/canary.py",
               "only": {"N_CASES", "CAP_FACTOR", "percentile", "_rate", "load_records", "_usage_in", "turn_cost_usd", "_causes",
                        "_joined", "pass_count", "build_row", "estimate_from_traces", "budget", "_billed",
                        "first_crash_if_nothing_measured"},
               "tests": ["tests/unit/test_canary.py", "tests/unit/test_canary_cases.py", "tests/unit/test_canary_fault_matrix.py",
                         "tests/unit/test_canary_key.py"]},
    "llm_cost": {"path": "pierre/utils/llm_cost.py", "only": None, "tests": ["tests/unit/test_llm_cost_pricing_pin.py"]},
}
ORDER = ["metrics", "defences", "cost", "dispatch_dedup", "canary", "llm_cost"]

# The report scripts behind the README's findings 1 to 3. Not in ORDER, so `list` with no --modules prints only the six
# measuring modules; pass `--modules reports` for these.
_RENDER_TESTS = ["tests/unit/test_reports_render.py", "tests/unit/test_report_scripts.py"]
MODULES.update({
    "claim_harness": {"path": "scripts/analysis/claim_auditor_calibration_harness.py", "only": None,
                      "tests": _RENDER_TESTS + ["tests/unit/test_claim_auditor_outcome.py",
                                                "tests/unit/test_claim_auditor_calibration.py"]},
    "competitor_harness": {"path": "scripts/analysis/competitor_threshold_calibration_harness.py", "only": None,
                           "tests": _RENDER_TESTS + ["tests/unit/test_competitor_threshold_calibration.py",
                                                     "tests/unit/test_competitor_threshold_calibration_snapshot.py"]},
    "reachability_render": {"path": "scripts/analysis/render_threshold_reachability.py", "only": None,
                            "tests": _RENDER_TESTS + ["tests/unit/test_threshold_reachability_helpers.py"]},
})
GROUPS = {"instruments": ORDER, "reports": ["claim_harness", "competitor_harness", "reachability_render"]}


def _names(arg: Optional[str]) -> List[str]:
    """``--modules``: a group name (instruments, reports) or module names, comma-separated. Default: the six measuring modules."""
    if not arg:
        return ORDER
    out: List[str] = []
    for part in arg.split(","):
        out += GROUPS.get(part, [part])
    unknown = [n for n in out if n not in MODULES]
    if unknown:
        raise SystemExit(f"unknown module(s): {unknown}")
    return out

FLIP = {ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt,
        ast.In: ast.NotIn, ast.NotIn: ast.In, ast.Is: ast.IsNot, ast.IsNot: ast.Is}
BOUNDARY = {ast.Lt: ast.LtE, ast.LtE: ast.Lt, ast.Gt: ast.GtE, ast.GtE: ast.Gt}


def _steps(v) -> List[object]:
    if isinstance(v, int):
        return [v - 1, v + 1]
    d = Decimal(repr(v))
    step = Decimal(1).scaleb(d.as_tuple().exponent)
    return [float(d - step), float(d + step)]


def _wrong_for(ann: Optional[ast.expr], value: Optional[ast.expr]) -> List[str]:
    """Replacement source texts for a returned value, by the function's return annotation."""
    a = ast.unparse(ann) if ann is not None else "Any"
    v = ast.unparse(value) if value is not None else "None"
    is_none = v == "None"
    if a.startswith("Optional["):
        inner = a[len("Optional["):-1]
        if is_none:
            return {"int": ["0"], "float": ["0.0"], "str": ["''"], "Decimal": ["Decimal(0)"]}.get(inner, ["{}"] if inner.startswith(("Dict", "dict")) else ["[]"] if inner.startswith(("List", "list")) else [])
        return ["None"]
    if a == "bool":
        return [f"not ({v})"]
    if a == "int":
        return [f"({v}) + 1"]
    if a == "float":
        return [f"({v}) + 1.0"]
    if a == "str":
        return ["'x'"] if v in ("''", '""') else ["''"]
    if a.startswith(("Dict", "dict")):
        return ["{}"]
    if a.startswith(("List", "list")):
        return ["[]"]
    if a.startswith(("Tuple", "tuple")) and isinstance(value, ast.Tuple):
        sl = ann.slice if isinstance(ann, ast.Subscript) else None
        elts = list(sl.elts) if isinstance(sl, ast.Tuple) else []
        out = []
        for i, el in enumerate(value.elts):
            for w in _wrong_for(elts[i] if i < len(elts) else None, el):
                parts = [ast.unparse(e) for e in value.elts]
                parts[i] = w
                out.append(", ".join(parts))
        return out
    return [] if is_none else ["None"]  # Any


class _Collector(ast.NodeVisitor):
    def __init__(self, src: str, only: Optional[set]):
        self.src, self.only = src, only
        self.out: List[dict] = []
        self.fn: List[ast.AST] = []
        self.in_scope = only is None
        self.in_fstring = 0

    def add(self, node: ast.AST, new: str, kind: str, note: str) -> None:
        if not self.in_scope or self.in_fstring:
            return
        self.out.append({"line": node.lineno, "col": node.col_offset, "end_line": node.end_lineno, "end_col": node.end_col_offset,
                         "kind": kind, "old": ast.get_source_segment(self.src, node), "new": new, "note": note})

    def _scoped(self, name: str, node: ast.AST, visit) -> None:
        prev = self.in_scope
        if self.only is not None and not self.fn:
            self.in_scope = name in self.only
        visit(node)
        self.in_scope = prev

    def visit_ClassDef(self, node):
        self._scoped(node.name, node, self.generic_visit)

    def visit_Assign(self, node):
        if self.only is not None and not self.fn and isinstance(node.targets[0], ast.Name):
            self._scoped(node.targets[0].id, node, self.generic_visit)
        else:
            self.generic_visit(node)

    def visit_FunctionDef(self, node):
        def go(n):
            self.fn.append(n)
            # defaults: positional and keyword-only
            for d, arg in zip(n.args.defaults, n.args.args[len(n.args.args) - len(n.args.defaults):]):
                self._default(d, arg)
            for d, arg in zip(n.args.kw_defaults, n.args.kwonlyargs):
                if d is not None:
                    self._default(d, arg)
            body = n.body[1:] if (n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)
                                  and isinstance(n.body[0].value.value, str)) else n.body
            for stmt in body:
                self.visit(stmt)
            self.fn.pop()
        self._scoped(node.name, node, go)

    def _default(self, d: ast.expr, arg: ast.arg) -> None:
        ann = ast.unparse(arg.annotation) if arg.annotation is not None else ""
        if isinstance(d, ast.Constant) and d.value is None:
            new = "{}" if ("Mapping" in ann or "Dict" in ann) else "[]" if ("Sequence" in ann or "List" in ann) else None
            if new:
                self.add(d, new, "default", f"default of {arg.arg}")
        elif isinstance(d, ast.Constant) and isinstance(d.value, bool):
            self.add(d, repr(not d.value), "default", f"default of {arg.arg}")
        elif isinstance(d, ast.Constant) and isinstance(d.value, (int, float)):
            for s in _steps(d.value):
                self.add(d, repr(s), "default", f"default of {arg.arg}")
        elif isinstance(d, ast.Name) and d.id in ("MODEL",):
            self.add(d, "'claude-haiku-5-5'", "default", f"default of {arg.arg}")
        elif isinstance(d, ast.Tuple) and not d.elts:
            pass  # an empty tuple default (``injection_truth=()``): no wrong value of the same type is meaningful
        # visit no further: a numeric default is handled here, not again as a constant

    def visit_JoinedStr(self, node):
        self.in_fstring += 1
        self.generic_visit(node)
        self.in_fstring -= 1

    def visit_Compare(self, node):
        for i, op in enumerate(node.ops):
            for table, kind in ((FLIP, "compare-flip"), (BOUNDARY, "compare-boundary")):
                if type(op) in table:
                    new = ast.Compare(left=node.left, ops=list(node.ops), comparators=node.comparators)
                    new.ops[i] = table[type(op)]()
                    self.add(node, f"({ast.unparse(new)})", kind, f"{type(op).__name__} -> {table[type(op)].__name__}")
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        other = ast.Or() if isinstance(node.op, ast.And) else ast.And()
        self.add(node, f"({ast.unparse(ast.BoolOp(op=other, values=node.values))})", "boolop", f"{type(node.op).__name__} -> {type(other).__name__}")
        self.generic_visit(node)

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not):
            self.add(node, f"({ast.unparse(node.operand)})", "not-removed", "not removed")
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            for s in _steps(node.value):
                self.add(node, repr(s), "number", f"{node.value!r} -> {s!r}")

    def visit_Slice(self, node):
        for bound in (node.lower, node.upper):
            if bound is not None:
                b = ast.unparse(bound)
                self.add(bound, f"({b}) - 1", "slice", "slice bound - 1")
                self.add(bound, f"({b}) + 1", "slice", "slice bound + 1")
        self.generic_visit(node)

    def visit_Return(self, node):
        if self.fn:
            for w in _wrong_for(self.fn[-1].returns, node.value):
                if node.value is None:
                    continue
                self.add(node.value, f"({w})", "return", "return value replaced")
        self.generic_visit(node)


def collect(name: str, showcase: Path = SHOWCASE) -> List[dict]:
    spec = MODULES[name]
    src = (showcase / spec["path"]).read_text(encoding="utf-8")
    c = _Collector(src, spec["only"])
    c.visit(ast.parse(src))
    out = []
    for i, m in enumerate(sorted(c.out, key=lambda m: (m["line"], m["col"], m["kind"], m["new"])), 1):
        m.update(id=f"{name}-{i:03d}", module=name, path=spec["path"])
        out.append(m)
    return out


def apply(src: str, m: dict) -> str:
    lines = src.splitlines(keepends=True)
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln.encode("utf-8")))
    b = src.encode("utf-8")
    start = offs[m["line"] - 1] + m["col"]
    end = offs[m["end_line"] - 1] + m["end_col"]
    out = (b[:start] + m["new"].encode("utf-8") + b[end:]).decode("utf-8")
    ast.parse(out)  # a change must still compile
    return out


# --- the run --------------------------------------------------------------------------------------------------------------

_RED = re.compile(r"((?:tests|pierre)/[\w/]+\.py:\d+: .*)")
ENV_DROP = ("ANTHROPIC_API_KEY", "PIERRE_OTEL_EXPORTER", "PIERRE_OTEL_FILE", "LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


def _pytest(copy: Path, py: str, files: Sequence[str], timeout: int) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ENV_DROP}
    env["GOOGLE_API_KEY"] = ""
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    t = time.time()
    try:
        p = subprocess.run([py, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--tb=line", *files], cwd=copy, env=env,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"rc": "timeout", "tail": "", "secs": round(time.time() - t, 1)}
    tail = [x for x in p.stdout.splitlines() if x.strip()][-3:]
    red = [m.group(1) for m in map(_RED.search, p.stdout.splitlines()) if m][:1]
    return {"rc": p.returncode, "tail": " / ".join(tail)[-400:], "red": red[0][:300] if red else "", "secs": round(time.time() - t, 1)}


def _one(copy: Path, py: str, m: dict, originals: Dict[str, str]) -> dict:
    target = copy / m["path"]
    try:
        target.write_text(apply(originals[m["path"]], m), encoding="utf-8")
        # A test file the copy does not have (a base run of tests added later) is left out: pytest would exit 4 on it,
        # which would read as noticed.
        fast = _pytest(copy, py, [f for f in MODULES[m["module"]]["tests"] if (copy / f).exists()], 300)
        res = {"id": m["id"], "fast": fast}
        if fast["rc"] == 0 or fast["rc"] == 5:
            res["full"] = _pytest(copy, py, [], 900)
            res["noticed"] = res["full"]["rc"] != 0
        else:
            res["noticed"] = True
        return res
    finally:
        target.write_text(originals[m["path"]], encoding="utf-8")


def run(work: Path, out: Path, jobs: int, ids: Optional[set], py: str, names: Sequence[str] = ORDER,
        showcase: Path = SHOWCASE) -> None:
    mutants = [m for n in names for m in collect(n, showcase) if ids is None or m["id"] in ids]
    done = {json.loads(x)["id"] for x in out.read_text().splitlines()} if out.exists() else set()
    mutants = [m for m in mutants if m["id"] not in done]
    copies = []
    for j in range(jobs):
        c = work / f"w{j}"
        if not c.exists():
            shutil.copytree(showcase, c, ignore=shutil.ignore_patterns(".venv", "__pycache__", ".pytest_cache", "*.pyc"))
        copies.append(c)
    originals = {MODULES[n]["path"]: (showcase / MODULES[n]["path"]).read_text(encoding="utf-8") for n in names}
    queue = list(mutants)
    import threading
    lock = threading.Lock()

    def worker(copy: Path) -> None:
        while True:
            with lock:
                if not queue:
                    return
                m = queue.pop(0)
            r = _one(copy, py, m, originals)
            with lock:
                with out.open("a") as fh:
                    fh.write(json.dumps(r) + "\n")
                print(m["id"], "noticed" if r["noticed"] else "UNNOTICED", flush=True)

    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(worker, copies))


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--modules", default=None, help="a group (instruments, reports) or module names, comma-separated")
    r = sub.add_parser("run")
    r.add_argument("--modules", default=None, help="a group (instruments, reports) or module names, comma-separated")
    r.add_argument("--showcase", type=Path, default=SHOWCASE,
                   help="the tree to copy and mutate (default: this checkout's; a `git archive` of a base for a base run)")
    r.add_argument("--work", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--jobs", type=int, default=2)
    r.add_argument("--ids", default=None)
    r.add_argument("--python", default=str(SHOWCASE / ".venv" / "bin" / "python"))
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for n in _names(a.modules):
            for m in collect(n):
                print(json.dumps(m))
        return 0
    if (a.work.resolve().is_relative_to(ROOT)):
        raise SystemExit("--work must be outside the repository")
    a.work.mkdir(parents=True, exist_ok=True)
    run(a.work, a.out, a.jobs, set(a.ids.split(",")) if a.ids else None, a.python, _names(a.modules), a.showcase.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
