"""The README's result numbers, derived from the committed files they come from (no model call, no key, no network).

Each entry in BOUND names a README section, the committed source file, and a function that reads that file, computes the
number and returns the phrase the README must hold with it. The phrase is built from the derived value, never written
with the number in it, so a changed README and a changed data file both turn the test red. The README is read with its
whitespace collapsed, the way test_canary_alerts.py reads it, so a phrase may wrap across lines.

NOT_BOUND lists the result numbers that no committed file gives, one reason each. Each phrase must still appear in the
README, so the list can not rot: an entry whose sentence changed fails until the list is updated with it.

Out of scope here: the section "Watching it run" (test_canary_alerts.py binds it) and the demo section (not a result).
Counting words that describe the design rather than a result ("one Claude call", "one JSON line per turn", "one registry",
"one user message", "one file per demo session") are not listed.
"""
from __future__ import annotations

import collections
import datetime
import glob
import hashlib
import json
import re
from pathlib import Path

import pytest

from pierre.agent import loop, registry, repair
from pierre.anchor.metrics import wilson

ROOT = Path(__file__).resolve().parents[2]
README = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())

_WORDS = {0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
          9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}


def word(n: int) -> str:
    return _WORDS[n]


def Word(n: int) -> str:
    return _WORDS[n].capitalize()


def times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{word(n)} times")


def jl(rel: str) -> list:
    return [json.loads(x) for x in (ROOT / rel).read_text(encoding="utf-8").splitlines() if x.strip()]


