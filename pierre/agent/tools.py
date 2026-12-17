"""Showcase tool bodies and the dispatcher that runs them, over a firm store (see backend.py)."""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from pierre.agent import _formatters as F
from pierre.agent import obs, timeouts
from pierre.agent._schema_check import check_args, refusal
from pierre.agent._dispatch_dedup import CallDeduper, canonicalise_args
from pierre.agent.backend import AS_OF

logger = logging.getLogger(__name__)

KNOWN_FIRM_CATEGORIES: tuple[str, ...] = (
    "Venture Capital",
    "Accelerator",
    "Family Office",
)


def require_known_category_or_none(field: str, value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(
            f"{field} must be a string or None, got {type(value).__name__}."
        )
    if value not in KNOWN_FIRM_CATEGORIES:
        raise ValueError(
            f"{field}={value!r} is not a known firm category. Accepted "
            f"values: {list(KNOWN_FIRM_CATEGORIES)}. Omit {field} to search "
            f"across all categories."
        )
    return value


def resolve_firm_slug(
    store,
    firm_name_or_slug: str,
    firm_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    if firm_profiles and firm_name_or_slug in firm_profiles:
        return firm_profiles[firm_name_or_slug]
    profile = store.get_firm_by_slug(firm_name_or_slug)
    if profile:
        return profile
    matches = store.search_firm_by_name(firm_name_or_slug, limit=1)
    if matches:
        return store.get_firm_by_slug(matches[0]["firm_id"])
    return None


def resolve_firm_for_shortlist(
    store, slug: str, firm_profiles: Optional[Dict[str, Dict[str, Any]]] = None
) -> Optional[Dict[str, Any]]:
    profile = resolve_firm_slug(store, slug, firm_profiles)
    if not profile:
        return None
    return {
        "firm_slug": profile.get("firm_id") or profile.get("firm_slug"),
        "firm_name": profile.get("firm_name"),
    }


def compare_firms(
    store,
    firm_ids: List[str],
    firm_profiles: Dict[str, Dict[str, Any]],
    dimension: Optional[str] = None,
) -> Dict[str, Any]:
    def _resolver(fid: str) -> Optional[Dict[str, Any]]:
        return firm_profiles.get(fid) or store.get_firm_by_slug(fid)

    return F.format_compare_firms(firm_ids, _resolver, dimension)


def search_portfolio(
    store,
    query: str,
    top_k: int = 10,
    firm_category: Optional[str] = None,
) -> Dict[str, Any]:
    firm_category = require_known_category_or_none("firm_category", firm_category)
    results = store.search_portfolio_companies(
        query=query, n_results=top_k, firm_category=firm_category
    )
    return F.format_search_all_portfolio(results)


def lookup_firm(store, firm_name: str) -> Dict[str, Any]:
    matches = store.search_firm_by_name(firm_name, limit=3)
    if not matches:
        return F.format_lookup_firm_not_found(firm_name)
    firm = matches[0]
    firm_id = firm.get("firm_id")
    portfolio_count = store.get_portfolio_count(firm_id) if firm_id else 0
    return F.format_lookup_firm_found(matches, portfolio_count)


def get_portfolio_stats(
    store,
    firm_profiles: Dict[str, Dict[str, Any]],
    firm_ids: Optional[List[str]] = None,
    top_k: int = 20,
) -> Dict[str, Any]:
    resolved: List[str] = []
    for fid in (firm_ids or []):
        if fid in firm_profiles:
            resolved.append(fid)
        else:
            matches = store.search_firm_by_name(fid, limit=1)
            resolved.append(matches[0]["firm_id"] if matches else fid)
    slugs = resolved if resolved else None
    return store.get_portfolio_stats(firm_slugs=slugs, top_k=top_k)


def filter_portfolio_by_year(
    store,
    firm_profiles: Dict[str, Dict[str, Any]],
    investment_year: int,
    firm_ids: Optional[List[str]] = None,
    top_k: int = 50,
) -> Dict[str, Any]:
    slugs: List[str] = []
    for fid in (firm_ids or []):
        if fid in firm_profiles:
            slugs.append(fid)
        else:
            matches = store.search_firm_by_name(fid, limit=1)
            slugs.append(matches[0]["firm_id"] if matches else fid)
    result = store.get_portfolio_by_year(
        investment_year=investment_year,
        firm_slugs=slugs or None,
        top_k=top_k,
    )
    return {**result, "as_of": AS_OF}


def check_raise_fit(
    store,
    stage: str,
    sector: str,
    geography: str,
    amount_min: Optional[int] = None,
    amount_max: Optional[int] = None,
) -> Dict[str, Any]:
    results = store.search_firms(
        query=sector,
        n_results=20,
        stages=[stage],
        sectors=[sector],
        geography=[geography],
    )
    return F.format_check_raise_fit(results, amount_min=amount_min, amount_max=amount_max)


def find_recent_investments(
    store,
    sector: Optional[str] = None,
    stage: Optional[str] = None,
    months: int = 6,
) -> Dict[str, Any]:
    articles = store.get_recent_investment_news(
        sector=sector, stage=stage, months=months, limit=20,
    )
    if not articles and sector:
        terms = [t.strip() for t in re.split(r"[\s+/&,]+", sector) if t.strip() and len(t.strip()) > 2]
        if len(terms) > 1:
            seen_ids: set = set()
            merged_articles: list = []
            for term in terms:
                for a in store.get_recent_investment_news(
                    sector=term, stage=stage, months=months, limit=20,
                ):
                    key = (a.get("firm_slug"), a.get("title"))
                    if key not in seen_ids:
                        seen_ids.add(key)
                        merged_articles.append(a)
            articles = merged_articles[:20]
    return {**F.format_recent_investments(articles), "as_of": AS_OF}


def create_saved_list(
    store,
    user_id: Optional[int],
    name: str,
    firm_slugs: List[str],
    *,
    resolve_firm: Optional[Any] = None,
) -> Dict[str, Any]:
    if not user_id:
        return {
            "success": False,
            "error": "No user session — cannot save lists without a user",
        }
    if not name or not name.strip():
        return {"success": False, "error": "List name cannot be empty"}
    if not firm_slugs:
        return {"success": False, "error": "No firm slugs provided"}

    if resolve_firm is not None:
        canonical_slugs: List[str] = []
        for entry in firm_slugs:
            resolved = resolve_firm(entry) if isinstance(entry, str) and entry.strip() else None
            if resolved is None or not resolved.get("firm_slug"):
                return {"error": f"No firm matches '{entry}'. Nothing was saved."}
            if resolved["firm_slug"] not in canonical_slugs:
                canonical_slugs.append(resolved["firm_slug"])
        firm_slugs = canonical_slugs

    try:
        list_id = store.saved_list_create(
            user_id=user_id, name=name.strip(), firm_slugs=firm_slugs,
        )
        return {
            "success": True,
            "list_id": list_id,
            "name": name.strip(),
            "firm_slugs": firm_slugs,
            "message": f"Saved list '{name.strip()}' with {len(firm_slugs)} firms.",
        }
    except Exception as exc:
        logger.error("create_saved_list failed: %s", exc)
        return {"success": False, "error": str(exc)}


class ToolDispatcher:
    """Runs tool calls by name. With a deduper, a repeat of (tool, arguments) in one turn is served from its cache.

    A write tool that runs clears the cache first, so nothing read before it is served again after it; its own result is
    then cached, so only the same write repeated straight after it is answered from the cache. Which tools write comes
    from the registry (``ToolSpec.writes``) unless ``write_tools`` is given.

    A call whose arguments do not fit the tool's input schema is refused before anything runs: no function call, no
    cache entry, no cache reset. The schemas come from the registry unless ``schemas`` is given; a tool with no schema
    there is not checked.
    """

    def __init__(
        self,
        tool_functions: Mapping[str, Callable[..., Any]],
        deduper: Optional[CallDeduper] = None,
        max_workers: int = 6,
        tool_timeout_s: Optional[float] = timeouts.TOOL_TIMEOUT_S,
        write_tools: Optional[Iterable[str]] = None,
        schemas: Optional[Mapping[str, Mapping[str, Any]]] = None,
    ) -> None:
        if write_tools is None or schemas is None:
            from pierre.agent.registry import BY_NAME, WRITE_TOOLS  # registry imports this module, so not at the top

            write_tools = WRITE_TOOLS if write_tools is None else write_tools
            schemas = {name: spec.input_schema for name, spec in BY_NAME.items()} if schemas is None else schemas
        self.schemas = dict(schemas)
        self.tool_functions = dict(tool_functions)
        self.write_tools = frozenset(write_tools)
        self.deduper = deduper
        self.max_workers = max_workers
        self.tool_timeout_s = tool_timeout_s
        self.dedup_hits = 0
        self._lock = threading.Lock()

    def reset_turn(self) -> None:
        if self.deduper is not None:
            self.deduper.reset()
        self.dedup_hits = 0

    def execute(self, tool_name: str, args: Dict[str, Any]) -> Any:
        attrs = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": tool_name, "gen_ai.tool.type": "function"}
        with obs.span(f"execute_tool {tool_name}", attrs) as sp:
            error_type, result = self._execute(tool_name, args, sp)
            if error_type is None and isinstance(result, dict) and "error" in result:
                error_type = "tool_error"  # the tool reported the failure itself; the model sees it as is_error
            if error_type is not None:
                sp.error(error_type)
            return result

    def _execute(self, tool_name: str, args: Dict[str, Any], sp: Any) -> Tuple[Optional[str], Any]:
        """(error type for the span, result). The result is exactly what the model sees; the span never adds to it."""
        if tool_name not in self.tool_functions:
            return "unknown_tool", {"error": f"Unknown tool: {tool_name}"}

        schema = self.schemas.get(tool_name)
        problem = None if schema is None else check_args(schema, args)
        if problem is not None:
            logger.warning("Tool call refused (%s): %s", tool_name, problem)
            return "invalid_arguments", {"error": refusal(tool_name, problem)}

        if self.deduper is not None:
            seen, cached = self.deduper.observe(tool_name, args)
            if seen:
                logger.warning(
                    "dispatch dedupe: skipping repeated tool call %s(%r) in same turn",
                    tool_name,
                    args,
                )
                with self._lock:
                    self.dedup_hits += 1
                sp.set("pierre.tool.dedup_hit", True)
                return None, cached
            if tool_name in self.write_tools:
                self.deduper.reset()  # what was read before this write may no longer be true after it

        error_type = None
        try:
            result = self.tool_functions[tool_name](**args)
        except Exception as exc:
            logger.error("Tool execution failed (%s): %s", tool_name, exc)
            error_type = type(exc).__name__
            result = {"error": f"Tool '{tool_name}' encountered an internal error. Please try rephrasing your question."}

        if self.deduper is not None:
            self.deduper.record(tool_name, args, result)
        return error_type, result

    def _run_concurrently(self, jobs: List[Tuple[int, str, Dict[str, Any]]]) -> Dict[int, Any]:
        """Reads get one daemon thread each, started in call order. A write is a barrier in call order: it starts once
        every call before it has finished, runs alone, and the reads after it start once it has finished.

        Without the barrier, threads started in call order do not reach the store's lock in call order, so two writes
        could land in either order, and a read that finished after a write could put an answer from before the write
        back in the turn cache. A batch with no write runs as fully parallel as before.

        The deadline is enforced here, by the joiner: ``tool_timeout_s`` counts from the start of the batch, and a call
        not finished by its deadline raises ``ToolTimeout`` (the thread is abandoned, not killed; a tool that writes may
        still write). A call waiting behind one that has not finished by the deadline never starts.
        """
        ctx = obs.capture()  # worker threads do not inherit the span context; tool spans stay children of the turn
        slots = threading.Semaphore(self.max_workers)
        started = time.monotonic()
        boxes: List[Tuple[int, str, Dict[str, Any], threading.Event]] = []

        def run_one(name: str, args: Dict[str, Any], box: Dict[str, Any], done: threading.Event) -> None:
            with slots:
                try:
                    box["value"] = obs.run_in(ctx, self.execute, name, args)
                except BaseException as exc:  # noqa: BLE001 - re-raised in the caller's thread below
                    box["error"] = exc
                finally:
                    done.set()

        def start_read(job: Tuple[str, Dict[str, Any], Dict[str, Any], threading.Event]) -> threading.Thread:
            thread = threading.Thread(target=run_one, args=job, daemon=True, name="pierre-tool")
            thread.start()
            return thread

        leading: List[threading.Thread] = []
        rest: List[Tuple[str, Dict[str, Any], Dict[str, Any], threading.Event]] = []
        for idx, name, args in jobs:
            box: Dict[str, Any] = {}
            done = threading.Event()
            boxes.append((idx, name, box, done))
            if rest or name in self.write_tools:
                rest.append((name, args, box, done))
            else:
                leading.append(start_read((name, args, box, done)))  # the reads before the first write: as before

        if rest:
            deadline = None if self.tool_timeout_s is None else started + self.tool_timeout_s

            def remaining() -> Optional[float]:
                return None if deadline is None else deadline - time.monotonic()

            def run_rest() -> None:
                group = leading
                for job in rest:
                    if deadline is not None and remaining() <= 0:
                        return  # the batch has timed out: nothing after this point starts
                    if job[0] in self.write_tools:
                        for thread in group:
                            thread.join(None if deadline is None else max(0.0, remaining()))
                            if thread.is_alive():
                                return
                        group = []
                        run_one(*job)
                    else:
                        group.append(start_read(job))

            threading.Thread(target=run_rest, daemon=True, name="pierre-tool-writes").start()

        out: Dict[int, Any] = {}
        for idx, name, box, done in boxes:
            left = None if self.tool_timeout_s is None else max(0.0, started + self.tool_timeout_s - time.monotonic())
            if not done.wait(left):
                logger.error("Tool %s timed out after %ss", name, self.tool_timeout_s)
                attrs = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": name, "gen_ai.tool.type": "function"}
                with obs.span(f"execute_tool {name}", attrs) as sp:  # the abandoned thread's own span ends when (if) the tool returns
                    sp.error("timeout")
                raise timeouts.ToolTimeout(name, self.tool_timeout_s or 0)
            if "error" in box:
                raise box["error"]
            out[idx] = box["value"]
        return out

    def execute_parallel(self, calls: List[Tuple[str, Dict[str, Any]]]) -> List[Any]:
        """Run one turn's calls concurrently; results come back in call order.

        Repeats are resolved in call order before anything is submitted, so the dedup count does not depend on
        thread timing: an identical (tool, arguments) pair is run once and its result reused, unless a write comes
        between the two (the same rule as the turn cache).
        """
        if not calls:
            return []
        results: Dict[int, Any] = {}
        first_index: Dict[Tuple[str, str], int] = {}
        repeat_of: Dict[int, int] = {}
        to_run: List[int] = []
        for idx, (name, args) in enumerate(calls):
            key = (name, canonicalise_args(args))
            if self.deduper is not None and name in self.tool_functions:
                if key in first_index:
                    repeat_of[idx] = first_index[key]
                    continue
                if name in self.write_tools:
                    first_index.clear()
                first_index[key] = idx
            to_run.append(idx)
        if to_run:
            results.update(self._run_concurrently([(i, calls[i][0], dict(calls[i][1])) for i in to_run]))
        for idx, source in repeat_of.items():
            results[idx] = results[source]
            with self._lock:
                self.dedup_hits += 1
        return [results[i] for i in range(len(calls))]
