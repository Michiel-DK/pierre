"""README, "Run it": each line of the command block bound to the file that makes it true.

`make test` (offline, no key) is held by test_offline.py, `make reports` by test_reports_render.py and `make demo` by
test_byodata_judge.py. This file holds the rest of the block: the Python version, what `make install` installs, what
`make demo-agent` replays, the cap of `make agent-eval`, and what `make record-agent` runs.
"""
from __future__ import annotations

import importlib.util
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
MAKEFILE = (ROOT / "Makefile").read_text(encoding="utf-8")
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
WORDS = {1: "one", 2: "two", 3: "three", 4: "four"}


def recipe(target: str) -> list:
    m = re.search(rf"^{re.escape(target)}:[^\n]*\n((?:\t.*\n)+)", MAKEFILE, re.M)
    assert m, target
    return [ln.strip() for ln in m.group(1).splitlines()]


def run_it() -> str:
    return README.split("## Run it", 1)[1].split("## Layout", 1)[0]


def test_python_version_is_the_packages():
    (version,) = re.findall(r'requires-python = ">=(\d+\.\d+)"', PYPROJECT)
    assert f"Python {version}+." in run_it()


def test_make_install_installs_the_extras_it_names():
    (extras,) = re.findall(r'pip install -q -e "\.\[([a-z,]+)\]"', "\n".join(recipe("install")))
    extras = extras.split(",")
    assert extras[0] == "test"
    named = ", ".join(extras[1:-1]) + f" and {extras[-1]}"
    assert f"make install # venv + package + test deps + the {named} extras" in run_it()


def test_make_demo_agent_replays_the_sessions_it_names_offline():
    spec = importlib.util.spec_from_file_location("agent_demo_run_it", ROOT / "scripts" / "demo" / "agent_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for sid in mod.SESSIONS:
        assert (ROOT / "tests" / "fixtures" / "agent_recordings" / f"{sid}.jsonl").exists(), sid
    assert recipe("demo-agent") == ["env -u ANTHROPIC_API_KEY $(PY) scripts/demo/agent_demo.py"]
    assert f"make demo-agent # replay {WORDS[len(mod.SESSIONS)]} recorded agent sessions, offline" in run_it()


def test_make_agent_eval_cap_is_the_runs():
    from pierre.agent.eval_run import CAP_FACTOR

    assert f"capped at {CAP_FACTOR:g}x its printed estimate" in run_it()
    assert recipe("agent-eval")[0] == "$(PY) scripts/analysis/agent_eval.py run"


def test_make_record_agent_records_the_agent_sessions():
    assert recipe("record-agent") == ["$(PY) scripts/demo/agent_record.py"]
    assert "`make record-agent` re-records the agent sessions" in run_it()
    assert "(`python scripts/analysis/claim_auditor_calibration_harness.py`)" in run_it()
    assert (ROOT / "scripts" / "analysis" / "claim_auditor_calibration_harness.py").exists()
