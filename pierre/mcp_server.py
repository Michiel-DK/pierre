"""Stdio MCP server exposing the showcase tool registry over the fictional firm data: python -m pierre.mcp_server."""
from __future__ import annotations

import inspect
from typing import Any, Callable, Dict, List, Optional, Sequence

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import Tool as MCPTool

from pierre.agent._schema_check import check_args, refusal
from pierre.agent.backend import InMemoryFirmStore
from pierre.agent.registry import BY_NAME, REGISTRY, ToolContext, ToolSpec, bind_tools
from pierre.agent.tools import ToolDispatcher

# Bare types, optional or not: FastMCP json-parses a string argument whose annotation is not exactly `str`, so an
# `Optional[str]` note that happens to be JSON would reach the tool as a list. Input is checked against the registry
# schema before FastMCP sees it, so a None never arrives and the bare annotation is enough.
_ANNOTATIONS = {"string": str, "integer": int, "number": float, "array": List[str]}


def _tool_function(spec: ToolSpec, dispatcher: ToolDispatcher) -> Callable[..., Any]:
    required = set(spec.input_schema["required"])
    params = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            default=inspect.Parameter.empty if name in required else None,
            annotation=_ANNOTATIONS[prop["type"]],
        )
        for name, prop in spec.input_schema["properties"].items()
    ]

    def call(**kwargs: Any) -> Any:
        return dispatcher.execute(spec.name, {k: v for k, v in kwargs.items() if v is not None})

    call.__name__ = spec.name
    call.__doc__ = spec.description
    call.__signature__ = inspect.Signature(params)
    return call


class RegistryMCP(FastMCP):
    """FastMCP that lists each tool with the registry's own input schema and refuses, before FastMCP's own argument
    handling, any call the schema forbids. FastMCP's handling alone drops unknown arguments and coerces types
    ("2" to 2, a JSON string to a list), so it would run a tool on input the schema rules out."""

    async def list_tools(self) -> list[MCPTool]:
        return [t.model_copy(update={"inputSchema": BY_NAME[t.name].input_schema}) for t in await super().list_tools()]

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Sequence[Any] | Dict[str, Any]:
        spec = BY_NAME.get(name)
        problem = None if spec is None else check_args(spec.input_schema, arguments)
        if problem is not None:
            raise ToolError(refusal(name, problem))
        return await super().call_tool(name, arguments)


def build_server(store: Optional[InMemoryFirmStore] = None) -> FastMCP:
    ctx = ToolContext(store or InMemoryFirmStore())
    dispatcher = ToolDispatcher(bind_tools(ctx))
    server = RegistryMCP("pierre-demo")
    for spec in REGISTRY:
        server.add_tool(_tool_function(spec, dispatcher), name=spec.name, description=spec.description)
    return server


if __name__ == "__main__":
    build_server().run(transport="stdio")
