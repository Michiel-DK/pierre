"""`make reports` as a test: each of its six render commands, run in process into a temporary directory, must give the
committed report byte for byte (no model call, no key, no network, nothing written into the tree).

Each render goes through the entry point its Makefile line calls (``main`` with ``--render-md``, ``render_md``,
``cmd_render``), with only the output path pointed at ``tmp_path``, so what the command adds around the pure renderer (a
trailing newline, the file name) is held too. A difference is a stale report or a renderer change: re-run
``make reports`` and read the diff before committing either.

``test_make_reports_runs_exactly_these_renders`` reads the Makefile's ``reports`` recipe, so a seventh render added there
without a test here turns red.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CAL = ROOT / "docs" / "calibration"


def load(script: str):
    """Import a script under scripts/analysis by its path, under a name of its own (no shared module cache)."""
    path = ROOT / "scripts" / "analysis" / script
    spec = importlib.util.spec_from_file_location(f"_render_{path.stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _OutPath:
    """A stand-in for a report path inside the tree: written to a temporary file, and printable relative to ROOT the
    way the anchor script prints it."""

    def __init__(self, real: Path, rel: str):
        self.real, self.rel = real, rel
        self.parent = real.parent

    def write_text(self, text, encoding=None):
        return self.real.write_text(text, encoding=encoding or "utf-8")

    def relative_to(self, _root):
        return self.rel


def render_claim_auditor(tmp_path, monkeypatch) -> bytes:
    mod = load("claim_auditor_calibration_harness.py")
    out = tmp_path / "claim_auditor_calibration_report.md"
    monkeypatch.setattr(mod, "_REPORT_MD_PATH", out)
    monkeypatch.setattr(sys, "argv", ["claim_auditor_calibration_harness.py", "--render-md"])
    assert mod.main() == 0
    return out.read_bytes()


def render_competitor_threshold(tmp_path, monkeypatch) -> bytes:
    mod = load("competitor_threshold_calibration_harness.py")
    out = tmp_path / "competitor_threshold_calibration_report.md"
    monkeypatch.setattr(mod, "_REPORT_MD_PATH", out)
    monkeypatch.setattr(sys, "argv", ["competitor_threshold_calibration_harness.py", "--render-md"])
    assert mod.main() == 0
    return out.read_bytes()


def render_threshold_reachability(tmp_path, monkeypatch) -> bytes:
    mod = load("render_threshold_reachability.py")
    out = tmp_path / "threshold_reachability_report.md"
    monkeypatch.setattr(mod, "REPORT", out)
    assert mod.main() == 0
    return out.read_bytes()


def render_agent_context_spot_check(tmp_path, monkeypatch) -> bytes:
    mod = load("agent_context_spot_check.py")
    out = tmp_path / "agent_context_spot_check_report.md"
    monkeypatch.setattr(mod, "REPORT", out)
    monkeypatch.setattr(sys, "argv", ["agent_context_spot_check.py", "--render-md"])
    assert mod.main() == 0
    return out.read_bytes()


def render_public_anchor(tmp_path, monkeypatch) -> bytes:
    mod = load("public_anchor_agentdojo.py")
    out = tmp_path / "public_anchor_agentdojo.md"
    monkeypatch.setattr(mod, "REPORT", _OutPath(out, "docs/calibration/public_anchor_agentdojo.md"))
    monkeypatch.setattr(sys, "argv", ["public_anchor_agentdojo.py", "--render-md"])
    assert mod.main() in (0, None)
    return out.read_bytes()


def render_agent_eval(tmp_path, monkeypatch) -> bytes:
    mod = load("agent_eval.py")
    out = tmp_path / "agent_eval_report.md"
    monkeypatch.setattr(mod, "REPORT", out)
    assert mod.cmd_render(None) == 0
    return out.read_bytes()


# (script as the Makefile names it, committed report, render)
RENDERS = [
    ("claim_auditor_calibration_harness.py --render-md", "claim_auditor_calibration_report.md", render_claim_auditor),
    ("competitor_threshold_calibration_harness.py --render-md", "competitor_threshold_calibration_report.md",
     render_competitor_threshold),
    ("render_threshold_reachability.py", "threshold_reachability_report.md", render_threshold_reachability),
    ("agent_context_spot_check.py --render-md", "agent_context_spot_check_report.md", render_agent_context_spot_check),
    ("public_anchor_agentdojo.py --render-md", "public_anchor_agentdojo.md", render_public_anchor),
    ("agent_eval.py render-md", "agent_eval_report.md", render_agent_eval),
]


@pytest.mark.parametrize("command,report,render", RENDERS, ids=[r for _, r, _ in RENDERS])
def test_the_committed_report_is_its_render(command, report, render, tmp_path, monkeypatch):
    committed = (CAL / report).read_bytes()
    before = {p: p.stat().st_mtime_ns for p in CAL.iterdir()}
    rendered = render(tmp_path, monkeypatch)
    assert {p: p.stat().st_mtime_ns for p in CAL.iterdir()} == before, "the render wrote into docs/calibration/"
    if rendered != committed:
        a, b = committed.decode("utf-8").splitlines(), rendered.decode("utf-8").splitlines()
        first = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
        pytest.fail(
            f"docs/calibration/{report} is not what `python scripts/analysis/{command}` renders now: first difference at "
            f"line {first + 1}\n  committed: {a[first] if first < len(a) else '<end>'!r}\n"
            f"  rendered:  {b[first] if first < len(b) else '<end>'!r}\n"
            f"  ({len(committed)} bytes committed, {len(rendered)} rendered; run `make reports` and read the diff)")


def test_make_reports_runs_exactly_these_renders():
    text = (ROOT / "Makefile").read_text(encoding="utf-8")
    recipe = re.search(r"^reports:\n((?:\t.*\n)+)", text, re.M).group(1)
    lines = [ln.strip() for ln in recipe.splitlines()]
    renders = [re.sub(r"^\$\(PY\) scripts/analysis/", "", ln) for ln in lines if ln.startswith("$(PY) scripts/analysis/")]
    assert renders == [c for c, _, _ in RENDERS]
    # "fails if any changes" (README, "Run it"): the recipe ends on a diff of the reports that exits non-zero.
    assert lines[-1] == "git diff --exit-code -- docs/calibration/"
