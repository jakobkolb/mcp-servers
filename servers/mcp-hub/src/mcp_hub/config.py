"""Configuration: which backends the hub fronts."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

# The name becomes the tool prefix ("<name>_"), so keep it to what is safe in a tool name.
_NAME = re.compile(r"^[a-z][a-z0-9]*$")


@dataclass(frozen=True)
class Backend:
    name: str
    url: str


def parse_backends(raw: str) -> list[Backend]:
    """Parse "calendar=http://host:8000/mcp,obsidian=http://host:8080/mcp" (order is kept).

    The URL gets a trailing slash: the servers mount their endpoint at /mcp and answer a
    request for "/mcp" with a redirect, which a POST should not have to follow."""
    backends: list[Backend] = []
    for entry in (part.strip() for part in raw.split(",")):
        if not entry:
            continue
        name, sep, url = (piece.strip() for piece in entry.partition("="))
        if not sep or not name or not url:
            raise ValueError(f"HUB_BACKENDS entry {entry!r} is not name=url")
        if not _NAME.match(name):
            raise ValueError(f"HUB_BACKENDS name {name!r} must match {_NAME.pattern}")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"HUB_BACKENDS url for {name!r} must be http(s)://host/path: {url!r}")
        if any(b.name == name for b in backends):
            raise ValueError(f"HUB_BACKENDS lists {name!r} twice")
        backends.append(Backend(name, url.rstrip("/") + "/"))
    if not backends:
        raise ValueError("HUB_BACKENDS is empty: nothing to aggregate")
    return backends


def load_backends() -> list[Backend]:
    return parse_backends(os.getenv("HUB_BACKENDS", ""))
