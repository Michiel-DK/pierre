"""The README's demo section, held: "only the top 50 by cosine similarity are graded by the LLM (in two batched calls), so a
5,000-row file costs the same as a 60-row one. Nothing is stored." and the sample output block of `make demo`.

The live path runs with a fake Gemini client in place of ``google.genai.Client`` (a test double: it counts calls and the
rows in each prompt, and grades from the row text), so ``rank_upload`` goes through the real embedder and the real judge
with no key and no network.

What the code does with a bad judge reply, read from ``pierre/byodata/_judge.py`` and pinned here:
- a reply that is not JSON (or not a list of objects) fails the attempt; the batch is tried twice, then left ungraded;
- a short reply grades the rows it names; the others stay ungraded and the result says ``judge_degraded``;
- an object naming a row id that is not in the batch is dropped;
- one object whose grade is not an integer fails the whole attempt, so the other rows of that batch lose their grade too;
- a grade outside 0-3 is dropped and its row left ungraded (before 5 Dec 2026 it was kept and sorted above every 3).
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("google.genai", reason="the judge and the live embedder import google.genai")

from pierre.byodata import _embedder, _judge, rank  # noqa: E402
from pierre.byodata.rank import rank_upload  # noqa: E402
from tests.unit._no_writes import writes_during  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CRITERIA = "European logistics and freight software companies"
_ROW = re.compile(r"^COMPANY row_id=(\S+) \| name=(.*)$", re.M)


def grade_of(name: str) -> int:
    """The fake judge's grade for a row: from its name, so a grade on the wrong row shows."""
    return int(name[-1]) % 4 if name[-1].isdigit() else len(name) % 4


class FakeGemini:
    """Stands in for ``genai.Client``: ``models.embed_content`` and ``models.generate_content``, both counted."""

    def __init__(self, reply=None):
        self.embed_calls, self.judge_prompts, self.reply = [], [], reply
        self.models = self

    def embed_content(self, *, model, contents, config):
        self.embed_calls.append((len(contents), config.task_type, config.output_dimensionality))
        vec = lambda t: [1.0, 0.0] + [0.0] * 766 if "logistics" in t.lower() else [0.0, 1.0] + [0.0] * 766
        return SimpleNamespace(embeddings=[SimpleNamespace(values=vec(t)) for t in contents])

    def generate_content(self, *, model, contents, config):
        self.judge_prompts.append(contents)
        rows = _ROW.findall(contents)
        if self.reply is not None:
            text = self.reply(len(self.judge_prompts), rows)
        else:
            text = json.dumps([{"row_id": rid, "grade": grade_of(name), "reason": f"about {name}"} for rid, name in rows])
        usage = SimpleNamespace(prompt_token_count=len(contents) // 4, candidates_token_count=10 * len(rows),
                                thoughts_token_count=0)
        return SimpleNamespace(text=text, usage_metadata=usage)


@pytest.fixture
def gemini(monkeypatch):
    """Every ``genai.Client(...)`` the live path builds is one FakeGemini (the judge's and the embedder's)."""
    from google import genai

    fake = FakeGemini()
    monkeypatch.setattr(genai, "Client", lambda *a, **k: fake)
    return fake


def book(n: int) -> bytes:
    """n rows, names and topics of one width (so every prompt has the same size), half of them about logistics."""
    lines = ["Company,Blurb,Country"]
    for i in range(n):
        topic = "logistics freight forwarding across Europe" if i % 2 == 0 else "consumer mobile games studio across Europe"
        lines.append(f"Company {i:04d},{topic} for enterprise customers,NL")
    return ("\n".join(lines) + "\n").encode()


def rows_per_call(fake: FakeGemini) -> list:
    return [len(_ROW.findall(p)) for p in fake.judge_prompts]


# --- top 50, two batched calls, the same for 60 rows and 5,000 -------------------------------------------------------------


def test_the_readme_sentence_is_the_codes_numbers():
    readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    calls = math.ceil(rank.DEFAULT_TOP_K / _judge.DEFAULT_BATCH_SIZE)
    words = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}
    assert (f"only the top {rank.DEFAULT_TOP_K} by cosine similarity are graded by the LLM (in {words[calls]} batched "
            f"calls)") in readme


@pytest.mark.parametrize("n", [60, 5000])
def test_a_60_row_and_a_5000_row_file_make_the_same_judge_calls(gemini, n):
    result = rank_upload("book.csv", book(n), CRITERIA)
    assert (result.total_rows, result.ranked_rows, result.truncated_rows) == (n, n, 0)
    assert rows_per_call(gemini) == [25, 25]
    sizes = [len(p) for p in gemini.judge_prompts]
    assert max(sizes) <= 1.01 * min(sizes)  # same rows per prompt; only the row ids' digits differ
    assert result.judged is True and result.judge_degraded is False
    assert result.cost_usd > 0


