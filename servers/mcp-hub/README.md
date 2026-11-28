# mcp-hub

One MCP endpoint in front of the other servers in this repo. It lists their tools together, with a prefix per backend, and sends each call to the server it belongs to. A client (claude.ai, Claude Code, Open WebUI) then needs one connector instead of one per server.

It is a **proxy for tools and nothing else**: no resources, prompts, sessions or sampling. The backends are unchanged and keep their own tool names.

## Tool names

`<backend>_<tool>`, without doubling a prefix the tool already has:

| Backend | Tool | Becomes |
|---|---|---|
| `calendar` | `calendar_list_events` | `calendar_list_events` |
| `obsidian` | `read_note` | `obsidian_read_note` |
| `whatsapp` | `list_chats` | `whatsapp_list_chats` |
| `print` | `print_document` | `print_document` |
| `print` | `list_printers` | `print_list_printers` |

Description, input and output schema and annotations are passed on as they are. Backend names contain no underscore, so two backends cannot produce the same name; if one backend has two tools that map to one name (`document` and `print_document`), the first is kept and the clash is logged.

## Behaviour

- **`tools/list`** asks all backends at once. A backend that is down, slow (10 s) or broken is logged and skipped: its tools disappear from the list, the others stay. The name → backend table is rebuilt on every listing.
- **`tools/call`** returns the backend's result untouched: text, images, embedded resources, structured content and `isError`. A call for a tool the table does not know triggers one fresh listing first; if it is still unknown the result is an error that names any backends that could not be reached. A call that takes longer than 120 s is cut off with an error result.
- **`/health`** does not look at the backends. A hub whose backends are down is still a working hub, and a failing probe would only restart it.
- The hub connects to a backend afresh for each operation (the servers are stateless) and forwards nothing from the incoming request: no headers, no token. Authentication is the gateway's job in front of the hub.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `HUB_BACKENDS` | required | `name=url` pairs, comma separated, e.g. `calendar=http://cal:8000/mcp,obsidian=http://obs:8080/mcp`. Order decides which tool wins a clash. |
| `PORT` | `8000` | Listen port |
| `LOG_LEVEL` | `INFO` | |

The timeouts are constants in `hub.py` (`LIST_TIMEOUT_S`, `CALL_TIMEOUT_S`); there is no knob until there is a need.

## Trade-offs

- **One switch for everything.** There is no per-connector on/off any more. A WhatsApp-free hub is a second release of the same image with a different `HUB_BACKENDS`.
- **One more hop, one more failure point.** The hub is in the request path. Its failure modes are covered by tests; a backend failing costs only its own tools.

## Development

```bash
make test SERVER=mcp-hub
docker build -f servers/mcp-hub/Dockerfile -t mcp-hub .   # from the repository root
HUB_BACKENDS="calendar=http://localhost:8001/mcp" uv run mcp-hub
```

Deployment values: [`chart/values/mcp-hub.yaml`](../../chart/values/mcp-hub.yaml).
