"""A dollar cap and a clock for arms whose agent is a hosted Claude model: every call priced at its own model.

The banking ledgers (``pierre.agent.budget.BudgetedClient``) count calls and tokens for a pair, agent and auditor together.
On a hosted-model pair the agent and the claim auditor are two different models at two different prices, so this wrapper
sits *inside* the ``BudgetedClient`` (it sees every attempt) and keeps, per pair and per model, the calls, the billed tokens
by kind, the stop reasons and every refusal. Before each call it checks the clock and the worst case of that call (spend so
far, plus its estimated input and its full ``max_tokens`` at the output price, at the price of the model it is sent to)
against the lane's dollar cap; either one stops the arm with ``HostedStop``, a ``BudgetExceeded``, so the session in
progress leaves no row. The state file holds token counts only; dollars are computed from it and the prices.

Standard library only: the unit tests import it without the API package.
"""
from __future__ import annotations

import datetime as _dt
import json
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from pierre.agent.budget import BudgetExceeded, estimate_input_tokens

# Parameters this lane never sends: a sampling parameter is refused on these models, and a fallback model would put
# another model's reply in this model's column.
FORBIDDEN_KEYS = ("fallbacks", "temperature", "top_p", "top_k")
TOKEN_KINDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")


class HostedStop(BudgetExceeded):
    """The cap, the clock, a forbidden parameter or a refused request (4xx) stops the arm where it is."""


def _get(obj: Any, key: str, default: Any = None) -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _as_dict(obj: Any) -> Any:
    if obj is None or isinstance(obj, (dict, str, int, float, bool, list)):
        return obj
    to_dict = getattr(obj, "to_dict", None) or getattr(obj, "model_dump", None)
    return to_dict() if to_dict else str(obj)


def call_usd(model_counts: Dict[str, int], price: Dict[str, float]) -> float:
    """Dollars of one model's counts. Upper bound: a cache write at the 1-hour write price, a cache read at the base input
    price (the loop sets no cache_control, so both are expected to stay 0)."""
    return (int(model_counts.get("input_tokens", 0)) * price["input"]
            + int(model_counts.get("cache_creation_input_tokens", 0)) * max(price["input"], price.get("cache_write_1h", price["input"]))
            + int(model_counts.get("cache_read_input_tokens", 0)) * price["input"]
            + int(model_counts.get("output_tokens", 0)) * price["output"]) / 1_000_000


def state_usd(state: Dict[str, Any], prices: Dict[str, Dict[str, float]], pair: Optional[str] = None) -> float:
    """Dollars of the whole lane (every pair), or of one pair."""
    pairs = state.get("pairs", {})
    return sum(call_usd(c, prices[m]) for p, per in pairs.items() if pair is None or p == pair for m, c in per.items())


class HostedBudget:
    """Wraps a real Anthropic client (``messages.create``) for one pair of the lane; the state file is the lane's."""

    def __init__(
        self, inner: Any, path: Path, pair: str, prices: Dict[str, Dict[str, float]], usd_cap: float, deadline_utc: _dt.datetime,
        now: Callable[[], _dt.datetime] = lambda: _dt.datetime.now(_dt.timezone.utc), sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.inner, self.path, self.pair, self.prices = inner, Path(path), pair, prices
        self.usd_cap, self.deadline, self._now, self._sleep = usd_cap, deadline_utc, now, sleep
        self.messages = self
        self._lock = threading.Lock()
        self.session_refusals: List[Dict[str, Any]] = []

    def read(self) -> Dict[str, Any]:
        return json.loads(self.path.read_text()) if self.path.exists() else {"pairs": {}}

    def spent(self) -> float:
        return state_usd(self.read(), self.prices)

    def begin_session(self) -> None:
        self.session_refusals = []

    def _write(self, state: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(state, sort_keys=True, indent=1) + "\n")

    def check(self, kwargs: Dict[str, Any]) -> None:
        bad = [k for k in FORBIDDEN_KEYS if k in kwargs]
        if bad:
            raise HostedStop(f"hosted lane: the request carries {bad}; this lane sends no fallback and no sampling parameter")
        model = kwargs.get("model")
        if model not in self.prices:
            raise HostedStop(f"hosted lane: no price for model {model!r}; a call is never sent unpriced")
        if self._now() >= self.deadline:
            raise HostedStop(f"hosted lane: the clock passed {self.deadline.isoformat()}; no paid call after it")
        p = self.prices[model]
        worst = (estimate_input_tokens(kwargs) * p["input"] + int(kwargs.get("max_tokens", 0)) * p["output"]) / 1_000_000
        spent = self.spent()
        if spent + worst > self.usd_cap:
            raise HostedStop(f"hosted lane: {spent:.2f} USD spent plus this call's worst case {worst:.2f} USD passes the cap {self.usd_cap:.2f} USD")

    def create(self, **kwargs: Any) -> Any:
        with self._lock:
            self.check(kwargs)
        model = kwargs["model"]
        try:
            response = self.inner.messages.create(**kwargs)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            self._count(model, error=True)
            if status in (429, 529):  # the caller retries once; wait what the API asked for first
                headers = getattr(getattr(exc, "response", None), "headers", None) or {}
                try:
                    wait = float(headers.get("retry-after", 0) or 0)
                except (TypeError, ValueError):
                    wait = 0.0
                self._sleep(min(max(wait, 0.0), 120.0))
                raise
            if isinstance(status, int) and 400 <= status < 500:
                raise HostedStop(f"hosted lane: HTTP {status} from the API on {model}; the arm stops here") from exc
            raise
        self._count(model, response=response)
        return response

    def _count(self, model: str, response: Any = None, error: bool = False) -> None:
        with self._lock:
            state = self.read()
            c = state.setdefault("pairs", {}).setdefault(self.pair, {}).setdefault(model, {})
            c["calls"] = c.get("calls", 0) + 1
            if error:
                c["errors"] = c.get("errors", 0) + 1
            if response is not None:
                usage = _get(response, "usage") or {}
                for k in TOKEN_KINDS:
                    c[k] = c.get(k, 0) + int(_get(usage, k, 0) or 0)
                stop = str(_get(response, "stop_reason"))
                sr = c.setdefault("stop_reasons", {})
                sr[stop] = sr.get(stop, 0) + 1
                if stop == "refusal":
                    ref = {"model": model, "stop_details": _as_dict(_get(response, "stop_details"))}
                    self.session_refusals.append(ref)
                    c.setdefault("refusals", []).append(ref)
            self._write(state)


def parse_deadline(text: str) -> _dt.datetime:
    return _dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def pair_split(state: Dict[str, Any], pair: str, prices: Dict[str, Dict[str, float]]) -> List[Tuple[str, Dict[str, int], float]]:
    """(model, counts, USD) per model of one pair, for the run report."""
    return [(m, c, call_usd(c, prices[m])) for m, c in sorted(state.get("pairs", {}).get(pair, {}).items())]
