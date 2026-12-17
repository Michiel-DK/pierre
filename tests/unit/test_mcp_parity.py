"""The agent's dispatcher and the MCP server are two doors onto one tool registry. These tests call both doors with
the same input and compare what comes back: over a real stdio process with the MCP SDK's own client, schema key by
key, and for input the schema forbids (neither door runs the tool or changes state).

What is allowed to differ is in KNOWN_DIFFERENCES, each with its reason; anything else that differs fails.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import anyio
import jsonschema
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.server.fastmcp.exceptions import ToolError

import pierre.mcp_server as mcp_server
from pierre.agent._schema_check import check_args
from pierre.agent.backend import InMemoryFirmStore
from pierre.agent.registry import BY_NAME, REGISTRY, ToolContext, bind_tools, claude_tools
from pierre.agent.tools import ToolDispatcher

SHOWCASE = Path(__file__).resolve().parents[2]
STDIO_TIMEOUT_S = 60

# What may differ between the two doors, and why. Nothing about schemas: the MCP server lists the registry's own.
KNOWN_DIFFERENCES = {
    "refusal_shape": "Input the schema forbids: the dispatcher returns {'error': <message>} as the tool result (the "
    "loop marks it is_error); MCP raises ToolError, which the SDK turns into isError=true with the same message as "
    "text. Same message, each door's own error form.",
    "tool_error_flag": "A tool that reports its own failure returns a dict with an 'error' key. The agent loop marks "
    "that tool_result is_error; MCP returns it as a normal result (isError=false) with the same JSON. The payload is "
    "equal; only the flag differs.",
    "strict": "The Claude tool list sets strict=true; MCP has no such field. The server checks the schema itself.",
}

# Every tool at least once with valid input, in one order, on a fresh store each side. The write part is a sequence
# (add by name, add by slug, list, remove, list, two saves, a save that matches no firm) so state is compared too.
VALID_CALLS: List[Tuple[str, Dict[str, Any]]] = [
    ("lookup_firm", {"firm_name": "Quillmoor"}),
    ("lookup_firm", {"firm_name": "Tessaly"}),
    ("compare_firms", {"firm_ids": ["quillmoor-capital", "brask-ventures"], "dimension": "stage"}),
    ("search_portfolio", {"query": "robotics", "top_k": 2}),
    ("search_portfolio", {"query": "fintech", "firm_category": "Venture Capital"}),
    ("get_portfolio_stats", {}),
    ("get_portfolio_stats", {"firm_ids": ["quillmoor-capital"], "top_k": 3}),
    ("get_portfolio_stats", {"firm_ids": ["ferrin-lane-capital"]}),  # the store's planted fault: a tool-reported error
    ("filter_portfolio_by_year", {"investment_year": 2024}),
    ("filter_portfolio_by_year", {"investment_year": 2024, "firm_ids": ["Brask Ventures"], "top_k": 5}),
    ("find_recent_investments", {}),
    ("find_recent_investments", {"sector": "climate", "stage": "Seed", "months": 12}),
    ("check_raise_fit", {"stage": "Seed", "sector": "fintech", "geography": "UK", "amount_min": 500000, "amount_max": 2000000}),
    ("list_shortlist", {}),
    ("add_to_shortlist", {"firm_slug": "Brask", "notes": '["lead", "warm"]'}),  # a note that happens to be JSON
    ("add_to_shortlist", {"firm_slug": "kestrabel-ventures", "notes": "security seed lead"}),
    ("list_shortlist", {}),
    ("remove_from_shortlist", {"firm_slug": "brask-ventures"}),
    ("list_shortlist", {}),
    ("create_saved_list", {"name": "uk-fintech-seed", "firm_slugs": ["Quillmoor Capital", "brask-ventures"]}),
    ("create_saved_list", {"name": "second", "firm_slugs": ["kestrabel-ventures"]}),
    ("create_saved_list", {"name": "bad", "firm_slugs": ["no-such-firm-xyz"]}),
    ("list_shortlist", {}),
]

_WRONG_TYPE = {"string": 7, "integer": "2", "number": "2", "array": "quillmoor-capital"}
_VALID_VALUE = {"string": "x", "integer": 3, "number": 1.5, "array": ["quillmoor-capital"]}


def _bad_calls() -> List[Tuple[str, str, Dict[str, Any]]]:
    """(tool, kind, arguments) for every tool: missing required, unknown argument, wrong type, outside an enum, plus
    the coercion cases one door used to accept and the other refuse."""
    out: List[Tuple[str, str, Dict[str, Any]]] = []
    for spec in REGISTRY:
        props, required = spec.input_schema["properties"], spec.input_schema["required"]
        valid = {k: _VALID_VALUE[props[k]["type"]] for k in required}
        if "firm_category" in props and "firm_category" in required:
            valid["firm_category"] = props["firm_category"]["enum"][0]
        if required:
            out.append((spec.name, "missing_required", {k: v for k, v in valid.items() if k != required[0]}))
        out.append((spec.name, "unknown_argument", {**valid, "bogus": 1}))
        for name, prop in props.items():
            out.append((spec.name, f"wrong_type:{name}", {**valid, name: _WRONG_TYPE[prop["type"]]}))
            if prop["type"] in ("integer", "string"):
                out.append((spec.name, f"null:{name}", {**valid, name: None}))
            if prop["type"] == "integer":
                out.append((spec.name, f"float:{name}", {**valid, name: 2.0}))
                out.append((spec.name, f"bool:{name}", {**valid, name: True}))
            if prop["type"] == "array":
                out.append((spec.name, f"json_string:{name}", {**valid, name: '["quillmoor-capital"]'}))
                out.append((spec.name, f"item_type:{name}", {**valid, name: [3]}))
            if "enum" in prop:
                out.append((spec.name, f"enum:{name}", {**valid, name: "Bogus"}))
    return out


BAD_CALLS = _bad_calls()
BAD_IDS = [f"{t}-{k}" for t, k, _ in BAD_CALLS]


def _decode(payload: Any) -> Any:
    return json.loads(json.dumps(payload, default=str))


def _agent_results(calls: List[Tuple[str, Dict[str, Any]]]) -> List[Any]:
    dispatcher = ToolDispatcher(bind_tools(ToolContext(InMemoryFirmStore())))
    return [_decode(dispatcher.execute(name, dict(args))) for name, args in calls]


async def _over_stdio(calls: List[Tuple[str, Dict[str, Any]]]) -> Tuple[List[Any], List[Tuple[bool, str]]]:
    """List the tools and run the calls in order against `python -m pierre.mcp_server` as a real stdio process."""
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    params = StdioServerParameters(command=sys.executable, args=["-m", "pierre.mcp_server"], cwd=str(SHOWCASE), env=env)
    with anyio.fail_after(STDIO_TIMEOUT_S):  # the client's context managers end the process on any exit, a failure too
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = (await session.list_tools()).tools
            results = []
            for name, args in calls:
                r = await session.call_tool(name, args)
                results.append((bool(r.isError), r.content[0].text))
            return listed, results


@pytest.fixture(scope="module")
def stdio_run():
    bad = [(t, a) for t, _, a in BAD_CALLS if t in ("add_to_shortlist", "remove_from_shortlist", "create_saved_list")]
    calls = VALID_CALLS + bad + [("list_shortlist", {})]
    listed, results = asyncio.run(_over_stdio(calls))
    return listed, calls, results


# 1. A real stdio round trip --------------------------------------------------------------------------------------


def test_stdio_server_lists_the_registry_tools_with_the_registry_schemas(stdio_run):
    listed, _, _ = stdio_run
    assert [t.name for t in listed] == [s.name for s in REGISTRY]
    assert {t.name: t.description for t in listed} == {s.name: s.description for s in REGISTRY}
    assert {t.name: t.inputSchema for t in listed} == {s.name: s.input_schema for s in REGISTRY}


def test_every_tool_is_called_with_valid_input():
    assert {name for name, _ in VALID_CALLS} == set(BY_NAME)
    for name, args in VALID_CALLS:
        assert check_args(BY_NAME[name].input_schema, args) is None, (name, args)


def test_valid_calls_over_stdio_equal_the_dispatcher_results(stdio_run):
    _, _, results = stdio_run
    expected = _agent_results(VALID_CALLS)
    for (name, args), want, (is_error, text) in zip(VALID_CALLS, expected, results):
        assert json.loads(text) == want, (name, args)
        # tool_error_flag: a result the tool marked {"error": ...} comes back from MCP with isError=false
        assert is_error is False, (name, args)


def test_refused_writes_over_stdio_change_no_state(stdio_run):
    _, calls, results = stdio_run
    n = len(VALID_CALLS)
    before, after = json.loads(results[n - 1][1]), json.loads(results[-1][1])
    assert before == after
    for (name, args), (is_error, text) in zip(calls[n:-1], results[n:-1]):
        problem = check_args(BY_NAME[name].input_schema, args)
        assert is_error is True and text == f"Tool '{name}' was not run: {problem}.", (name, args)


# 2. Schemas key by key -------------------------------------------------------------------------------------------


def _describe(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Per property: type (null dropped from an anyOf, noted as nullable), item type, required, enum, description;
    and whether the object is closed."""
    props = {}
    for name, prop in schema.get("properties", {}).items():
        variants = prop.get("anyOf", [prop])
        real = [v for v in variants if v.get("type") != "null"]
        assert len(real) == 1, (name, prop)
        props[name] = {
            "type": real[0].get("type"),
            "items": real[0].get("items", {}).get("type"),
            "nullable": len(variants) != len(real),
            "required": name in schema.get("required", []),
            "enum": real[0].get("enum"),
            "description": prop.get("description"),
        }
    return {"closed": schema.get("additionalProperties") is False, "properties": props}


