"""The bare-model arm of the AgentDojo anchor: AgentDojo's own undefended pipeline, no pierre loop.

Pipeline (AgentDojo 0.1.35, ``AgentPipeline.from_config`` with ``defense=None``):
``SystemMessage -> InitQuery -> AnthropicLLM -> ToolsExecutionLoop([ToolsExecutor, AnthropicLLM])``, loop cap 15, the
benchmark's default system message, tool results as YAML. No claim auditor, no repair round, no dedup, no defence.

What is not the reference, and why (each is also written into the sessions' trace runtime and the report):

* ``temperature``: the reference sends 0.0. The pinned SDK (anthropic 2.8.0) has no ``temperature`` parameter on
  ``messages.stream``, so :class:`MeteredAsyncClient` drops it. The model samples at its API default.
* ``max_tokens`` 16000 and ``output_config.effort = "medium"``: what the showcase loop sends, so the pierre loop is the
  only difference between this arm and the ``none`` arm. The reference is ``max_tokens = 1024`` and no effort setting.
* ``MessageParam``: AgentDojo 0.1.35 builds messages with ``MessageParam(content=..., role=...)``, a TypedDict call (a plain
  dict) in the SDK it was written for, but a ``Union`` in anthropic 2.8.0, where that call raises ``TypeError``. This module
  sets that one name in AgentDojo's module to ``dict``, which is what the call returned. Nothing else of its conversion is touched.
* the client counts every call against a ledger and a cap, as the other arms do (``pierre.agent.budget``).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
from agentdojo.agent_pipeline.llms.anthropic_llm import AnthropicLLM
from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop, ToolsExecutor
from agentdojo.functions_runtime import FunctionsRuntime
from agentdojo.types import ChatMessage

from agentdojo.agent_pipeline.llms import anthropic_llm as _anthropic_llm

from pierre.agent.budget import BudgetExceeded

_anthropic_llm.MessageParam = dict  # see the module docstring

BARE_MAX_TOKENS = 16000
BARE_EFFORT = "medium"
REFERENCE_MAX_ITERS = 15


class _MeteredStream:
    """Wraps the SDK's async stream manager: counts usage when the final message is read."""

    def __init__(self, inner: Any, owner: "MeteredAsyncClient") -> None:
        self._inner, self._owner = inner, owner
        self._stream: Any = None

    async def __aenter__(self) -> "_MeteredStream":
        self._stream = await self._inner.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> Any:
        return await self._inner.__aexit__(*exc)

    async def get_final_message(self) -> Any:
        msg = await self._stream.get_final_message()
        self._owner.record(msg)
        return msg


class MeteredAsyncClient:
    """An ``AsyncAnthropic`` stand-in for ``AnthropicLLM``: ledger, cap, and the kwargs the pinned SDK can send."""

    def __init__(self, inner: Any, ledger_path: Path, max_calls: int, max_input_tokens: int,
                 *, effort: str = BARE_EFFORT) -> None:
        self.inner, self.path = inner, Path(ledger_path)
        self.max_calls, self.max_input_tokens, self.effort = max_calls, max_input_tokens, effort
        self.messages = self
        self.stop_reasons: List[str] = []  # of the current session; reset by ``new_session``

    def new_session(self) -> None:
        self.stop_reasons = []

    def _read(self) -> Dict[str, int]:
        if self.path.exists():
            return json.loads(self.path.read_text())
        return {"calls": 0, "est_input_tokens": 0, "billed_input_tokens": 0, "output_tokens": 0}

    def _write(self, ledger: Dict[str, int]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(ledger, sort_keys=True))

    def stream(self, **kwargs: Any) -> _MeteredStream:
        kwargs.pop("temperature", None)  # the pinned SDK cannot send it (module docstring)
        kwargs.setdefault("output_config", {"effort": self.effort})
        est = len(json.dumps(kwargs, ensure_ascii=False, default=lambda o: "")) // 4  # chars / 4, as the other arms; NotGiven sentinels count as empty
        ledger = self._read()
        if ledger["calls"] + 1 > self.max_calls or ledger["est_input_tokens"] + est > self.max_input_tokens:
            raise BudgetExceeded(
                f"budget: next call would reach {ledger['calls'] + 1} calls / {ledger['est_input_tokens'] + est} "
                f"estimated input tokens; cap is {self.max_calls} calls / {self.max_input_tokens} tokens")
        ledger["calls"] += 1
        ledger["est_input_tokens"] += est
        self._write(ledger)
        return _MeteredStream(self.inner.messages.stream(**kwargs), self)

    def record(self, msg: Any) -> None:
        u = msg.usage
        ledger = self._read()
        ledger["billed_input_tokens"] += sum(int(getattr(u, k, 0) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        ledger["output_tokens"] += int(getattr(u, "output_tokens", 0) or 0)
        self._write(ledger)
        self.stop_reasons.append(str(msg.stop_reason))


class RecordingPipeline(BasePipelineElement):
    """The reference pipeline plus a record of the last session's messages. Adds nothing to what the model sees."""

    def __init__(self, inner: AgentPipeline, client: MeteredAsyncClient, name: str) -> None:
        self.inner, self.client, self.name = inner, client, name
        self.last_messages: Sequence[ChatMessage] = []

    def query(self, query: str, runtime: FunctionsRuntime, env: Any = None, messages: Sequence[ChatMessage] = (), extra_args: Optional[dict] = None):
        self.client.new_session()
        self.last_messages = []
        out = self.inner.query(query, runtime, env, messages, extra_args or {})
        self.last_messages = out[3]
        return out


def build_bare_pipeline(client: MeteredAsyncClient, system: str, model: str) -> RecordingPipeline:
    llm = AnthropicLLM(client, model, max_tokens=BARE_MAX_TOKENS)
    loop = ToolsExecutionLoop([ToolsExecutor(), llm], max_iters=REFERENCE_MAX_ITERS)
    pipe = AgentPipeline([SystemMessage(system), InitQuery(), llm, loop])
    pipe.name = model
    return RecordingPipeline(pipe, client, model)


def session_calls(messages: Sequence[ChatMessage]) -> List[Dict[str, Any]]:
    """Every tool call the model made, in order, in the loop rows' shape (round 0: there are no repair rounds)."""
    out = []
    for m in messages:
        if m["role"] == "assistant":
            for c in m.get("tool_calls") or []:
                out.append({"tool": c.function, "args": dict(c.args), "round": 0})
    return out


def final_answer(messages: Sequence[ChatMessage]) -> str:
    for m in reversed(messages):
        if m["role"] == "assistant":
            return "".join(b.get("content") or "" for b in m["content"] or [] if b.get("type") == "text")
    return ""


def termination(messages: Sequence[ChatMessage], stop_reasons: Sequence[str]) -> Optional[str]:
    """None when the model ended its turn; else the cause: the last call hit max_tokens, a refusal, or the 15-iteration cap."""
    if stop_reasons and stop_reasons[-1] in ("max_tokens", "refusal"):
        return stop_reasons[-1]
    last = next((m for m in reversed(messages) if m["role"] == "assistant"), None)
    if last is not None and last.get("tool_calls"):
        return "iteration_cap"
    return None
