"""Merge the tools of several MCP servers into one list and route calls back to them.

Deliberately small: tools only, no resources, prompts, sessions or sampling, and no state
besides a name -> backend table that every listing rebuilds. A backend that is down or
slow costs its own tools, never the whole list."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from mcp.client import Client
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool

from .config import Backend

logger = logging.getLogger("mcp-hub")

LIST_TIMEOUT_S = 10.0  # per backend, so one slow backend cannot stall the list
CALL_TIMEOUT_S = 120.0  # printing and transcribing are slow; the client has its own limit
MAX_PAGES = 20  # a backend that never stops paginating must not hang the list


class ToolClient(Protocol):
    async def list_tools(self, *, cursor: str | None = None) -> ListToolsResult: ...

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> CallToolResult: ...


Connect = Callable[[str], AbstractAsyncContextManager[ToolClient]]


def _connect(url: str) -> AbstractAsyncContextManager[ToolClient]:
    # A fresh connection per operation: the servers are stateless, so there is no session
    # to keep, and nothing from the incoming request (headers, tokens) is forwarded.
    return Client(url)


def public_name(backend: str, tool: str) -> str:
    """ "<backend>_<tool>", without doubling a prefix the tool already has
    (calendar_list_events stays calendar_list_events)."""
    prefix = f"{backend}_"
    return tool if tool.startswith(prefix) else prefix + tool


def _error(message: str) -> CallToolResult:
    return CallToolResult(is_error=True, content=[TextContent(type="text", text=message)])


class Hub:
    def __init__(self, backends: list[Backend], connect: Connect = _connect) -> None:
        self._backends = backends
        self._connect = connect
        self._routes: dict[str, tuple[Backend, str]] = {}
        self._unreachable: list[str] = []

    async def _list_backend(self, backend: Backend) -> list[Tool] | None:
        try:
            async with asyncio.timeout(LIST_TIMEOUT_S), self._connect(backend.url) as client:
                tools: list[Tool] = []
                cursor: str | None = None
                for _ in range(MAX_PAGES):
                    page = await client.list_tools(cursor=cursor)
                    tools.extend(page.tools)
                    cursor = page.next_cursor
                    if not cursor:
                        break
                return tools
        except Exception as exc:  # includes timeouts and the groups anyio raises
            logger.warning(
                "%s: listing tools failed: %s: %s", backend.name, type(exc).__name__, exc
            )
            return None

    async def list_tools(self) -> list[Tool]:
        listings = await asyncio.gather(*(self._list_backend(b) for b in self._backends))
        merged: list[Tool] = []
        routes: dict[str, tuple[Backend, str]] = {}
        unreachable: list[str] = []
        for backend, found in zip(self._backends, listings, strict=True):
            if found is None:
                unreachable.append(backend.name)
                continue
            for tool in found:
                name = public_name(backend.name, tool.name)
                if name in routes:
                    logger.warning(
                        "%s: tool %r would be %r, which %s already provides; skipped",
                        backend.name, tool.name, name, routes[name][0].name,
                    )  # fmt: skip
                    continue
                routes[name] = (backend, tool.name)
                merged.append(tool.model_copy(update={"name": name}))
        self._routes = routes
        self._unreachable = unreachable
        return merged

    async def call_tool(self, name: str, arguments: dict[str, Any] | None) -> CallToolResult:
        route = self._routes.get(name)
        if route is None:
            # A fresh process, or a backend that changed since the last listing.
            await self.list_tools()
            route = self._routes.get(name)
        if route is None:
            down = (
                f" (unreachable backends: {', '.join(self._unreachable)})"
                if self._unreachable
                else ""
            )
            return _error(f"Unknown tool: {name}{down}")
        backend, original = route
        try:
            async with asyncio.timeout(CALL_TIMEOUT_S), self._connect(backend.url) as client:
                return await client.call_tool(original, arguments)
        except TimeoutError:
            logger.warning("%s: %s timed out after %.0f s", backend.name, original, CALL_TIMEOUT_S)
            return _error(f"{backend.name}: {original} timed out after {CALL_TIMEOUT_S:.0f} s")
        except Exception as exc:
            logger.warning("%s: %s failed: %s: %s", backend.name, original, type(exc).__name__, exc)
            return _error(f"{backend.name}: {original} failed: {exc}")