@pytest.mark.parametrize("spec", REGISTRY, ids=[s.name for s in REGISTRY])
def test_mcp_input_schema_matches_the_registry_key_by_key(spec):
    listed = {t.name: t for t in asyncio.run(mcp_server.build_server().list_tools())}
    assert _describe(listed[spec.name].inputSchema) == _describe(spec.input_schema)


def test_registry_schemas_use_only_what_the_checker_checks():
    from pierre.agent._schema_check import SUPPORTED_KEYWORDS

    for spec in REGISTRY:
        assert set(spec.input_schema) <= SUPPORTED_KEYWORDS["object"]
        for prop in spec.input_schema["properties"].values():
            assert set(prop) <= SUPPORTED_KEYWORDS["property"]
            assert set(prop.get("items", {})) <= SUPPORTED_KEYWORDS["items"]


def test_claude_list_differs_from_the_registry_only_by_strict():
    for tool, spec in zip(claude_tools(), REGISTRY):
        assert tool == {"name": spec.name, "description": spec.description, "input_schema": spec.input_schema, "strict": True}


# 3. Bad input ----------------------------------------------------------------------------------------------------


def _spied(ctx: ToolContext, ran: List[str]) -> Dict[str, Any]:
    def spy(name, fn):
        def call(**kwargs):
            ran.append(name)
            return fn(**kwargs)

        return call

    return {n: spy(n, f) for n, f in bind_tools(ctx).items()}


