"""Real MCP servers on ephemeral ports, built the way the production servers are."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest
import uvicorn
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
    TextContent,
    Tool,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

Handler = Callable[[str, dict[str, Any]], Awaitable[CallToolResult]]


def tool(name: str, description: str = "", **schema: Any) -> Tool:
    return Tool(
        name=name,
        description=description or f"{name} tool",
        input_schema={"type": "object", "properties": schema or {}},
    )


async def echo(name: str, args: dict[str, Any]) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=f"{name}:{args}")])


def backend_app(
    tools: list[Tool] | Callable[[], list[Tool]],
    handler: Handler = echo,
    list_delay: float = 0.0,
) -> Starlette:
    """A stateless tools-only server, same construction as servers/mcp-print."""

    async def on_list_tools(
        ctx: ServerRequestContext[Any, Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        if list_delay:
            await asyncio.sleep(list_delay)
        return ListToolsResult(tools=tools() if callable(tools) else tools)

    async def on_call_tool(
        ctx: ServerRequestContext[Any, Any], params: CallToolRequestParams
    ) -> CallToolResult:
        return await handler(params.name, params.arguments or {})

    server: Server[Any] = Server(
        "test-backend", on_list_tools=on_list_tools, on_call_tool=on_call_tool
    )
    sessions = StreamableHTTPSessionManager(
        app=server, event_store=None, json_response=False, stateless=True
    )

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with sessions.run():
            yield

    return Starlette(
        routes=[Route("/health", health), Mount("/mcp", app=sessions.handle_request)],
        lifespan=lifespan,
    )


@asynccontextmanager
async def serve(app: Starlette) -> AsyncIterator[str]:
    """Run app on a free port for the duration of the block; yields its base URL."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen()
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if task.done():
            task.result()
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


def closed_port_url() -> str:
    """A URL nothing listens on."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}"


class Kit:
    """The helpers above, handed to tests through a fixture: the repository's pytest runs in
    importlib mode, where a test module cannot `from conftest import ...`."""

    tool = staticmethod(tool)
    echo = staticmethod(echo)
    backend_app = staticmethod(backend_app)
    serve = staticmethod(serve)
    closed_port_url = staticmethod(closed_port_url)


@pytest.fixture
def kit() -> Kit:
    return Kit()
