"""HTTP entrypoint: Streamable-HTTP MCP endpoint and health probe."""

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from mcp.server import Server
from mcp.server.context import ServerRequestContext
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    PaginatedRequestParams,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from .config import Backend, load_backends
from .hub import Hub


def build_app(backends: list[Backend], hub: Hub | None = None) -> Starlette:
    hub = hub or Hub(backends)

    async def on_list_tools(
        ctx: ServerRequestContext[Any, Any], params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        return ListToolsResult(tools=await hub.list_tools())

    async def on_call_tool(
        ctx: ServerRequestContext[Any, Any], params: CallToolRequestParams
    ) -> CallToolResult:
        return await hub.call_tool(params.name, params.arguments)

    server: Server[Any] = Server("mcp-hub", on_list_tools=on_list_tools, on_call_tool=on_call_tool)
    sessions = StreamableHTTPSessionManager(
        app=server, event_store=None, json_response=False, stateless=True
    )

    async def health(_: Request) -> JSONResponse:
        # Not tied to the backends: a hub whose backends are down is still a working hub,
        # and a failing probe would only restart it.
        return JSONResponse({"status": "ok", "backends": [b.name for b in backends]})

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        async with sessions.run():
            yield

    return Starlette(
        routes=[Route("/health", health), Mount("/mcp", app=sessions.handle_request)],
        lifespan=lifespan,
    )


def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    uvicorn.run(build_app(load_backends()), host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