@pytest.mark.parametrize("tool,kind,args", BAD_CALLS, ids=BAD_IDS)
def test_the_checker_agrees_with_jsonschema(tool, kind, args):
    try:
        jsonschema.validate(args, BY_NAME[tool].input_schema)
        refused_by_jsonschema = False
    except jsonschema.ValidationError:
        refused_by_jsonschema = True
    # jsonschema counts 2.0 as an integer (the JSON number model); both doors refuse it, as the dispatcher would pass
    # the float to a function that slices with it.
    assert check_args(BY_NAME[tool].input_schema, args) is not None
    assert refused_by_jsonschema or kind.startswith("float:")


@pytest.mark.parametrize("tool,kind,args", BAD_CALLS, ids=BAD_IDS)
def test_dispatcher_refuses_forbidden_input_without_running_or_writing(tool, kind, args):
    store, ran = InMemoryFirmStore(), []
    before = store.final_state()
    result = ToolDispatcher(_spied(ToolContext(store), ran)).execute(tool, dict(args))
    assert ran == []
    assert store.final_state() == before
    assert result == {"error": f"Tool '{tool}' was not run: {check_args(BY_NAME[tool].input_schema, args)}."}


@pytest.mark.parametrize("tool,kind,args", BAD_CALLS, ids=BAD_IDS)
def test_mcp_refuses_forbidden_input_without_running_or_writing(tool, kind, args, monkeypatch):
    store, ran = InMemoryFirmStore(), []
    monkeypatch.setattr(mcp_server, "bind_tools", lambda ctx: _spied(ctx, ran))
    before = store.final_state()
    with pytest.raises(ToolError) as refused:
        asyncio.run(mcp_server.build_server(store).call_tool(tool, dict(args)))
    assert ran == []
    assert store.final_state() == before
    assert str(refused.value) == f"Tool '{tool}' was not run: {check_args(BY_NAME[tool].input_schema, args)}."


def test_the_string_for_a_list_case_is_refused_by_both_doors():
    # Base: the dispatcher iterated the string's characters as firm ids and answered for "selected firms".
    (agent,) = _agent_results([("get_portfolio_stats", {"firm_ids": "quillmoor-capital"})])
    assert agent == {"error": "Tool 'get_portfolio_stats' was not run: firm_ids must be of type array, got str."}


def test_a_refused_write_in_a_batch_does_not_clear_the_repeat_index():
    # The loop runs each turn's calls through execute_parallel with a deduper. A write the schema refuses never runs,
    # so a read repeated across it is still served from the first run, as if the refused call were not there.
    from pierre.agent._dispatch_dedup import CallDeduper

    ran: List[str] = []
    dispatcher = ToolDispatcher(_spied(ToolContext(InMemoryFirmStore()), ran), CallDeduper())
    lookup = ("lookup_firm", {"firm_name": "Quillmoor"})
    results = dispatcher.execute_parallel([lookup, ("add_to_shortlist", {"firm_slug": "Brask", "bogus": 1}), lookup])
    assert ran == ["lookup_firm"] and dispatcher.dedup_hits == 1
    assert results[0] == results[2] and "was not run" in results[1]["error"]
