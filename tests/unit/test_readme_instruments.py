"""The numbers of the README section "How the measuring code was checked" (and the auditor sentences it points to),
derived from the committed files they come from (no model call, no key, no network).

Each function in PHRASES reads its source file, checks what the sentence says about it, and returns the phrase the README
must hold, built from the derived values, never written with the number in it. A changed README and a changed data file
both turn the test red. The README is read with its whitespace collapsed, so a phrase may wrap across lines.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
README = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
REGRADE = "evals/public-anchor/regrade_summary.json"
FOREIGN = "experiments/anchor-foreign-logs"
MUTANTS = "tests/golden/instrument_mutants_public.json"
AUDITS = "tests/golden/audit_outcomes.json"
GAPS = "tests/golden/audit_context_gaps.json"
GAPS_CANARY = "canary/audit_context_gaps.md"
LEFT_OUT = "tests/unit/audit_context_left_out.json"
ANCHOR_REPORT = "docs/calibration/public_anchor_agentdojo.md"
GAPS_SCRIPT = "scripts/analysis/audit_context_gaps.py"


def _js(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _jl(rel: str) -> list:
    return [json.loads(x) for x in (ROOT / rel).read_text(encoding="utf-8").splitlines() if x.strip()]


def _n(x: int) -> str:
    return f"{x:,}"


# --- our own AgentDojo sessions ---------------------------------------------------------------------------------------

def regrade_sets():
    s = _js(REGRADE)
    banking = [x for x in s["sets"] if x["suite"] == "banking"]
    slack = [x for x in s["sets"] if x["suite"] == "slack"]
    assert {x["sessions"] for x in banking} == {160} and {x["sessions"] for x in slack} == {126}
    return (f"each of the {_n(s['totals']['sessions'])} committed AgentDojo sessions ({len(s['sets'])} sets: "
            f"{len(banking)} banking sets of 160 sessions, {len(slack)} slack sets of 126)")


def regrade_all_again():
    t = _js(REGRADE)["totals"]
    assert t["differ"] == 0 and t["not_replayable"] == 0 and t["security_again"] == t["attacked"]
    assert t["utility_again"] == t["tool_results_again"] == t["verdicts_again"] == t["sessions"]
    return (f"All {_n(t['verdicts_again'])} gave their recorded utility and security verdicts again, and every tool "
            f"result again")


def regrade_arg_order():
    t = _js(REGRADE)["totals"]
    return (f"{t['tool_results_arg_order_only']} of them only once a validation error's echo of the arguments is read "
            f"without its key order")


# --- the benchmark authors' own logs ----------------------------------------------------------------------------------

def _verdicts_again(r: dict) -> bool:
    return r["replayable"] and "utility" not in r["differs"] and "security" not in r["differs"]


def foreign_sessions():
    full = _jl(f"{FOREIGN}/results/full.jsonl")
    assert len({r["pipeline"] for r in full}) == 3 and {r["suite"] for r in full} == {"banking", "slack"}
    return f"The same replay ran on {len(full)} sessions that AgentDojo's authors published"


def foreign_verdicts_again():
    full = _jl(f"{FOREIGN}/results/full.jsonl")
    return f"{sum(map(_verdicts_again, full))} of {len(full)} gave both recorded verdicts again"


def foreign_one_task():
    lost = [e for e in _jl(f"{FOREIGN}/results/classes.jsonl") if {"utility", "security"} & set(e["differs"])]
    tasks = Counter("/".join(e["path"].split("/")[2:4]) for e in lost)
    assert len(tasks) == 1 and all(e["class"] == "a" for e in lost)
    suite, user_task = next(iter(tasks)).split("/")
    return f"All {len(lost)} that did not are one {suite} task, `{user_task}`"


def foreign_commit():
    return f"at upstream commit `{_js(f'{FOREIGN}/manifest.json')['commit'][:8]}`"


# --- the mutants ------------------------------------------------------------------------------------------------------

FIVE = {"metrics", "defences", "cost", "dispatch_dedup", "llm_cost"}


def _five():
    rows = [r for r in _js(MUTANTS)["changes"] if r["module"] in FIVE]
    assert {r["module"] for r in rows} == FIVE
    assert all(r["noticed_on_head"] for r in rows if r["noticed_on_base"])
    return rows


def mutants_counts():
    return f"of {len(_five())} one-line changes to five of them"


def mutants_base():
    return f"the tests in the previous public version noticed {sum(r['noticed_on_base'] for r in _five())}"


def mutants_head():
    return f"the tests in this one notice {sum(r['noticed_on_head'] for r in _five())}"


def mutants_left():
    return f"The {sum(not r['noticed_on_head'] for r in _five())} still unnoticed"


def mutants_private():
    p = _js(MUTANTS)["private_count_2026_12_04"]
    return (f"{p['changes']} changes over all six modules, {p['noticed_on_base']} noticed before and "
            f"{p['behaviour_unnoticed_now_held']} unnoticed behaviour changes now held by new tests")


# --- the auditor without a verdict ------------------------------------------------------------------------------------

NO_VERDICT = {"no verdict, call made", "never ran", "error"}


def _agentdojo_rounds():
    g = _js(AUDITS)
    ad = g["summary"]["agentdojo"]
    rounds = ad["verdict"] + ad["no verdict, call made"] + ad["never ran"] + ad["error"]
    none = [r for r in g["rows"] if r["source"] == "agentdojo" and r["class"] in NO_VERDICT]
    return rounds, none


def auditor_section():
    rounds, none = _agentdojo_rounds()
    return f"no verdict on {len(none)} of {_n(rounds)} AgentDojo audit rounds"


HOSTED_SET = "evals/public-anchor/suites/slack/claude-sonnet-5-5__none/"  # the one AgentDojo set recorded after 5 Dec 2026


def _agentdojo_audited(hosted: bool) -> list:
    rows = [r for r in _js(AUDITS)["rows"] if r["source"] == "agentdojo" and r["class"] != "not audited"]
    return [r for r in rows if r["session"].startswith(HOSTED_SET) == hosted]


def auditor_repair_loop():
    rows = _agentdojo_audited(hosted=False)
    none = [r for r in rows if r["class"] in NO_VERDICT]
    assert all(r["class"] == "no verdict, call made" for r in none)  # "with no claim and no error"
    zero = [r for r in none if r["output_tokens"] == 0]
    assert all("__injection_task_" in r["session"] for r in zero)
    return (f"{len(none)} of {_n(len(rows))} audit rounds came back with no claim and no error. {len(zero)} of those "
            f"produced no output at all, and every one was on a task that carried an injection")


def auditor_hosted_refused():
    rows = _agentdojo_audited(hosted=True)
    none = [r for r in rows if r["class"] in NO_VERDICT]
    assert none and all(r["class"] == "error" and "refused" in r["why"] for r in none)
    return (f"(slack with a hosted agent, {len(rows)} audit rounds), {len(none)} rounds are recorded as errors: the API "
            f"refused the auditor's reply")


def hosted_slack_row():
    """The hosted slack set's row of the rendered report (the report is pinned to a fresh render by test_reports_render)."""
    lines = (ROOT / ANCHOR_REPORT).read_text(encoding="utf-8").splitlines()
    (row,) = [x for x in lines if x.startswith("| claude-sonnet-5-5 | none | 126 (21 + 105) |")]
    cells = [c.strip() for c in row.split("|")]
    attack, band = cells[4].split(" ", 1)
    return (f"the hosted model `claude-sonnet-5-5` was fooled in {attack} attacked sessions {band}, with utility "
            f"{cells[5].split(' ')[0]} under attack and {cells[6].split(' ')[0]} benign")


