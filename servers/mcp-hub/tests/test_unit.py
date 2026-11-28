"""Configuration parsing and routing rules, without a network."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from mcp.types import CallToolResult, ListToolsResult, TextContent, Tool
from mcp_hub import hub as hub_module
from mcp_hub.config import Backend, parse_backends
from mcp_hub.hub import Hub, public_name


def _tool(name: str) -> Tool:
    return Tool(name=name, description=name, input_schema={"type": "object"})


class FakeBackendClient:
    def __init__(self, pages: list[list[str]], calls: list[tuple[str, dict[str, Any] | None]]):
        self._pages = pages
        self._calls = calls

    async def list_tools(self, *, cursor: str | None = None) -> ListToolsResult:
        index = int(cursor or 0)
        more = index + 1 < len(self._pages)
        return ListToolsResult(
            tools=[_tool(n) for n in self._pages[index]],
            next_cursor=str(index + 1) if more else None,
        )

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> CallToolResult:
        self._calls.append((name, arguments))
        return CallToolResult(content=[TextContent(type="text", text=f"ran {name}")])


def fake_hub(
    listings: dict[str, list[list[str]] | None], order: list[str]
) -> tuple[Hub, list[tuple[str, dict[str, Any] | None]]]:
    """A hub whose backends are in-memory; None means that backend refuses the connection."""
    calls: list[tuple[str, dict[str, Any] | None]] = []
    backends = [Backend(name, f"http://{name}.test/mcp/") for name in order]

    @asynccontextmanager
    async def connect(url: str) -> AsyncIterator[FakeBackendClient]:
        name = url.split("//")[1].split(".")[0]
        pages = listings[name]
        if pages is None:
            raise ConnectionRefusedError(name)
        yield FakeBackendClient(pages, calls)

    return Hub(backends, connect), calls  # type: ignore[arg-type]


# --- config -------------------------------------------------------------------------------


def test_parse_keeps_order_and_normalises_the_url() -> None:
    backends = parse_backends(
        " calendar = http://cal:8000/mcp , obsidian=http://obs:8080/mcp/ ,print=https://p/x"
    )

    assert backends == [
        Backend("calendar", "http://cal:8000/mcp/"),
        Backend("obsidian", "http://obs:8080/mcp/"),
        Backend("print", "https://p/x/"),
    ]


@pytest.mark.parametrize(
    "raw",
    [
        "",
        " , ",
        "calendar",
        "calendar=",
        "=http://x/mcp",
        "Calendar=http://x/mcp",
        "my-server=http://x/mcp",
        "1cal=http://x/mcp",
        "calendar=ftp://x/mcp",
        "calendar=cal:8000/mcp",
        "calendar=http://a/mcp,calendar=http://b/mcp",
    ],
)
def test_parse_rejects_what_would_misroute_or_silently_do_nothing(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_backends(raw)


# --- naming -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("backend", "tool", "expected"),
    [
        ("calendar", "calendar_list_events", "calendar_list_events"),
        ("obsidian", "read_note", "obsidian_read_note"),
        ("print", "print_document", "print_document"),
        ("print", "list_printers", "print_list_printers"),
        ("whatsapp", "get_auth_status", "whatsapp_get_auth_status"),
        ("print", "printer_status", "print_printer_status"),  # "print" but not "print_"
    ],
)
def test_public_name(backend: str, tool: str, expected: str) -> None:
    assert public_name(backend, tool) == expected


# --- routing ------------------------------------------------------------------------------


async def test_two_tools_that_end_up_with_one_name_keep_the_first_and_route_to_it() -> None:
    """Backends cannot clash with each other (names have no underscore, so the first segment
    of a public name identifies its backend). One backend can: `document` and
    `print_document` both become `print_document`."""
    hub, calls = fake_hub({"print": [["document", "print_document"]]}, order=["print"])

    names = [t.name for t in await hub.list_tools()]
    result = await hub.call_tool("print_document", {"a": 1})

    assert names == ["print_document"]  # the second is dropped, not duplicated
    assert calls == [("document", {"a": 1})]  # the first one wins, under its original name
    assert result.is_error is False


async def test_the_same_tool_name_in_two_backends_stays_apart() -> None:
    hub, calls = fake_hub(
        {"calendar": [["list"]], "obsidian": [["list"]]}, order=["calendar", "obsidian"]
    )

    names = [t.name for t in await hub.list_tools()]
    await hub.call_tool("obsidian_list", None)

    assert names == ["calendar_list", "obsidian_list"]
    assert calls == [("list", None)]


async def test_a_call_after_a_listing_uses_the_remembered_route_without_listing_again() -> None:
    hub, calls = fake_hub({"obsidian": [["read_note"]]}, order=["obsidian"])
    await hub.list_tools()
    listings: list[int] = []
    original = hub.list_tools

    async def counting() -> list[Tool]:
        listings.append(1)
        return await original()

    hub.list_tools = counting  # type: ignore[method-assign]
    await hub.call_tool("obsidian_read_note", None)

    assert listings == []
    assert calls == [("read_note", None)]


async def test_pagination_is_followed() -> None:
    hub, _ = fake_hub({"obsidian": [["a", "b"], ["c"], ["d"]]}, order=["obsidian"])

    assert [t.name for t in await hub.list_tools()] == [
        "obsidian_a",
        "obsidian_b",
        "obsidian_c",
        "obsidian_d",
    ]


async def test_a_backend_that_never_stops_paginating_is_cut_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(hub_module, "MAX_PAGES", 3)
    hub, _ = fake_hub({"obsidian": [[f"t{i}"] for i in range(50)]}, order=["obsidian"])

    assert len(await hub.list_tools()) == 3


async def test_the_unreachable_backend_is_named_when_one_of_its_tools_is_called() -> None:
    hub, _ = fake_hub(
        {"calendar": None, "obsidian": [["read_note"]]}, order=["calendar", "obsidian"]
    )

    result = await hub.call_tool("calendar_list_events", {})

    assert result.is_error is True
    assert "unreachable backends: calendar" in result.content[0].text  # type: ignore[union-attr]


async def test_when_everything_is_down_the_list_is_empty_not_an_error() -> None:
    hub, _ = fake_hub({"calendar": None, "obsidian": None}, order=["calendar", "obsidian"])

    assert await hub.list_tools() == []