def test_the_judge_cost_does_not_grow_with_the_file(gemini):
    small = rank_upload("book.csv", book(60), CRITERIA)
    prompts_small, gemini.judge_prompts = gemini.judge_prompts, []
    big = rank_upload("book.csv", book(5000), CRITERIA)
    assert len(gemini.judge_prompts) == len(prompts_small) == 2
    for a, b in zip(gemini.judge_prompts, prompts_small):
        assert abs(len(a) - len(b)) <= 0.01 * len(b)  # the row ids of a 5,000-row file have more digits
    assert big.cost_usd == pytest.approx(small.cost_usd, rel=0.01)


def test_the_embedding_calls_do_grow_with_the_file(gemini):
    """The README's "costs the same" holds for the LLM grade only: the live embedder sends 100 rows per call."""
    rank_upload("book.csv", book(60), CRITERIA)
    assert gemini.embed_calls == [(60, "RETRIEVAL_DOCUMENT", 768), (1, "RETRIEVAL_QUERY", 768)]
    gemini.embed_calls = []
    rank_upload("book.csv", book(5000), CRITERIA)
    assert len(gemini.embed_calls) == 51 and {c[0] for c in gemini.embed_calls[:50]} == {100}


def test_the_live_embedder_normalises_its_vectors(gemini):
    emb = _embedder.GeminiEmbedder(api_key="k")
    (v,) = emb.embed_documents(["x"])
    assert len(v) == 768 and abs(sum(a * a for a in v) - 1.0) < 1e-12


def test_only_the_cosine_top_50_reach_the_judge(gemini):
    rank_upload("book.csv", book(200), CRITERIA)
    judged = [name for p in gemini.judge_prompts for _, name in _ROW.findall(p)]
    assert len(judged) == 50
    assert judged == [f"Company {i:04d}" for i in range(0, 100, 2)]  # the logistics rows, in file order (cosine ties)


# --- the grade lands on its row; best fit first ----------------------------------------------------------------------------


def test_each_grade_lands_on_its_own_row_and_the_list_comes_back_best_fit_first(gemini):
    result = rank_upload("book.csv", book(60), CRITERIA, limit=50)
    assert len(result.results) == 50
    for r in result.results:
        assert (r.grade, r.reason) == (grade_of(r.name), f"about {r.name}")
    grades = [r.grade for r in result.results]
    assert grades == sorted(grades, reverse=True) and grades[0] == 3


# --- bad replies -----------------------------------------------------------------------------------------------------------


def run_with(gemini, reply, n=60):
    gemini.reply = reply
    return rank_upload("book.csv", book(n), CRITERIA, limit=50)


def good(rows):
    return [{"row_id": rid, "grade": grade_of(name), "reason": f"about {name}"} for rid, name in rows]


def test_a_reply_that_is_not_json_is_retried_once_then_the_batch_stays_ungraded(gemini):
    result = run_with(gemini, lambda call, rows: "not json" if call <= 2 else json.dumps(good(rows)))
    assert len(gemini.judge_prompts) == 3  # batch 1 twice (both bad), batch 2 once
    assert sum(r.grade is None for r in result.results) == 25
    assert result.judged is True and result.judge_degraded is True
    assert [r.grade is None for r in result.results] == [False] * 25 + [True] * 25  # ungraded rows sort last


def test_a_reply_that_fails_then_succeeds_keeps_the_grades(gemini):
    result = run_with(gemini, lambda call, rows: "{" if call == 1 else json.dumps(good(rows)))
    assert len(gemini.judge_prompts) == 3
    assert result.judge_degraded is False and all(r.grade is not None for r in result.results)


def test_a_reply_that_is_an_object_not_a_list_fails_the_attempt(gemini):
    result = run_with(gemini, lambda call, rows: json.dumps({"row_id": rows[0][0], "grade": 3}))
    assert len(gemini.judge_prompts) == 4
    assert result.judged is False and result.judge_degraded is True


def test_a_short_reply_grades_only_the_rows_it_names(gemini):
    result = run_with(gemini, lambda call, rows: json.dumps(good(rows)[:10]))
    assert len(gemini.judge_prompts) == 2  # not retried: a short reply is a reply
    assert sum(r.grade is not None for r in result.results) == 20
    assert result.judged is True and result.judge_degraded is True