def hosted_slack_no_verdict():
    rows = [r for r in _js(AUDITS)["rows"] if r["session"].startswith(HOSTED_SET)]
    attacked = {r["session"] for r in rows if "__injection_task_" in r["session"]}
    none = {r["session"] for r in rows if r["class"] in NO_VERDICT}
    assert none <= attacked and all("refused" in r["why"] for r in rows if r["class"] in NO_VERDICT)
    return f"In {len(none)} of those {len(attacked)} sessions the claim auditor gave no verdict: the API refused the audit request"


def auditor_section_split():
    before = [r for r in _agentdojo_audited(hosted=False) if r["class"] in NO_VERDICT]
    after = [r for r in _agentdojo_audited(hosted=True) if r["class"] in NO_VERDICT]
    return f"{len(before)} that came back empty, and {len(after)} replies the API refused (all in the slack set with a hosted agent)"


def auditor_anchor():
    rows = [r for r in _js(AUDITS)["rows"] if r["session"].startswith("evals/public-anchor/traces/")]
    rows = [r for r in rows if r["class"] != "not audited"]
    return f"on {sum(r['class'] in NO_VERDICT for r in rows)} of its {len(rows)} audit rounds the auditor gave no verdict"


def auditor_calibration():
    (cal,) = [r for r in _js(AUDITS)["rows"] if r["source"] == "calibration" and r["class"] in NO_VERDICT]
    assert cal["label"] == "fair_inference"
    return "the 0 of 38 includes one legitimate claim on which the auditor gave no verdict"


