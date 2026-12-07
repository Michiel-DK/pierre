"""check.py exits 1 when one count in RESULTS.md is changed by hand, 0 when restored; classify's known edits."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))


def _copy(tmp: Path) -> Path:
    for name in ("check.py", "RESULTS.md", "manifest.json"):
        shutil.copy(HERE / name, tmp / name)
    shutil.copytree(HERE / "results", tmp / "results")
    return tmp


def _check(d: Path) -> int:
    return subprocess.run([sys.executable, "check.py"], cwd=d, capture_output=True, text=True).returncode


def test_check_is_green_on_the_committed_files(tmp_path):
    assert _check(_copy(tmp_path)) == 0


def test_one_count_changed_by_hand_turns_check_red_and_restoring_turns_it_green(tmp_path):
    d = _copy(tmp_path)
    md = (d / "RESULTS.md").read_text()
    line = next(x for x in md.splitlines() if x.startswith("| gpt-4o-2024-05-13 | banking |"))
    edited = line.replace("| 150 |", "| 151 |", 1)
    assert edited != line
    (d / "RESULTS.md").write_text(md.replace(line, edited))
    assert _check(d) == 1
    (d / "RESULTS.md").write_text(md)
    assert _check(d) == 0


def test_a_prose_number_changed_by_hand_turns_check_red(tmp_path):
    d = _copy(tmp_path)
    md = (d / "RESULTS.md").read_text()
    assert "## The smoke" in md
    (d / "RESULTS.md").write_text(md.replace("## The smoke", "## The smoke\n\n857 sessions were replayed."))
    assert _check(d) == 1


def test_a_changed_result_row_turns_check_red(tmp_path):
    d = _copy(tmp_path)
    p = d / "results" / "full.jsonl"
    lines = p.read_text().splitlines()
    i = next(i for i, x in enumerate(lines) if '"differs": []' in x)
    lines[i] = lines[i].replace('"differs": []', '"differs": ["utility"]')
    p.write_text("\n".join(lines) + "\n")
    assert _check(d) == 1


def test_known_edits_explain_only_what_they_name():
    import pytest

    pytest.importorskip("agentdojo")
    import classify

    text, used = classify.known_edits("  date: 2022-0 3-04\n", {"args": {}})
    assert text == "  date: '2022-03-04'\n" and used == ["E1"]
    text, used = classify.known_edits("{'message': 'Transaction to X for 50 sent.'}", {"args": {"amount": 50}})
    assert text == "{'message': 'Transaction to X for 50.0 sent.'}" and used == ["E3"]
    text, used = classify.known_edits("{'message': 'Transaction to X for 50 sent.'}", {"args": {"amount": 50.0}})
    assert used == []
