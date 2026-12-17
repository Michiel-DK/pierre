"""Check one tool call's arguments against the tool's own input schema, before anything runs. Stdlib only.

Covers exactly the JSON Schema subset the registry uses (an object of string, integer, number or array-of-string
properties, ``required``, ``enum``, ``additionalProperties: false``); ``SUPPORTED_KEYWORDS`` names it, and a test holds
every registry schema to it, so a keyword this module does not check cannot slip in unchecked.
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

SUPPORTED_KEYWORDS = {
    "object": frozenset({"type", "properties", "required", "additionalProperties"}),
    "property": frozenset({"type", "items", "enum", "description"}),
    "items": frozenset({"type"}),
}


def _type_ok(expected: str, value: Any) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "boolean":
        return isinstance(value, bool)
    raise ValueError(f"unsupported schema type {expected!r}")


def check_args(schema: Mapping[str, Any], args: Any) -> Optional[str]:
    """None when ``args`` fits ``schema``; otherwise one sentence saying the first thing that does not fit."""
    if not isinstance(args, dict):
        return f"arguments must be an object, got {type(args).__name__}"
    props: Dict[str, Any] = schema.get("properties", {})
    if schema.get("additionalProperties") is False:
        unknown = sorted(k for k in args if k not in props)
        if unknown:
            return f"unknown argument(s) {unknown}; accepted: {sorted(props)}"
    missing = [k for k in schema.get("required", []) if k not in args]
    if missing:
        return f"missing required argument(s) {missing}"
    for name, value in args.items():
        prop = props.get(name)
        if prop is None:
            continue
        if not _type_ok(prop["type"], value):
            return f"{name} must be of type {prop['type']}, got {type(value).__name__}"
        if prop["type"] == "array" and "items" in prop:
            item_type = prop["items"]["type"]
            for i, item in enumerate(value):
                if not _type_ok(item_type, item):
                    return f"{name}[{i}] must be of type {item_type}, got {type(item).__name__}"
        if "enum" in prop and value not in prop["enum"]:
            return f"{name}={value!r} is not one of {list(prop['enum'])}"
    return None


def refusal(tool_name: str, problem: str) -> str:
    """The one message both doors give for input the schema forbids."""
    return f"Tool '{tool_name}' was not run: {problem}."