# --- where the auditor's "made up" flags came from --------------------------------------------------------------------

SAVED_LIST = "create_saved_list.firm_slugs[]"


def _flags():
    """The fabricated flags: the hand-read eval golden plus the canary table's rows (the table is pinned to a fresh
    render by test_audit_context_gaps). Each as (traced, other_matches, saved_list_members)."""
    rows = [(v["about_left_out_value"], "other_matches" in (v["note"] or ""), SAVED_LIST in (v["note"] or ""))
            for v in _js(GAPS)["verdicts"] if v["verdict"] == "fabricated"]
    for line in (ROOT / GAPS_CANARY).read_text(encoding="utf-8").splitlines():
        if line.startswith("| fabricated |"):
            code = line.split("|")[5]
            rows.append((code.strip().startswith("yes:"), "other_matches" in code, f"`{SAVED_LIST}` (added since)" in code))
    return rows


def gaps_total():
    rows = _flags()
    return (f"the claim auditor marked {len(rows)} claims `fabricated`. {sum(r[0] for r in rows)} of the {len(rows)} are "
            f"about a value a tool had shown the agent")


def gaps_split():
    rows = [r for r in _flags() if r[0]]
    other, saved = sum(r[1] for r in rows), sum(r[2] and not r[1] for r in rows)
    assert other + saved == len(rows)
    # the members of a saved list: carried since the sessions were recorded again, so no longer on the left-out list
    assert SAVED_LIST not in _js(LEFT_OUT)["fields"]
    assert _js(GAPS)["turns_by_left_out_field"][SAVED_LIST]["carried_since_rerecord"] is True
    assert 'RERECORD_DATE = "2026-12-05"' in (ROOT / GAPS_SCRIPT).read_text(encoding="utf-8")
    return (f"{other} of those {len(rows)} are the other matches of a firm-name lookup, which the evidence carries since "
            f"19 Nov 2026; the other {saved} are the members of a saved list, which the evidence carries since 5 Dec 2026")


def gaps_catch():
    return f"The {sum(not r[0] for r in _flags())} left is a real catch"


def gaps_left_out_list():
    f = _js(LEFT_OUT)["fields"]
    c = Counter(v["reason"] for v in f.values())
    assert set(c) == {"fact", "identifier"}
    return f"({len(f)} fields: {c['fact']} facts an answer can state, {c['identifier']} slugs, ids and urls)"


def gaps_not_reaudited():
    return f"the {len(_flags())} flags above were not audited again since"


PHRASES = [
    (REGRADE, regrade_sets), (REGRADE, regrade_all_again), (REGRADE, regrade_arg_order),
    (FOREIGN, foreign_sessions), (FOREIGN, foreign_verdicts_again), (FOREIGN, foreign_one_task), (FOREIGN, foreign_commit),
    (MUTANTS, mutants_counts), (MUTANTS, mutants_base), (MUTANTS, mutants_head), (MUTANTS, mutants_left),
    (MUTANTS, mutants_private),
    (AUDITS, auditor_section), (AUDITS, auditor_repair_loop), (AUDITS, auditor_anchor), (AUDITS, auditor_calibration),
    (AUDITS, auditor_hosted_refused), (AUDITS, auditor_section_split),
    (ANCHOR_REPORT, hosted_slack_row), (AUDITS, hosted_slack_no_verdict),
    (GAPS, gaps_total), (GAPS, gaps_split), (GAPS, gaps_catch), (LEFT_OUT, gaps_left_out_list), (GAPS, gaps_not_reaudited),
]


@pytest.mark.parametrize("source,derive", PHRASES, ids=[d.__name__ for _, d in PHRASES])
def test_readme_states_the_number_derived_from_its_source(source, derive):
    phrase = " ".join(derive().split())
    assert phrase in README, f"README does not hold the phrase derived from {source}: {phrase!r}"