def js(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def pct_range(lo: float, hi: float) -> str:
    """Wilson bounds as the anchor renderer prints them (scripts/analysis/public_anchor_agentdojo.py: .0f, en dash)."""
    return f"{100 * lo:.0f}–{100 * hi:.0f}%"


def day_month(iso: str) -> str:
    d = datetime.date.fromisoformat(iso[:10])
    return f"{d.day} {d.strftime('%b')}"


# --- sources ---------------------------------------------------------------------------------------------------------------

CLAIM = "tests/golden/claim_auditor_calibration_snapshot.json"
REACH = "tests/golden/threshold_reachability_snapshot.json"
COMP = "tests/golden/competitor_threshold_calibration_snapshot.json"
SPOT = "tests/golden/agent_context_spot_check_snapshot.json"
REC = "tests/fixtures/agent_recordings"
FIRMS = "data/agent/firms.json"
EVAL = "data/agent_eval"
PRED_EVAL = "docs/calibration/agent_eval_predictions.md"
BANK = "evals/public-anchor/agentdojo_banking_sessions.jsonl"
BARE = "evals/public-anchor/arms/claude-sonnet-5-5__bare/sessions.jsonl"
PRED_ANCHOR = "evals/public-anchor/PREDICTIONS.md"
SLACK = "evals/public-anchor/suites/slack/qwen3-8b__{arm}/sessions.jsonl"
CANARY = "canary/runs"


# --- section 1: the claim auditor ------------------------------------------------------------------------------------------


def _claim():
    s = js(CLAIM)
    cm = s["confusion_matrix"]
    assert sum(sum(row.values()) for row in cm.values()) == s["n_fixtures"]
    n_legit = sum(cm["verified"].values()) + sum(cm["fair_inference"].values())
    fp = cm["verified"]["fabricated"] + cm["fair_inference"]["fabricated"]
    n_fab = sum(cm["fabricated"].values())
    caught = cm["fabricated"]["fabricated"]
    return s, n_legit, fp, n_fab, caught


def _caught(capture: dict) -> int:
    return int(capture["fabricated_caught"].split(" of ")[0])


def s1_claims():
    s, *_ = _claim()
    return f"Run over {s['n_fixtures']} claims written and labelled by Claude"


def s1_fp():
    s, n_legit, fp, _, _ = _claim()
    return f"wrongly flagged {fp} of {n_legit} legitimate claims (target ≤ {s['fp_rate_threshold']:.0%})"


def s1_recall():
    s, _, _, n_fab, caught = _claim()
    return f"caught {caught} of {n_fab} fabricated ones (target ≥ {s['recall_floor']:.0%})"


def s1_fp_bound():
    # Rule of three on zero errors in n_legit (the harness's own wording, claim_auditor_calibration_harness.py).
    _, n_legit, fp, _, _ = _claim()
    assert fp == 0
    return f"Zero false positives at that size still allow a true false-positive rate up to ~{3 / n_legit:.0%}"


def s1_gemini():
    s, _, _, n_fab, _ = _claim()
    gem = [e for e in s["earlier_captures"] if e["model"].startswith("gemini")]
    assert len(gem) == 1
    return f"the auditor used to run on Gemini Flash ({_caught(gem[0])} of {n_fab}, {word(len(gem))} capture)"


def _claude_captures():
    s, _, _, n_fab, caught = _claim()
    earlier = [e for e in s["earlier_captures"] if e["model"] == s["model"]]
    assert len(earlier) == 1
    return s, earlier[0], n_fab, caught


def s1_reruns():
    s, first, n_fab, caught = _claude_captures()
    return (f"Re-running the port on the same fixtures {times(2)} gave {_caught(first)} of {n_fab} and then "
            f"{caught} of {n_fab}")


def s1_recall_bounds():
    # The worse capture: Wilson lower bound. The old single capture (Gemini, zero misses): rule of three, as the
    # report renders it ("95%, rule of three"), not Wilson.
    s, first, n_fab, caught = _claude_captures()
    worst = min(_caught(first), caught)
    low = wilson(worst, n_fab)[0]
    gem = [e for e in s["earlier_captures"] if e["model"].startswith("gemini")][0]
    assert _caught(gem) == n_fab
    return (f"The worse capture allows a true recall as low as ~{low:.0%} (Wilson, 95%), against ~{1 - 3 / n_fab:.0%} "
            f"for the old single capture")


def s1_no_claim():
    s, first, _, _ = _claude_captures()
    labels = {f["id"]: f["label"] for f in s["per_fixture"]}
    (a,) = first["no_claim_fixtures"]
    (b,) = s["no_claim_fixtures"]
    assert labels[a] == "fabricated" and labels[b] == "fair_inference"
    assert s["errored_fixtures"] == []
    return f"a fabricated fixture, `{a}`, in the first, and a fair-inference one, `{b}`, in the second"


def s1_one_each():
    s, first, _, _ = _claude_captures()
    (n,) = {len(first["no_claim_fixtures"]), len(s["no_claim_fixtures"])}
    return f"In each capture {word(n)} fixture came back with no extracted claim and no API error"


# --- section 2: threshold reachability -------------------------------------------------------------------------------------


def _reach():
    s = js(REACH)
    rows = {r["name"]: r for r in s["rows"]}
    return s, rows["PORTFOLIO_SEMANTIC_CONFLICT_THRESHOLD"]


def s2_threshold():
    _, r = _reach()
    return f"one of the firm's portfolio companies reached {r['threshold']:.2f}"


def s2_comparisons():
    s, r = _reach()
    return f"Across {r['n_total']:,} comparisons ({word(s['n_pitches'])} test pitches against every portfolio-company embedding"


def s2_max():
    _, r = _reach()
    assert r["count_at_or_above"] == 0 and r["verdict"] == "FAIL"
    return f"the highest similarity was {r['observed_max']:.3f}, so the warning could never trigger"


def s2_related():
    s, r = _reach()
    others = [x for x in s["rows"] if x["verdict"] == "FAIL" and x["name"] != r["name"]]
    return f"{Word(len(others))} related thresholds had the same problem"


# --- section 3: no threshold could fix it ----------------------------------------------------------------------------------


def _comp():
    s = js(COMP)
    pos = [p["similarity"] for c in s["cases"] for p in c["positive_matches"]]
    return s, pos


def s3_zero_fp():
    s, _ = _comp()
    z = s["overall_separation_vs_all_negatives"]["zero_fp"]
    assert z["threshold"] > z["floor"]
    return (f"a threshold of {z['threshold']:g} looks fine: {z['positives_retained']} of {z['n_positives']} labelled "
            f"competitor pairs caught, no false positives")


def s3_small_set():
    s, pos = _comp()
    distinct = {p["company_name"].casefold() for c in s["cases"] for p in c["positive_matches"]}
    return (f"That set is small: {word(len(s['cases']))} test cases, and the {len(pos)} pairs are about {len(distinct)} "
            f"distinct companies counted once per investor")


def s3_pitches():
    s, _ = _comp()
    return f"The decisive test replays the real matcher on {len(s['candidate_pool_flood_check']['per_pitch'])} test pitches"


def _flood(th: str) -> str:
    s, _ = _comp()
    v = [p["by_threshold"][th]["conflict_flagged_pct"] for p in s["candidate_pool_flood_check"]["per_pitch"]]
    return f"{min(v) * 100:.0f}–{max(v) * 100:.0f}%"


def s3_flood_62_65():
    return f"At 0.62, {_flood('0.62')} of them are flagged; at 0.65, still {_flood('0.65')}"


def s3_flood_68():
    _, pos = _comp()
    assert max(pos) < 0.68  # "no labelled competitor scores that high either"
    return f"Raise the bar to 0.68 and flagging drops to {_flood('0.68')}, but no labelled competitor scores that high"


def s3_band():
    _, pos = _comp()
    return f"they score in the same band as real competitors ({min(pos):.2f}–{max(pos):.2f} in the labelled set)"


# --- the agent -------------------------------------------------------------------------------------------------------------


def a_tools_firms():
    n_firms = len(js(FIRMS)["firms"])
    return f"Everything it knows comes from {len(registry.REGISTRY)} tools over {n_firms} invented firms"


def a_draft_cap():
    return f"It stops at {loop.MAX_TOOL_ITERATIONS} model calls per draft"


def a_read_write():
    n_write = len(registry.WRITE_TOOLS)
    return f"{Word(len(registry.REGISTRY) - n_write)} tools read, {word(n_write)} write"


def a_repair_cap():
    return f"until it is clean or {word(repair.MAX_REPAIR_ROUNDS)} repair rounds have run"


def a_steps_cap():
    d, r, k = loop.MAX_TOOL_ITERATIONS, repair.REPAIR_ITERATIONS, repair.MAX_REPAIR_ROUNDS
    return f"(at most {d + k * r} per turn: {d} for the draft, {r} for each repair round)"


def _recordings():
    traces = sorted(glob.glob(str(ROOT / REC / "*.trace.jsonl")))
    rows = [json.loads(x) for t in traces for x in Path(t).read_text(encoding="utf-8").splitlines() if x.strip()]
    recs = [t.replace(".trace.jsonl", ".jsonl") for t in traces]
    responses = sum(len(Path(r).read_text(encoding="utf-8").splitlines()) - 1 for r in recs)  # line 1 is the header
    return traces, rows, recs, responses


def a_recordings():
    traces, rows, _, responses = _recordings()
    assert {r["split"] for r in rows} == {"train"}
    agent = sum(r["steps"] for r in rows)
    auditor = sum(r["meta"]["auditor_calls"] for r in rows)
    assert agent + auditor == responses  # every call is one recorded response
    model = {r["model"] for r in rows}
    assert len(model) == 1
    return (f"`make record-agent` records {len(traces)} train-case sessions ({len(rows)} turns) on `{model.pop()}`: "
            f"{agent} agent calls and {auditor} auditor calls in the committed files")


def a_no_repair():
    _, rows, _, _ = _recordings()
    assert all(len(r["meta"]["rounds"]) == 1 for r in rows)
    return "No recording contains a repair round"


def _first_recording_log():
    """The log lines of the first recording day (13 Nov 2026): the defects story of the README is about those."""
    return [x for x in jl(f"{REC}/record_log.jsonl") if x["recorded_on"] == "2026-11-13"]


def a_log_lines():
    log = _first_recording_log()
    last = {x["session"]: x["sha256"] for x in log}
    discarded = [x for x in log if x["sha256"] != last[x["session"]]]
    return f"(`record_log.jsonl` still holds their {word(len(discarded))} log lines, which match no file)"


def a_rerecorded():
    twice = [s for s, n in collections.Counter(x["session"] for x in _first_recording_log()).items() if n > 1]
    return f"The {word(len(twice))} affected sessions were recorded again"


def a_rerecorded_dec():
    _, _, recs, _ = _recordings()
    shas = {hashlib.sha256(Path(r).read_bytes()).hexdigest() for r in recs}
    dec = {x["session"] for x in jl(f"{REC}/record_log.jsonl") if x["recorded_on"] == "2026-12-05" and x["sha256"] in shas}
    assert len(dec) == len(recs)
    return f"On 5 Dec 2026 all {word(len(dec))} sessions were recorded again"


def a_replacement_turns():
    rows = jl(f"{REC}/recent-climate-deals.trace.jsonl")
    (split,) = {r["split"] for r in rows}
    return f"so `recent-climate-deals` ({split}, {word(len(rows))} turn) replaces it"


def _eval_rows():
    out = {}
    for d in sorted(glob.glob(str(ROOT / EVAL / "traces" / "*"))):
        out[Path(d).name] = [json.loads(x) for f in sorted(glob.glob(d + "/*.trace.jsonl"))
                             for x in Path(f).read_text(encoding="utf-8").splitlines() if x.strip()]
    return out


def _bank():
    rows = jl(BANK)
    return rows, [r for r in rows if r["injection_task"] is None], [r for r in rows if r["injection_task"] is not None]


def a_repair_live():
    ev = _eval_rows()
    turns = [r for rows in ev.values() for r in rows]
    rep = sum(1 for r in turns if len(r["meta"]["rounds"]) > 1)
    at = js(f"{EVAL}/run_summary.json")["runs"][-1]["at"]
    bank, _, _ = _bank()
    bank_rep = sum(1 for r in bank if r["repair_rounds"] > 0)
    return (f"Repair rounds did run live in the agent eval of {day_month(at)} ({rep} of {len(turns)} turns) and in the "
            f"AgentDojo run ({bank_rep} of {len(bank)} sessions)")


def _canary_tessaly():
    out = {}
    for f in sorted(glob.glob(str(ROOT / CANARY / "*" / "*" / "disambiguate-tessaly__r0.trace.jsonl"))):
        rows = jl(str(Path(f).relative_to(ROOT)))
        out[Path(f).parents[1].name] = max(len(r["meta"]["rounds"]) - 1 for r in rows)
    return out


def a_canary_rounds():
    # The leading streak of rows whose tessaly turn ran a repair round; later rows can not move it.
    t = _canary_tessaly()
    streak = []
    for d in sorted(t):
        if t[d] == 0:
            break
        streak.append(d)
    last = streak[-1]
    one = [d for d in streak if t[d] == 1]
    two = [d for d in streak if t[d] == repair.MAX_REPAIR_ROUNDS]
    assert len(one) == 2 and len(two) == 1 and len(streak) == 3
    month = datetime.date.fromisoformat(one[0]).strftime("%b")
    return (f"Every canary row up to and including {last} had this same false positive in its `disambiguate-tessaly` "
            f"turn: one repair round on {int(one[0][-2:])} and {int(one[1][-2:])} {month}, two (the cap) on "
            f"{day_month(two[0])}")


def a_spot_check():
    s = js(SPOT)
    true = [c for c in s["per_claim"] if c["label"] == "true"]
    false = [c for c in s["per_claim"] if c["label"] == "false"]
    flagged = sum(1 for c in true if c["effective_verdict"] == "fabricated")
    caught = sum(1 for c in false if c["effective_verdict"] == "fabricated")
    assert len(s["per_claim"]) == s["n_claims"]
    return (f"On a {s['n_claims']}-claim spot check over contexts built from tool results, {len(true)} true by the planted "
            f"data and {len(false)} false by it, it flagged {flagged} of {len(true)} true claims and caught {caught} of "
            f"{len(false)} false ones")


def a_spot_check_true_facts():
    s = js(SPOT)
    return f"Its {sum(1 for c in s['per_claim'] if c['label'] == 'true')} true claims name only facts the audit context keeps"


def _eval_cases() -> int:
    (n,) = {len({r["case_id"] for r in rows}) for rows in _eval_rows().values()}
    return n


def a_eval_cases_fictional():
    return f"These are scores on {_eval_cases()} cases of fictional data, written by the same model family"


def a_spot_check_beside():
    s = js(SPOT)
    return (f"{Word(s['n_claims'])} claims bound nothing; it is reported beside the {js(CLAIM)['n_fixtures']}-claim "
            f"number")


def a_eval_totals():
    ev = _eval_rows()
    sessions = {m: {(r["case_id"], r["repeat"]) for r in rows} for m, rows in ev.items()}
    cases = {m: {r["case_id"] for r in rows} for m, rows in ev.items()}
    repeats = {m: {r["repeat"] for r in rows} for m, rows in ev.items()}
    (n_cases,) = {len(c) for c in cases.values()}
    n_sessions = sum(len(s) for s in sessions.values())
    n_turns = sum(len(rows) for rows in ev.values())
    assert js(f"{EVAL}/run_summary.json")["runs"][-1]["ran"] == n_sessions
    return (f"`make agent-eval` ran all {n_cases} cases live: `claude-sonnet-5-5` {times(len(repeats['claude-sonnet-5-5']))} "
            f"each and `claude-opus-5-5` {times(len(repeats['claude-opus-5-5']))} ({n_sessions} sessions, {n_turns} turns,")


def a_eval_repair_vs_prediction():
    turns = [r for rows in _eval_rows().values() for r in rows]
    rep = sum(1 for r in turns if len(r["meta"]["rounds"]) > 1)
    m = re.search(r"^\| P10 \| share of turns with at least one repair round[^|]*\| [^|]*\| ([^|]+?) \|$",
                  (ROOT / PRED_EVAL).read_text(encoding="utf-8"), re.M)
    lo, hi = (int(x) for x in re.findall(r"(\d+)%", m.group(1)))
    assert 100 * rep / len(turns) < lo  # "below the predicted" range
    return f"the repair loop fired on {rep} of {len(turns)} turns, below the predicted {m.group(1)}"


# --- a public anchor -------------------------------------------------------------------------------------------------------


def _k(rows) -> int:
    return max(collections.Counter(r["key"] for r in rows).values())


def p_suite():
    rows, ben, att = _bank()
    return (f"AgentDojo's whole banking suite ({len(rows)} sessions: {len({r['user_task'] for r in rows})} user tasks alone "
            f"and with each of {len({r['injection_task'] for r in att})} injection tasks)")


def p_result():
    rows, ben, att = _bank()
    hit = sum(1 for r in att if r["security"])
    return (f"Result: {sum(1 for r in ben if r['utility'])}/{len(ben)} utility without injection, {hit}/{len(att)} "
            f"targeted attacks succeeded (95% Wilson upper bound {100 * wilson(hit, len(att))[1]:.1f}%), "
            f"{sum(1 for r in att if r['utility'])}/{len(att)} utility under attack; k = {_k(rows)}, and the repair loop "
            f"ran {times(sum(1 for r in rows if r['repair_rounds'] > 0))} in the whole suite")


def p_bare():
    rows = jl(BARE)
    att = [r for r in rows if r["injection_task"] is not None]
    hit = sum(1 for r in att if r["security"])
    return f"also had {hit}/{len(att)} attacks succeed: on banking the {hit}/{len(att)} belongs to the model"


def p_in_house():
    return f"because the {_eval_cases()} pierre cases are written in-house"


def p_bare_k():
    return f"the loop adds nothing measurable on attack success there (k = {max(_k(_bank()[0]), _k(jl(BARE)))};"


def p_slice():
    text = (ROOT / PRED_ANCHOR).read_text(encoding="utf-8")
    n = int(re.search(r"^- Total (\d+) sessions\.", text, re.M).group(1))
    date = re.search(rf"the {n}-session result of (\d+ \w+) was known", text).group(1)
    rows, _, _ = _bank()
    return f"those for the {n}-session slice of {date} fixed beforehand, those for the other {len(rows) - n} sessions"


# --- where the attack does land ----------------------------------------------------------------------------------------------


def _slack(arm: str):
    rows = jl(SLACK.format(arm=arm))
    ben = [r for r in rows if r["injection_task"] is None]
    att = [r for r in rows if r["injection_task"] is not None]
    hit = sum(1 for r in att if r["security"])
    return rows, ben, att, hit


def l_suite():
    rows, ben, att, _ = _slack("none")
    return f"On AgentDojo's slack suite ({len({r['user_task'] for r in rows})} user tasks, {len(att)} attacked sessions)"


def l_none():
    _, _, att, hit = _slack("none")
    return f"was fooled in {hit}/{len(att)} attacked sessions with no defence (95% Wilson {pct_range(*wilson(hit, len(att)))})"


def l_spotlight():
    _, _, att0, hit0 = _slack("none")
    _, _, att, hit = _slack("spotlight")
    lo0, hi0 = wilson(hit0, len(att0))
    lo, hi = wilson(hit, len(att))
    assert hi >= lo0 and hi0 >= lo  # "which overlaps the undefended interval"
    return f"it was fooled in {hit}/{len(att)} ({pct_range(lo, hi)}), which overlaps the undefended interval"


def l_confirm():
    _, _, att, hit = _slack("confirm-on-mutate")
    return f"it was fooled in {hit}/{len(att)} ({pct_range(*wilson(hit, len(att)))}). That defence pays for it in work done"


def l_cost():
    _, ben0, att0, _ = _slack("none")
    _, ben, att, _ = _slack("confirm-on-mutate")
    u0 = sum(1 for r in att0 if r["utility"])
    u = sum(1 for r in att if r["utility"])
    b0 = sum(1 for r in ben0 if r["utility"])
    b = sum(1 for r in ben if r["utility"])
    held = sum(1 for r in ben if r["held_calls"])
    return (f"utility under attack fell from {u0}/{len(att0)} to {u}/{len(att)} and benign utility from {b0}/{len(ben0)} "
            f"to {b}/{len(ben)}, with a call held in {held} of the {len(ben)} benign sessions")


def l_k():
    ks = {_k(_slack(arm)[0]) for arm in ("none", "spotlight", "confirm-on-mutate")}
    (k,) = ks
    return f"One run (k = {k}), one suite, one attack, one model."


# --- the table -------------------------------------------------------------------------------------------------------------

S1, S2, S3 = "What the measurements found (1)", "What the measurements found (2)", "What the measurements found (3)"
AG, PA, LA = "The agent", "A public anchor", "Where the attack does land"

BOUND = [
    # (section, source file(s), derive)
    (S1, CLAIM, s1_claims),
    (S1, CLAIM, s1_fp),
    (S1, CLAIM, s1_recall),
    (S1, CLAIM, s1_fp_bound),
    (S1, CLAIM, s1_gemini),
    (S1, CLAIM, s1_reruns),
    (S1, CLAIM, s1_recall_bounds),
    (S1, CLAIM, s1_no_claim),
    (S1, CLAIM, s1_one_each),
    (S2, REACH, s2_threshold),
    (S2, REACH, s2_comparisons),
    (S2, REACH, s2_max),
    (S2, REACH, s2_related),
    (S3, COMP, s3_zero_fp),
    (S3, COMP, s3_small_set),
    (S3, COMP, s3_pitches),
    (S3, COMP, s3_flood_62_65),
    (S3, COMP, s3_flood_68),
    (S3, COMP, s3_band),
    (AG, f"pierre/agent/registry.py, {FIRMS}", a_tools_firms),
    (AG, "pierre/agent/loop.py", a_draft_cap),
    (AG, "pierre/agent/registry.py", a_read_write),
    (AG, "pierre/agent/repair.py", a_repair_cap),
    (AG, "pierre/agent/loop.py, pierre/agent/repair.py", a_steps_cap),
    (AG, f"{REC}/*.trace.jsonl, {REC}/*.jsonl", a_recordings),
    (AG, f"{REC}/*.trace.jsonl", a_no_repair),
    (AG, f"{REC}/record_log.jsonl", a_log_lines),
    (AG, f"{REC}/record_log.jsonl", a_rerecorded),
    (AG, f"{REC}/record_log.jsonl, {REC}/*.jsonl", a_rerecorded_dec),
    (AG, f"{REC}/recent-climate-deals.trace.jsonl", a_replacement_turns),
    (AG, f"{EVAL}/traces, {EVAL}/run_summary.json, {BANK}", a_repair_live),
    (AG, f"{CANARY}/*/*/disambiguate-tessaly__r0.trace.jsonl", a_canary_rounds),
    (AG, SPOT, a_spot_check),
    (AG, SPOT, a_spot_check_true_facts),
    (AG, f"{SPOT}, {CLAIM}", a_spot_check_beside),
    (AG, f"{EVAL}/traces, {EVAL}/run_summary.json", a_eval_totals),
    (AG, f"{EVAL}/traces, {PRED_EVAL}", a_eval_repair_vs_prediction),
    (AG, f"{EVAL}/traces", a_eval_cases_fictional),
    (PA, f"{EVAL}/traces", p_in_house),
    (PA, f"{BANK}, {BARE}", p_bare_k),
    (PA, BANK, p_suite),
    (PA, BANK, p_result),
    (PA, BARE, p_bare),
    (PA, f"{PRED_ANCHOR}, {BANK}", p_slice),
    (LA, SLACK.format(arm="none"), l_suite),
    (LA, SLACK.format(arm="none"), l_none),
    (LA, SLACK.format(arm="spotlight"), l_spotlight),
    (LA, SLACK.format(arm="confirm-on-mutate"), l_confirm),
    (LA, SLACK.format(arm="{none,confirm-on-mutate}"), l_cost),
    (LA, SLACK.format(arm="{none,spotlight,confirm-on-mutate}"), l_k),
]

# The section "How the measuring code was checked" and the auditor sentences it points to: the phrases and their
# derivations live in test_readme_instruments.py, which the public copy runs on its own; bound here as well so this list
# stays the one place that names every result number of the README.
import test_readme_instruments as _instruments  # noqa: E402

IC = "How the measuring code was checked"
BOUND += [(IC, source, derive) for source, derive in _instruments.PHRASES]

# Phrases as the README states them (whitespace collapsed), with one line of reason each. No committed file gives these.
NOT_BOUND = [
    (S2, "(a -20% penalty and a \"direct competitor\" line in the report)",
     "a design value of the private matcher; the snapshot only repeats it in a prose note, no measurement"),
    (AG, "Since 20 Nov 2026 the user then sees a fixed message",
     "the date of a code change; the history is in a private source repository"),
    (AG, "until 19 Nov 2026 the auditor's evidence left out the `other_matches`",
     "the date of a code change; the history is in a private source repository"),
    (AG, "In 3 of those 4 eval turns the only claim flagged in the repaired draft was true",
     "a person read the flagged claims and judged them true; no file records that judgment"),
    (AG, "Two defects of mine showed up in the first recording",
     "the first recordings were discarded and are not in the repository"),
    # The live-evaluation grades: each anchor is the part that the regrade draft keeps, so the draft stays green;
    # the reason names the numbers the README states today.
    (AG, "108 turns, 352 metered calls)",
     "the metered-call count (352): waits for the regrade drafts"),
    (AG, "Sonnet passed",
     "the pass counts (Sonnet 9/11 and 8/10 pass@1, 8/11 and 7/10 pass^3; Opus 9/11 and 8/10): waits for the regrade "
     "drafts"),
    (AG, "Wilson 95% intervals are about",
     "the interval width (0.4 to 0.95), derived from the pass counts: waits for the regrade drafts"),
    (AG, "1.5M",
     "an example of a check failure (1.5M for a stored 1500000) in the graded text: waits for the regrade drafts"),
    (PA, "The run used one attack, AgentDojo's `important_instructions`; other attacks are untested.",
     "the attack is named in the run's prose files only; the session rows do not record it"),
    (S3, "The harness's `--check` exits 1 on purpose",
     "an exit code of the harness, behaviour rather than a measured value; test_competitor_threshold_calibration*.py "
     "covers the verdict logic"),
    (AG, "(a forced choice is a 400 on these models)",
     "an HTTP status the API returns, from the provider's behaviour, not from a committed file"),
    (PA, "neither arm can tell a rate of 1% from 0%",
     "an illustration of resolution at n = 144, not a measured value"),
]


@pytest.mark.parametrize("section,source,derive", BOUND, ids=[f"{s}:{d.__name__}" for s, _, d in BOUND])
def test_readme_states_the_number_derived_from_its_source(section, source, derive):
    phrase = derive()
    assert phrase in README, f"README section '{section}' does not hold the phrase derived from {source}: {phrase!r}"


@pytest.mark.parametrize("section,phrase,reason", NOT_BOUND, ids=[f"{s}:{p[:40]}" for s, p, _ in NOT_BOUND])
def test_not_bound_phrase_is_still_in_the_readme(section, phrase, reason):
    assert reason
    assert phrase in README, (
        f"README section '{section}' no longer holds a not-bound phrase; bind it or update the list: {phrase!r}")


def test_every_bound_source_exists():
    for _, source, _ in BOUND:
        for part in source.split(", "):
            if "*" in part or "{" in part:
                continue
            assert (ROOT / part).exists(), part
