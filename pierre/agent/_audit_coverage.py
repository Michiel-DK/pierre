"""Which values a tool result shows the agent that the claim auditor's evidence does not carry. No model call.

The evidence is what the auditor is sent: ``_summarize_context_for_prompt(audit_context_from_turn(calls, results))``.
A field is named by tool, result branch and path, e.g. ``lookup_firm.category`` or ``lookup_firm[not_found].message``.
A value is carried when it occurs in a string or number of the evidence as a whole token: values are compared, not
substrings, so ``3`` is not found inside ``2023`` and ``0.5`` is not found inside ``0.55``.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterator, List, Sequence, Tuple

from pierre.agent._audit_context import audit_context_from_turn
from pierre.agents._claim_auditor import _summarize_context_for_prompt

# A dict under these paths is keyed by data (a firm name), not by field names.
_DATA_KEYED = {"find_recent_investments.by_firm"}
# The flags that pick the branch. Their value is the branch name, so they are not compared as values.
_BRANCH_FLAGS = {"found", "success"}


def branch(result: Any) -> str:
    """The result's branch, as part of a field name: the same key means different things in different branches."""
    if not isinstance(result, dict):
        return "[other]"
    if "error" in result:
        return "[error]"
    if result.get("found") is False:
        return "[not_found]"
    if result.get("success") is False:
        return "[failed]"
    return ""


def leaves(tool: str, result: Any) -> Iterator[Tuple[str, Any]]:
    """(field, value) for every scalar a result shows the agent, and (field, None) for an empty list or dict."""
    root = tool + branch(result)

    def walk(path: str, node: Any) -> Iterator[Tuple[str, Any]]:
        if isinstance(node, dict):
            if not node:
                yield path, None
            data_keyed = path.replace(root, tool, 1) in _DATA_KEYED
            for k in sorted(node):
                sub = f"{path}.*" if data_keyed else f"{path}.{k}"
                if data_keyed:
                    yield f"{path}.<key>", k
                yield from walk(sub, node[k])
        elif isinstance(node, list):
            if not node:
                yield f"{path}[]", None
            for item in node:
                yield from walk(f"{path}[]", item)
        else:
            yield path, node

    if isinstance(result, dict):
        for k in sorted(result):
            if k in _BRANCH_FLAGS and isinstance(result[k], bool):
                continue
            yield from walk(f"{root}.{k}", result[k])


def evidence(calls: Sequence[Dict[str, Any]], results: Sequence[Any]) -> Dict[str, Any]:
    return _summarize_context_for_prompt(audit_context_from_turn(list(calls), list(results)))


def evidence_texts(ev: Any) -> List[str]:
    """Every string and number of the evidence, as text (its keys are names, not values: left out)."""
    out: List[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
        elif node is not None and not isinstance(node, bool):
            out.append(str(node))

    walk(ev)
    return out


def value_text(value: Any) -> str | None:
    """The text a value is looked for as; None for a value that is not compared (empty, None, a boolean)."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def occurs(value: Any, texts: Sequence[str]) -> bool:
    """Whether the value occurs as a whole token in one of the texts (case-insensitive)."""
    needle = value_text(value)
    if needle is None:
        return False
    pattern = re.compile(r"(?<![A-Za-z0-9.])" + re.escape(needle) + r"(?![A-Za-z0-9])(?!\.[0-9])", re.IGNORECASE)
    return any(t == needle or pattern.search(t) for t in texts)


def comparable(value: Any) -> bool:
    return value_text(value) is not None


def json_text(ev: Any) -> str:
    return json.dumps(ev, sort_keys=True, ensure_ascii=False)


def _locations(tool: str, result: Any) -> List[Tuple[str, Tuple[Any, ...], Any]]:
    """(field, location, value) for every scalar leaf; a location is the key/index path, ("<key>", k) for a data key."""
    out: List[Tuple[str, Tuple[Any, ...], Any]] = []
    root = tool + branch(result)

    def walk(field: str, loc: Tuple[Any, ...], node: Any) -> None:
        if isinstance(node, dict):
            data_keyed = field.replace(root, tool, 1) in _DATA_KEYED
            for k in sorted(node):
                if data_keyed:
                    out.append((f"{field}.<key>", loc + (("<key>", k),), k))
                walk(f"{field}.*" if data_keyed else f"{field}.{k}", loc + (k,), node[k])
        elif isinstance(node, list):
            for i, item in enumerate(node):
                walk(f"{field}[]", loc + (i,), item)
        else:
            out.append((field, loc, node))

    if isinstance(result, dict):
        for k in sorted(result):
            if not (k in _BRANCH_FLAGS and isinstance(result[k], bool)):
                walk(f"{root}.{k}", (k,), result[k])
    return out


def _set(node: Any, loc: Tuple[Any, ...], value: Any) -> None:
    *head, last = loc
    for step in head:
        node = node[step[1]] if isinstance(step, tuple) else node[step]
    if isinstance(last, tuple):  # a data key: rename it, keep its value
        node[value] = node.pop(last[1])
    else:
        node[last] = value


def _name(field: str) -> str:
    last = re.split(r"[.\[\]*]+", field.rstrip("[]"))[-1]
    return "firm_name" if last == "<key>" else last


def coverage(turns: Sequence[Tuple[Dict[str, Any], Any]]) -> Dict[str, Dict[str, int]]:
    """Per field over single-call turns: how many of its values the evidence of that call carries and misses.

    Each value is traced, not matched: it is replaced by a marker (in every leaf of the same name that holds the same
    value, so two views of one row count as one, and in an argument of that name), the evidence is built again, and the value is carried when the
    marker is in it. A value that only happens to occur elsewhere in the evidence (a focus area inside a description)
    is not counted as carried.
    """
    out: Dict[str, Dict[str, int]] = {}
    marker = 0
    for call, result in turns:
        locs = _locations(call["tool"], result)
        for field, value in leaves(call["tool"], result):
            out.setdefault(field, {"carried": 0, "missed": 0, "empty": 0})
            if value is None or value == "":
                out[field]["empty"] += 1
        for field, loc, value in locs:
            if not comparable(value):
                if not (value is None or value == ""):
                    out[field]["missed"] += 1
                continue
            marker += 1
            mark: Any = f"zqx-{marker}-mark"
            if isinstance(value, (int, float)):
                mark = type(value)(900_000_001 + 2 * marker)
            copy = json.loads(json.dumps(result))
            for other_field, other_loc, other_value in locs:
                if other_value == value and type(other_value) is type(value) and _name(other_field) == _name(field):
                    _set(copy, other_loc, mark)
            # The same value in an argument of the call (the name a lookup echoes back) is marked too.
            args = {k: (mark if v == value and type(v) is type(value) and k == _name(field) else v) for k, v in (call.get("args") or {}).items()}
            texts = evidence_texts(evidence([{**call, "args": args}], [copy]))
            out[field]["carried" if occurs(mark, texts) else "missed"] += 1
    return out
