"""The hub against real MCP servers over real HTTP, driven through its own HTTP endpoint."""

from __future__ import annotations

import base64
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import pytest
from mcp.client import Client
from mcp.types import (
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    TextContent,
    TextResourceContents,
    Tool,
    ToolAnnotations,
)
from mcp_hub import hub as hub_module
from mcp_hub.config import Backend
from mcp_hub.server import build_app

PNG = base64.b64encode(b"\x89PNG-not-really").decode()


@asynccontextmanager
async def running_hub(kit: Any, *backends: Backend):  # type: ignore[no-untyped-def]
    async with kit.serve(build_app(list(backends))) as base:
        async with Client(f"{base}/mcp") as client:
            yield client


async def specials(name: str, args: dict[str, Any]) -> CallToolResult:
    """Everything a result can carry besides plain text."""
    if name == "make_image":
        return CallToolResult(
            content=[
                TextContent(type="text", text="1 page"),
                ImageContent(type="image", data=PNG, mime_type="image/png"),
            ]
        )
    if name == "make_resource":
        return CallToolResult(
            content=[
                EmbeddedResource(
                    type="resource",
                    resource=TextResourceContents(
                        uri="note:///a", mime_type="text/markdown", text="# hi"
                    ),
                ),
                EmbeddedResource(
                    type="resource",
                    resource=BlobResourceContents(
                        uri="note:///b", mime_type="application/pdf", blob=PNG
                    ),
                ),
            ]
        )
    if name == "make_structured":
        return CallToolResult(
            content=[TextContent(type="text", text="{}")], structured_content={"count": 3}
        )
    if name == "fail":
        return CallToolResult(
            is_error=True, content=[TextContent(type="text", text="no such note")]
        )
    return CallToolResult(content=[TextContent(type="text", text=f"{name}:{args}")])