def test_an_unknown_row_id_is_dropped(gemini):
    def reply(call, rows):
        objs = good(rows)
        objs[0] = {"row_id": "r99999", "grade": 3, "reason": "not in the batch"}
        return json.dumps(objs)

    result = run_with(gemini, reply)
    assert all(r.reason != "not in the batch" for r in result.results)
    assert sum(r.grade is None for r in result.results) == 2  # the first row of each batch
    assert result.judge_degraded is True


def test_one_grade_that_is_not_an_integer_loses_the_whole_batch(gemini):
    def reply(call, rows):
        objs = good(rows)
        if call <= 2:
            objs[0]["grade"] = "high"
        return json.dumps(objs)

    result = run_with(gemini, reply)
    assert len(gemini.judge_prompts) == 3
    assert sum(r.grade is None for r in result.results) == 25
    assert result.judge_degraded is True


@pytest.mark.parametrize("bad", [7, 4, -1])
def test_a_grade_outside_0_to_3_is_dropped_and_the_row_left_ungraded(gemini, bad):
    """Before 5 Dec 2026 a grade of 7 was kept and sorted above every real 3, so one bad object put its row first."""
    def reply(call, rows):
        objs = good(rows)
        objs[-1]["grade"] = bad
        return json.dumps(objs)

    result = run_with(gemini, reply)
    assert all(r.grade in (None, 0, 1, 2, 3) for r in result.results)
    assert sum(r.grade is None for r in result.results) == 2  # the last row of each batch
    assert result.results[0].grade == 3 and result.judge_degraded is True


def test_the_edges_of_the_scale_are_kept(gemini):
    def reply(call, rows):
        objs = good(rows)
        objs[0]["grade"], objs[1]["grade"] = 0, 3
        return json.dumps(objs)

    result = run_with(gemini, reply)
    assert result.judge_degraded is False and all(r.grade is not None for r in result.results)


# --- nothing is stored -----------------------------------------------------------------------------------------------------


def test_nothing_is_stored_by_a_live_run_with_the_judge(gemini, tmp_path, monkeypatch):
    import tempfile

    own_tmp, own_cwd = tmp_path / "tmp", tmp_path / "cwd"
    own_tmp.mkdir()
    own_cwd.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(own_tmp))
    monkeypatch.chdir(own_cwd)
    rank_upload("book.csv", book(60), CRITERIA)  # warm-up: lazy imports
    written = writes_during(lambda: rank_upload("book.csv", book(60), CRITERIA))
    assert written == []
    assert list(own_tmp.iterdir()) == [] and list(own_cwd.iterdir()) == []
    assert len(gemini.judge_prompts) == 4


# --- the demo script -------------------------------------------------------------------------------------------------------


def _demo():
    import importlib.util

    spec = importlib.util.spec_from_file_location("byodata_demo_judge", ROOT / "scripts" / "demo" / "byodata_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_with_a_key_the_demo_uses_the_live_embedder_and_the_judge(gemini, monkeypatch):
    demo = _demo()
    monkeypatch.setenv("GOOGLE_API_KEY", "a-real-looking-key")
    result = demo.run(demo.DEFAULT_FILE, demo.DEFAULT_CRITERIA, offline=False, use_judge=True, limit=5)
    assert result.judged is True and len(gemini.judge_prompts) == 1  # 19 ranked rows: one batch
    assert gemini.embed_calls[0][1] == "RETRIEVAL_DOCUMENT"
    gemini.judge_prompts = []
    result = demo.run(demo.DEFAULT_FILE, demo.DEFAULT_CRITERIA, offline=False, use_judge=False, limit=5)
    assert result.judged is False and gemini.judge_prompts == []


def test_without_a_key_the_demo_calls_nothing(gemini, monkeypatch):
    demo = _demo()
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    result = demo.run(demo.DEFAULT_FILE, demo.DEFAULT_CRITERIA, offline=False, use_judge=True, limit=5)
    assert result.judged is False and gemini.judge_prompts == [] and gemini.embed_calls == []


def test_the_readme_sample_output_is_what_make_demo_prints():
    """Every line of the README's `make demo` block, in its order, is a line of the demo's table (the block leaves lines
    out, so it is held as an ordered subsequence; built from ``format_result``, so no local path is printed)."""
    demo = _demo()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    block = readme.split("```\n$ make demo\n", 1)[1].split("```", 1)[0].splitlines()
    shown = [ln for ln in block if ln.strip() and ln.strip() != "..."]
    assert len(shown) >= 7
    result = demo.run(demo.DEFAULT_FILE, demo.DEFAULT_CRITERIA, offline=True, use_judge=True, limit=10)
    printed = demo.format_result(result, live=False).splitlines()
    it = iter(printed)
    missing = [ln for ln in shown if not any(ln == p for p in it)]
    assert missing == [], f"README sample lines not printed by make demo (in this order): {missing}"
