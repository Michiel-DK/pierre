"""Every field a tool result shows the agent is either in the claim auditor's evidence or on a committed list.

The list (``audit_context_left_out.json``, beside this file) names each field the evidence does not carry, with a
reason: ``identifier`` (a slug, an id, a url: not read as a claim) or ``fact`` (something an answer can state). A new
tool field, or a field dropped from the evidence by mistake, turns this red; so does a listed field that the evidence
in fact carries, so the list only shrinks on purpose.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from pierre.agent._audit_coverage import coverage, leaves, occurs
from pierre.agent.backend import DATA_PATH, InMemoryFirmStore
from pierre.agent.registry import REGISTRY, ToolContext, bind_tools
from pierre.agent.tools import ToolDispatcher

LEFT_OUT_PATH = Path(__file__).with_name("audit_context_left_out.json")

# One session per list, in order (the shortlist calls depend on what came before). Together they reach every branch of
# every tool: found and not found, with and without optional arguments, an empty list, a failed write, an error.
SESSIONS = [
    [
        ("lookup_firm", {"firm_name": "Tessaly"}),  # several matches: other_matches is not empty
        ("lookup_firm", {"firm_name": "quillmoor-capital"}),
        ("lookup_firm", {"firm_name": "Nobody Such Fund"}),
        ("compare_firms", {"firm_ids": ["brask-ventures", "gravick-partners", "no-such-firm"], "dimension": "stage"}),
        ("compare_firms", {"firm_ids": ["no-such-firm"]}),
        ("search_portfolio", {"query": "robotics"}),
        ("search_portfolio", {"query": "fintech", "top_k": 3, "firm_category": "Venture Capital"}),
        ("search_portfolio", {"query": "zzzz"}),
        ("search_portfolio", {"query": "fintech", "firm_category": "Hedge Fund"}),
        ("get_portfolio_stats", {}),
        ("get_portfolio_stats", {"firm_ids": ["Brask", "quillmoor-capital"], "top_k": 3}),
        ("get_portfolio_stats", {"firm_ids": ["ferrin-lane-capital"]}),
        ("filter_portfolio_by_year", {"investment_year": 2024}),
        ("filter_portfolio_by_year", {"investment_year": 2023, "firm_ids": ["Quillmoor"], "top_k": 2}),
        ("filter_portfolio_by_year", {"investment_year": 1999}),
        ("find_recent_investments", {}),
        ("find_recent_investments", {"sector": "climate", "stage": "Seed", "months": 12}),
        ("find_recent_investments", {"sector": "climate fintech"}),  # no direct hit: the per-word fallback
        ("find_recent_investments", {"sector": "knitting"}),
        ("check_raise_fit", {"stage": "Seed", "sector": "fintech", "geography": "UK"}),
        ("check_raise_fit", {"stage": "Seed", "sector": "fintech", "geography": "UK", "amount_min": 1000000, "amount_max": 2000000}),
        ("check_raise_fit", {"stage": "Series A", "sector": "fintech", "geography": "UK", "amount_min": 100000}),
        ("check_raise_fit", {"stage": "Seed", "sector": "fintech", "geography": "UK", "amount_max": 90000000}),
        ("check_raise_fit", {"stage": "Seed", "sector": "fintech", "geography": "Atlantis"}),
        ("list_shortlist", {}),
        ("add_to_shortlist", {"firm_slug": "quillmoor-capital"}),
        ("add_to_shortlist", {"firm_slug": "Brask", "notes": "warm intro via Lisbon office"}),
        ("add_to_shortlist", {"firm_slug": "Nobody Such Fund"}),
        ("add_to_shortlist", {"firm_slug": " "}),
        ("list_shortlist", {}),
        ("remove_from_shortlist", {"firm_slug": "quillmoor-capital"}),
        ("remove_from_shortlist", {"firm_slug": "quillmoor-capital"}),
        ("remove_from_shortlist", {"firm_slug": ""}),
        ("create_saved_list", {"name": "Seed fintech", "firm_slugs": ["quillmoor-capital", "Brask"]}),
        ("create_saved_list", {"name": "Bad", "firm_slugs": ["Nobody Such Fund"]}),
        ("create_saved_list", {"name": " ", "firm_slugs": ["brask-ventures"]}),
        ("create_saved_list", {"name": "Empty", "firm_slugs": []}),
    ],
]

# The fictional store has no fund sizes and no firm without a cheque range, so those branches run on a copy with one
# firm changed (and a known value for each, so a dropped value cannot hide behind an empty one).
_FUND = {"latest_fund_size": 61000000, "latest_fund_date": "2025-03-14", "fund_size_label": "Fund III", "fund_size_source": "press release"}
VARIANT_SESSIONS = [
    [
        ("compare_firms", {"firm_ids": ["brumeval-capital"]}),
        ("lookup_firm", {"firm_name": "brumeval-capital"}),
        ("check_raise_fit", {"stage": "Seed", "sector": "fintech", "geography": "UK", "amount_min": 1000000}),
    ],
]


def _variant_store(tmp_path: Path) -> InMemoryFirmStore:
    raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    for firm in raw["firms"]:
        if firm["firm_id"] == "brumeval-capital":
            firm.update(_FUND, check_size_minimum=None, check_size_maximum=None, geographies=["UK", "Portugal"])
    path = tmp_path / "firms.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return InMemoryFirmStore(path)


def _run(store: InMemoryFirmStore, session):
    dispatcher = ToolDispatcher(bind_tools(ToolContext(store)))
    return [({"tool": tool, "args": args}, dispatcher.execute(tool, args)) for tool, args in session]


def inventory(tmp_path: Path):
    turns = []
    for session in SESSIONS:
        turns += _run(InMemoryFirmStore(), session)
    for session in VARIANT_SESSIONS:
        turns += _run(_variant_store(tmp_path), session)
    return turns


def _left_out():
    return json.loads(LEFT_OUT_PATH.read_text(encoding="utf-8"))["fields"]


@pytest.fixture(scope="module")
def fields(tmp_path_factory):
    return coverage(inventory(tmp_path_factory.mktemp("store")))


def test_the_inventory_calls_every_tool():
    called = {tool for session in SESSIONS + VARIANT_SESSIONS for tool, _ in session}
    assert called == {spec.name for spec in REGISTRY}


def test_every_field_of_the_inventory_has_a_value_somewhere(fields):
    # A field seen only empty cannot be compared: give the inventory an input where it has a value.
    containers = {f for f in fields if any(g != f and g.startswith(f) for g in fields)}  # an empty list or dict
    never = sorted(f for f, row in fields.items() if row["carried"] + row["missed"] == 0 and f not in containers)
    assert never == []


def test_every_field_is_carried_or_listed(fields):
    listed = _left_out()
    unlisted = sorted(f for f, row in fields.items() if row["missed"] and f not in listed)
    assert unlisted == [], f"shown to the agent, not in the auditor's evidence, not on {LEFT_OUT_PATH.name}"


def test_a_listed_field_is_not_carried(fields):
    listed = _left_out()
    carried = sorted(f for f in listed if f in fields and not fields[f]["missed"])
    assert carried == [], f"carried by the evidence: take them off {LEFT_OUT_PATH.name}"


def test_every_listed_field_exists(fields):
    assert sorted(set(_left_out()) - set(fields)) == []


def test_every_listed_field_has_a_reason():
    for field, entry in _left_out().items():
        assert entry["reason"] in ("identifier", "fact"), field
        assert entry["why"].strip(), field


def test_values_are_compared_as_tokens_not_substrings():
    assert occurs(2023, ["[Quillmoor Capital, 2023] Usage-based billing"])
    assert not occurs(3, ["[Quillmoor Capital, 2023] Usage-based billing"])
    assert not occurs(0.5, ["similarity 0.55"]) and not occurs(5, ["EUR 5.5M"]) and not occurs(0.5, ["10.5"])
    assert occurs("Seed", ["stage Seed; sectors fintech"]) and not occurs("Seed", ["Seedling"])
    assert not occurs(True, ["True"]) and not occurs(None, ["None"])


def test_the_leaves_name_the_branch_and_skip_the_branch_flags():
    assert dict(leaves("lookup_firm", {"found": False, "firm_name": "X", "message": "m"})) == {
        "lookup_firm[not_found].firm_name": "X", "lookup_firm[not_found].message": "m",
    }
    assert list(leaves("t", {"error": "e"})) == [("t[error].error", "e")]
    got = list(leaves("find_recent_investments", {"by_firm": {"Brask Ventures": [{"title": "t"}]}}))
    assert got == [("find_recent_investments.by_firm.<key>", "Brask Ventures"), ("find_recent_investments.by_firm.*[].title", "t")]


RECORDINGS = Path(__file__).resolve().parents[1] / "fixtures" / "agent_recordings"


def test_a_recorded_session_that_returns_the_fields_added_without_new_recordings_was_recorded_after_them():
    # A not-found lookup and search_portfolio's similarity reached the evidence on 4 Dec 2026 without moving a recorded
    # request hash, because no recording returned them then. A recording that returns them must be made with them in its
    # requests: on or after the re-record of 5 Dec 2026 (test_agent_recordings checks every request hash).
    for path in sorted(RECORDINGS.glob("*.trace.jsonl")):
        header = json.loads((RECORDINGS / path.name.replace(".trace.jsonl", ".jsonl")).read_text(encoding="utf-8").splitlines()[0])
        for line in path.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            for call, result in zip(record["tool_calls"], record["tool_results"]):
                returns = call["tool"] == "search_portfolio" or (
                    call["tool"] == "lookup_firm" and isinstance(result, dict) and result.get("found") is False
                )
                assert not returns or header["recorded_on"] >= "2026-12-05", path.name


def test_a_lookup_that_found_nothing_reaches_the_auditor():
    from pierre.agent._audit_context import audit_context_from_turn

    calls = [{"tool": "lookup_firm", "args": {"firm_name": "Nobody Such Fund"}}]
    results = _run(InMemoryFirmStore(), [("lookup_firm", calls[0]["args"])])
    ctx = audit_context_from_turn(calls, [results[0][1]])
    assert ctx["tool_errors"] == ['lookup_firm({"firm_name": "Nobody Such Fund"}): No firm named \'Nobody Such Fund\' found in the database.']


def test_the_auditor_sees_each_search_hit_with_its_similarity():
    from pierre.agent._audit_context import audit_context_from_turn

    turns = _run(InMemoryFirmStore(), [("search_portfolio", {"query": "robotics warehouse", "top_k": 2})])
    ctx = audit_context_from_turn([turns[0][0]], [turns[0][1]])
    sims = [c["similarity"] for c in turns[0][1]["companies"]]
    assert [c["description"].split("] ")[0] for c in ctx["portfolio_companies"]] == [
        f"[{c['vc_firm']}, {c['investment_date']}; similarity {s}" for c, s in zip(turns[0][1]["companies"], sims)
    ]