async def test_lists_every_backends_tools_with_the_prefix_and_leaves_the_rest_alone(kit) -> None:
    annotated = Tool(
        name="read_note",
        title="Read a note",
        description="Read one note.",
        input_schema={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
        output_schema={"type": "object", "properties": {"text": {"type": "string"}}},
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async with AsyncExitStack() as stack:
        cal = await stack.enter_async_context(
            kit.serve(
                kit.backend_app(
                    [kit.tool("calendar_list_events"), kit.tool("calendar_create_event")]
                )
            )
        )
        obs = await stack.enter_async_context(
            kit.serve(kit.backend_app([annotated, kit.tool("write_note")]))
        )
        prn = await stack.enter_async_context(
            kit.serve(kit.backend_app([kit.tool("print_document"), kit.tool("list_printers")]))
        )
        async with running_hub(
            kit,
            Backend("calendar", f"{cal}/mcp"),
            Backend("obsidian", f"{obs}/mcp"),
            Backend("print", f"{prn}/mcp"),
        ) as client:
            tools = (await client.list_tools()).tools

    names = [t.name for t in tools]
    assert names == [
        "calendar_list_events",  # already prefixed: not calendar_calendar_...
        "calendar_create_event",
        "obsidian_read_note",
        "obsidian_write_note",
        "print_document",  # already prefixed
        "print_list_printers",
    ]
    read_note = next(t for t in tools if t.name == "obsidian_read_note")
    assert read_note.title == "Read a note"
    assert read_note.description == "Read one note."
    assert read_note.input_schema == annotated.input_schema
    assert read_note.output_schema == annotated.output_schema
    assert read_note.annotations == annotated.annotations


async def test_a_call_reaches_the_right_backend_under_its_original_name(kit) -> None:
    async with AsyncExitStack() as stack:
        cal = await stack.enter_async_context(
            kit.serve(kit.backend_app([kit.tool("calendar_list_events")]))
        )
        obs = await stack.enter_async_context(kit.serve(kit.backend_app([kit.tool("read_note")])))
        async with running_hub(
            kit, Backend("calendar", f"{cal}/mcp"), Backend("obsidian", f"{obs}/mcp")
        ) as client:
            first = await client.call_tool("obsidian_read_note", {"path": "a.md"})
            second = await client.call_tool("calendar_list_events", {"day": "today"})

    assert first.content[0].text == "read_note:{'path': 'a.md'}"  # type: ignore[union-attr]
    assert second.content[0].text == "calendar_list_events:{'day': 'today'}"  # type: ignore[union-attr]


async def test_images_resources_structured_content_and_errors_pass_through_unchanged(kit) -> None:
    async with kit.serve(
        kit.backend_app(
            [
                kit.tool("make_image"),
                kit.tool("make_resource"),
                kit.tool("make_structured"),
                kit.tool("fail"),
            ],
            handler=specials,
        )
    ) as base:
        async with running_hub(kit, Backend("print", f"{base}/mcp")) as client:
            image = await client.call_tool("print_make_image", {})
            resources = await client.call_tool("print_make_resource", {})
            structured = await client.call_tool("print_make_structured", {})
            failed = await client.call_tool("print_fail", {})

    assert [c.type for c in image.content] == ["text", "image"]
    assert image.content[1].data == PNG  # type: ignore[union-attr]
    assert image.content[1].mime_type == "image/png"  # type: ignore[union-attr]
    assert image.is_error is False

    text_resource, blob_resource = (c.resource for c in resources.content)  # type: ignore[union-attr]
    assert (text_resource.uri, text_resource.mime_type, text_resource.text) == (  # type: ignore[union-attr]
        "note:///a",
        "text/markdown",
        "# hi",
    )
    assert (blob_resource.uri, blob_resource.mime_type, blob_resource.blob) == (  # type: ignore[union-attr]
        "note:///b",
        "application/pdf",
        PNG,
    )

    assert structured.structured_content == {"count": 3}

    assert failed.is_error is True
    assert failed.content[0].text == "no such note"  # type: ignore[union-attr]


async def test_a_backend_that_is_down_only_costs_its_own_tools(kit) -> None:
    async with kit.serve(kit.backend_app([kit.tool("read_note")])) as obs:
        async with running_hub(
            kit,
            Backend("calendar", f"{kit.closed_port_url()}/mcp"),
            Backend("obsidian", f"{obs}/mcp"),
        ) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            working = await client.call_tool("obsidian_read_note", {})
            missing = await client.call_tool("calendar_list_events", {})

    assert names == ["obsidian_read_note"]
    assert working.is_error is False
    assert missing.is_error is True
    assert "calendar_list_events" in missing.content[0].text  # type: ignore[union-attr]
    assert "unreachable backends: calendar" in missing.content[0].text  # type: ignore[union-attr]


async def test_a_backend_that_stops_answering_mid_call_gives_an_error_result(kit) -> None:
    async def boom(name: str, args: dict[str, Any]) -> CallToolResult:
        raise RuntimeError("backend exploded")

    async with kit.serve(kit.backend_app([kit.tool("read_note")], handler=boom)) as obs:
        async with running_hub(kit, Backend("obsidian", f"{obs}/mcp")) as client:
            result = await client.call_tool("obsidian_read_note", {})

    assert result.is_error is True
    assert "obsidian" in result.content[0].text  # type: ignore[union-attr]


async def test_a_slow_backend_is_skipped_instead_of_stalling_the_list(
    kit, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hub_module, "LIST_TIMEOUT_S", 0.5)
    async with AsyncExitStack() as stack:
        slow = await stack.enter_async_context(
            kit.serve(kit.backend_app([kit.tool("list_jobs")], list_delay=5))
        )
        fast = await stack.enter_async_context(kit.serve(kit.backend_app([kit.tool("read_note")])))
        async with running_hub(
            kit, Backend("print", f"{slow}/mcp"), Backend("obsidian", f"{fast}/mcp")
        ) as client:
            names = [t.name for t in (await client.list_tools()).tools]

    assert names == ["obsidian_read_note"]


async def test_a_call_can_be_the_first_thing_a_fresh_hub_sees(kit) -> None:
    """No listing happened yet (new process, or a stateless client): the call finds the tool."""
    async with kit.serve(kit.backend_app([kit.tool("read_note")])) as obs:
        async with running_hub(kit, Backend("obsidian", f"{obs}/mcp")) as client:
            result = await client.call_tool("obsidian_read_note", {"path": "x"})

    assert result.is_error is False


async def test_a_tool_a_backend_gains_later_is_found_when_called(kit) -> None:
    current = [kit.tool("read_note")]
    async with kit.serve(kit.backend_app(lambda: current)) as obs:
        async with running_hub(kit, Backend("obsidian", f"{obs}/mcp")) as client:
            assert [t.name for t in (await client.list_tools()).tools] == ["obsidian_read_note"]
            current.append(kit.tool("write_note"))
            result = await client.call_tool("obsidian_write_note", {})

    assert result.is_error is False


async def test_an_unknown_tool_is_an_error_result_not_a_crash(kit) -> None:
    async with kit.serve(kit.backend_app([kit.tool("read_note")])) as obs:
        async with running_hub(kit, Backend("obsidian", f"{obs}/mcp")) as client:
            result = await client.call_tool("nothing_here", {})

    assert result.is_error is True
    assert "Unknown tool: nothing_here" in result.content[0].text  # type: ignore[union-attr]


async def test_health_does_not_depend_on_the_backends(kit) -> None:
    import httpx

    async with kit.serve(build_app([Backend("calendar", f"{kit.closed_port_url()}/mcp")])) as base:
        async with httpx.AsyncClient() as http:
            response = await http.get(f"{base}/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_a_backend_url_without_the_trailing_slash_works(kit) -> None:
    from mcp_hub.config import parse_backends

    async with kit.serve(kit.backend_app([kit.tool("read_note")])) as obs:
        (backend,) = parse_backends(f"obsidian={obs}/mcp")
        async with running_hub(kit, backend) as client:
            names = [t.name for t in (await client.list_tools()).tools]

    assert backend.url.endswith("/mcp/")
    assert names == ["obsidian_read_note"]
