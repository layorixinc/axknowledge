#!/home/lordkeios/PROJECTS/axknowledge-service/.venv/bin/python
"""axk: command-line client for the axknowledge MCP server (Streamable HTTP).

Exit codes: 0 success, 1 tool/server error, 2 usage error, 3 configuration/connection error.
"""

from __future__ import annotations

import argparse
import socket
import asyncio
import json
import os
import sys
from typing import Any

DEFAULT_URL = "http://192.168.219.105:8742/mcp"

FIELD_LIMITS = {"subject": 512, "relation": 100, "target": 512, "fact": 12000, "source": 2000}
RECORD_FIELDS = tuple(FIELD_LIMITS)

EXIT_TOOL = 1
EXIT_USAGE = 2
EXIT_CONNECT = 3


class CliError(Exception):
    def __init__(self, message: str, exit_code: int, **extra: Any) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.extra = extra


# ---------------------------------------------------------------------------
# Output


def emit(value: Any, stream=sys.stdout) -> None:
    stream.write(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n")
    stream.flush()


def fail(message: str, exit_code: int, **extra: Any) -> int:
    emit({"error": message, **extra}, sys.stderr)
    return exit_code


# ---------------------------------------------------------------------------
# Argument helpers


def nonempty(limit: int | None = None):
    def check(value: str) -> str:
        if value == "-":
            value = sys.stdin.read()
            value = value[:-1] if value.endswith("\n") else value
        if not value.strip():
            raise argparse.ArgumentTypeError("must be a nonempty string")
        if limit is not None and len(value) > limit:
            raise argparse.ArgumentTypeError(f"exceeds {limit} characters ({len(value)})")
        return value

    return check


def space_name(value: str) -> str:
    value = nonempty()(value)
    if value != value.lower():
        raise argparse.ArgumentTypeError(f"space must be lower-case: {value!r}")
    return value


def space_list(values: list[str]) -> list[str]:
    out: list[str] = []
    for raw in values:
        for part in raw.split(","):
            part = part.strip()
            if part:
                out.append(space_name(part))
    if not out:
        raise argparse.ArgumentTypeError("at least one space is required")
    return out


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {value!r}") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


def nonneg_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {value!r}") from None
    if number < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return number


def add_space(p: argparse.ArgumentParser) -> None:
    p.add_argument("--space", "-s", required=True, type=space_name, help="knowledge space, e.g. gamestudio")


def add_id(p: argparse.ArgumentParser) -> None:
    p.add_argument("--id", required=True, type=nonempty(), help="record id")


def add_revision(p: argparse.ArgumentParser) -> None:
    p.add_argument("--revision", required=True, type=nonneg_int, help="expected current revision")


def add_fields(p: argparse.ArgumentParser, required: bool) -> None:
    for name, limit in FIELD_LIMITS.items():
        extra = " ('-' reads stdin)" if name == "fact" else ""
        p.add_argument(f"--{name}", required=required, type=nonempty(limit), help=f"max {limit} chars{extra}")


# ---------------------------------------------------------------------------
# Explicit subcommands: name -> (tool, builder(parser), to_arguments(ns))


def _pick(ns: argparse.Namespace, *names: str) -> dict[str, Any]:
    return {n: getattr(ns, n) for n in names if getattr(ns, n, None) is not None}


def _build_write(p):
    add_space(p)
    add_fields(p, required=True)


def _build_space_id(p):
    add_space(p)
    add_id(p)


def _build_update(p):
    add_space(p)
    add_id(p)
    add_revision(p)
    add_fields(p, required=False)


def _build_delete(p):
    add_space(p)
    add_id(p)
    add_revision(p)


def _build_restore(p):
    add_space(p)
    add_id(p)
    add_revision(p)
    p.add_argument("--version", required=True, type=nonneg_int, help="history version to restore")


def _build_link(p):
    add_space(p)
    add_id(p)
    p.add_argument("--relation", required=True, type=nonempty(FIELD_LIMITS["relation"]))
    p.add_argument("--target-id", dest="target_id", required=True, type=nonempty(), help="target record id")


def _build_read(p):
    _build_space_id(p)
    p.add_argument("--offset",type=nonneg_int,default=0)
    p.add_argument("--length",type=positive_int,default=3000)
    p.add_argument("--version",type=positive_int)


def add_search_options(p, budget):
    """WO-17: the options every search command accepts (search, recall)."""
    p.add_argument("query", type=nonempty(), help="search query")
    p.add_argument("--limit", "-n", type=positive_int, default=8)
    p.add_argument("--mode", choices=("auto","hybrid","local"), default="auto", help="auto: vector search plus a Jev judge; hybrid: vector search only; local never sends queries externally")
    p.add_argument("--revisions", choices=("current", "all"), default="current", help="all also searches past versions of live records (local only)")
    p.add_argument("--relation", type=nonempty(FIELD_LIMITS["relation"]), help="restrict to relation")
    p.add_argument("--offset", type=nonneg_int, default=0)
    p.add_argument("--budget", type=positive_int, default=budget, help="UTF-8 page budget, 4096..32000 bytes")


def _search_args(ns, spaces):
    args = dict(query=ns.query, spaces=spaces, limit=ns.limit, mode=ns.mode, revisions=ns.revisions,
                offset=ns.offset, budget=ns.budget)
    if ns.relation is not None:
        args["relation"] = ns.relation
    return args


def _build_search(p):
    add_search_options(p, budget=12000)
    p.add_argument("--spaces", nargs="+", required=True, metavar="SPACE", help="spaces to search (space or comma separated)")


def _build_space(p):
    p.add_argument("space", type=space_name, help="space name, e.g. project:foo")


def _build_none(p):
    pass


def _args_update(ns):
    args = _pick(ns, "space", "id", "revision", *RECORD_FIELDS)
    if not any(f in args for f in RECORD_FIELDS):
        raise CliError("update requires at least one of --" + ", --".join(RECORD_FIELDS), EXIT_USAGE)
    return args


def _args_search(ns):
    try:
        spaces = space_list(ns.spaces)
    except argparse.ArgumentTypeError as exc:
        raise CliError(f"--spaces: {exc}", EXIT_USAGE) from None
    return _search_args(ns, spaces)


def _remember_space(ns, spaces):
    """Records go to the primary space only; -s is accepted to confirm it, never to redirect."""
    if ns.space is not None and ns.space != spaces[0]:
        raise CliError(f"axk remember writes to the primary space {spaces[0]} only (got -s {ns.space}); "
                       "use knowledge_remember for an explicit other space", EXIT_USAGE)
    return spaces[0]


COMMANDS: dict[str, tuple[str, str, Any, Any]] = {
    "write": ("knowledge_write", "create a record", _build_write, lambda ns: _pick(ns, "space", *RECORD_FIELDS)),
    "read": ("knowledge_read", "read a record", _build_read, lambda ns: _pick(ns, "space", "id","offset","length","version")),
    "update": ("knowledge_update", "update a record (optimistic revision)", _build_update, _args_update),
    "delete": ("knowledge_delete", "delete a record", _build_delete, lambda ns: _pick(ns, "space", "id", "revision")),
    "search": ("knowledge_search", "search records across spaces", _build_search, _args_search),
    "link": ("knowledge_link", "link two records", _build_link, lambda ns: _pick(ns, "space", "id", "relation", "target_id")),
    "unlink": ("knowledge_unlink", "remove a link", _build_link, lambda ns: _pick(ns, "space", "id", "relation", "target_id")),
    "neighbors": ("knowledge_neighbors", "linked records", _build_space_id, lambda ns: _pick(ns, "space", "id")),
    "history": ("knowledge_history", "record version history", _build_space_id, lambda ns: _pick(ns, "space", "id")),
    "metrics": ("knowledge_metrics", "server capacity and search counters (admin)", _build_none, lambda ns: {}),
    "restore": ("knowledge_restore", "restore a history version", _build_restore, lambda ns: _pick(ns, "space", "id", "revision", "version")),
    "space-create": ("space_create", "create a space", _build_space, lambda ns: {"space": ns.space}),
    "space-list": ("space_list", "list spaces", _build_none, lambda ns: {}),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="axk",
        description="Knowledge-service MCP client. Any other server tool can be run as "
        "'axk TOOL_NAME --param value' (options derived from its input schema).",
        epilog=f"Environment: KG_URL (default {DEFAULT_URL}), KG_TIMEOUT seconds (default 60). "
        "No credentials: the server admits LAN clients (KG-42).",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name, (tool, help_text, builder, _) in COMMANDS.items():
        builder(sub.add_parser(name, help=f"{help_text} [{tool}]", description=f"{help_text} (tool {tool})"))
    audit = sub.add_parser("audit", help="recent changes with client IP and self-reported labels")
    add_space(audit)
    audit.add_argument("--limit", type=positive_int, default=50)
    audit.add_argument("--offset", type=nonneg_int, default=0)
    sub.add_parser("scope", help="show registered primary and related spaces without connecting")
    p = sub.add_parser("recall", help="search accessible mapped spaces (auto: local ranking, vector search and a Jev judge where allowed)")
    add_search_options(p, budget=4096)
    p = sub.add_parser("remember", help="register verified evidence in the primary mapped space")
    p.add_argument("--space", "-s", type=space_name, help="must be the primary space if given")
    add_fields(p, required=True)
    p.add_argument("--replaces", type=nonempty())
    p.add_argument("--revision", type=positive_int)
    import enrollment
    enrollment.options(sub)
    p = sub.add_parser("call", help="call any tool with JSON arguments from stdin (or --json)")
    p.add_argument("tool", help="tool name, e.g. knowledge_read")
    p.add_argument("--json", dest="json_args", help="JSON object of arguments instead of stdin")
    p = sub.add_parser("tools", help="list server tools with input schemas")
    p.add_argument("--names", action="store_true", help="only print tool names")
    return parser


# ---------------------------------------------------------------------------
# Schema-driven parsing for tools without an explicit subcommand


def _schema_type(schema: dict[str, Any]) -> str | None:
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t is None:
        for key in ("anyOf", "oneOf"):
            for option in schema.get(key, []):
                ot = _schema_type(option)
                if ot and ot != "null":
                    return ot
    return t


def _json_value(value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"invalid JSON: {exc}") from None


def build_schema_parser(tool: Any) -> argparse.ArgumentParser:
    schema = tool.input_schema or {}
    props: dict[str, Any] = schema.get("properties", {}) or {}
    required = set(schema.get("required", []) or [])
    parser = argparse.ArgumentParser(prog=f"axk {tool.name}", description=tool.description or tool.name)
    for name, prop in props.items():
        flags = [f"--{name}"]
        if "_" in name:
            flags.append(f"--{name.replace('_', '-')}")
        kwargs: dict[str, Any] = {"dest": name, "help": prop.get("description") or prop.get("title")}
        t = _schema_type(prop)
        if t == "boolean":
            kwargs["action"] = argparse.BooleanOptionalAction
        elif t == "integer":
            kwargs["type"] = int
        elif t == "number":
            kwargs["type"] = float
        elif t == "array":
            kwargs["nargs"] = "+"
            item_t = _schema_type(prop.get("items", {}) or {})
            kwargs["type"] = {"integer": int, "number": float}.get(item_t, str)
        elif t == "object":
            kwargs["type"] = _json_value
        else:
            kwargs["type"] = str
        if name in required:
            kwargs["required"] = True
        parser.add_argument(*flags, **kwargs)
    return parser


def coerce_arguments(arguments: dict[str, Any], tool: Any | None) -> dict[str, Any]:
    """Adapt CLI-produced scalars to the server's declared property types (e.g. id as int or str)."""
    if tool is None:
        return arguments
    props = (tool.input_schema or {}).get("properties", {}) or {}
    out: dict[str, Any] = {}
    for key, value in arguments.items():
        t = _schema_type(props.get(key, {}) or {})
        if t == "string" and isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        elif t == "integer" and isinstance(value, str):
            try:
                value = int(value)
            except ValueError:
                raise CliError(f"--{key.replace('_', '-')} must be an integer", EXIT_USAGE) from None
        elif t == "array" and _schema_type((props.get(key) or {}).get("items") or {}) != "string":
            value = _json_items(key, value)
        out[key] = value
    return out


def _json_items(key: str, values: Any) -> list[Any]:
    """Arrays of objects (e.g. knowledge_remember_many --items) take JSON: one array, or one object
    per repeated option."""
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        return values
    items: list[Any] = []
    for text in values:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            raise CliError(f"--{key.replace('_', '-')} takes JSON (an array or one object per option)", EXIT_USAGE) from None
        items.extend(parsed if isinstance(parsed, list) else [parsed])
    return items


# ---------------------------------------------------------------------------
# Connection


def _leaf_exceptions(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        leaves: list[BaseException] = []
        for inner in exc.exceptions:
            leaves.extend(_leaf_exceptions(inner))
        return leaves
    return [exc]


def _describe(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


async def run_session(url: str, action) -> Any:
    import httpx2
    from mcp import Client, MCPError
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    try:
        timeout_s = float(os.environ.get("KG_TIMEOUT") or 60)
    except ValueError:
        raise CliError("KG_TIMEOUT must be a number of seconds", EXIT_CONNECT) from None
    http = create_mcp_http_client(
        headers={"X-KG-Client": os.getenv("KG_CLIENT", socket.gethostname()[:64]),
                 "X-KG-Agent": os.getenv("KG_AGENT", "axk-cli")},
        timeout=httpx2.Timeout(timeout_s, connect=min(timeout_s, 10.0)),
    )
    # The transport turns HTTP failures into generic JSON-RPC errors; remember the status for reporting.
    http_status: list[int] = []

    async def record_status(response: httpx2.Response) -> None:
        if response.status_code >= 400:
            http_status.append(response.status_code)

    http.event_hooks["response"].append(record_status)
    connected = False
    try:
        async with http:
            transport = streamable_http_client(url, http_client=http)
            async with Client(transport, cache=None, read_timeout_seconds=timeout_s) as client:
                connected = True
                return await action(client)
    except CliError:
        raise
    except BaseException as exc:  # noqa: BLE001 - mapped to exit codes below
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        leaves = _leaf_exceptions(exc)
        for leaf in leaves:
            if isinstance(leaf, (CliError, SystemExit, KeyboardInterrupt)):
                raise leaf from None
        if http_status and http_status[-1] == 403:
            raise CliError(f"HTTP 403 from {url}: client outside the server's LAN or sent an Origin header", EXIT_CONNECT) from None
        for leaf in leaves:
            if isinstance(leaf, MCPError):
                if not connected:
                    status = f" (HTTP {http_status[-1]})" if http_status else ""
                    raise CliError(f"MCP handshake with {url} failed: {leaf.message}{status}", EXIT_CONNECT) from None
                raise CliError(leaf.message, EXIT_TOOL, code=leaf.code, data=leaf.data) from None
        for leaf in leaves:
            if isinstance(leaf, httpx2.HTTPError):
                raise CliError(f"cannot reach {url}: {_describe(leaf)}", EXIT_CONNECT) from None
        raise CliError("; ".join(_describe(leaf) for leaf in leaves), EXIT_CONNECT, url=url) from None


async def list_all_tools(client) -> list[Any]:
    tools: list[Any] = []
    cursor = None
    while True:
        page = await client.list_tools(cursor=cursor)
        tools.extend(page.tools)
        cursor = page.next_cursor
        if not cursor:
            return tools


def result_payload(result: Any) -> Any:
    if result.structured_content is not None:
        return result.structured_content
    texts: list[Any] = []
    others: list[Any] = []
    for block in result.content:
        if getattr(block, "type", None) == "text":
            try:
                texts.append(json.loads(block.text))
            except json.JSONDecodeError:
                texts.append(block.text)
        else:
            others.append(block.model_dump(mode="json", by_alias=True, exclude_none=True))
    items = texts + others
    if not items:
        return None
    return items[0] if len(items) == 1 else items


def tool_to_json(tool: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"name": tool.name}
    if tool.description:
        out["description"] = tool.description
    out["inputSchema"] = tool.input_schema
    if tool.output_schema is not None:
        out["outputSchema"] = tool.output_schema
    return out


def error_body(payload: Any) -> dict[str, Any] | None:
    """WO-06: the server's {code, message, retryable, next}; the MCP SDK prefixes the text with
    "Error executing tool <name>: "."""
    if not isinstance(payload, str) or "{" not in payload:
        return None
    try:
        body = json.loads(payload[payload.index("{") :])
    except json.JSONDecodeError:
        return None
    return body if isinstance(body, dict) and {"code", "message"} <= body.keys() else None


async def call(client, name: str, arguments: dict[str, Any], tools: list[Any] | None = None) -> Any:
    if tools is None:
        tools = await list_all_tools(client)
    tool = next((t for t in tools if t.name == name), None)
    if tool is None:
        raise CliError(f"unknown tool: {name}", EXIT_USAGE, available=sorted(t.name for t in tools))
    result = await client.call_tool(name, coerce_arguments(arguments, tool))
    payload = result_payload(result)
    if result.is_error:
        body = error_body(payload)
        if body:
            detail = {k: v for k, v in body.items() if k != "message"}
            raise CliError(body["message"], EXIT_TOOL, tool=name, **detail)
        message = payload if isinstance(payload, str) else "tool returned an error"
        raise CliError(message, EXIT_TOOL, tool=name, result=payload if not isinstance(payload, str) else None)
    return payload


def read_stdin_json() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    return parse_json_object(sys.stdin.read())


def parse_json_object(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CliError(f"invalid JSON arguments: {exc}", EXIT_USAGE) from None
    if not isinstance(value, dict):
        raise CliError("JSON arguments must be an object", EXIT_USAGE)
    return value


# ---------------------------------------------------------------------------
# Entry point


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    url = os.environ.get("KG_URL") or DEFAULT_URL
    parser = build_parser()
    import enrollment
    known = set(COMMANDS) | set(enrollment.COMMANDS) | {"call", "tools", "scope", "recall", "remember", "audit"}

    try:
        if argv and not argv[0].startswith("-") and argv[0] not in known:
            return _run_discovered(url, argv[0], argv[1:])

        ns = parser.parse_args(argv)
        if ns.command == "audit":
            args = _pick(ns, "space", "limit", "offset")
            emit(asyncio.run(run_session(url, lambda c: call(c, "knowledge_audit", args))))
            return 0
        if ns.command in enrollment.COMMANDS:
            try:
                emit(enrollment.run(ns, url, sys.modules[__name__]))
            except (OSError, ValueError) as exc:
                raise CliError(str(exc), EXIT_USAGE) from None
            return 0
        if ns.command in ("scope", "recall", "remember"):
            from workflow import scope, safe_record
            try:
                spaces = scope()
                if ns.command == "remember":
                    safe_record(_pick(ns, *RECORD_FIELDS))
                    if spaces:
                        _remember_space(ns, spaces)
                elif ns.command == "recall":
                    safe_record({"query": ns.query})
            except (OSError, ValueError) as exc:
                raise CliError(str(exc), EXIT_USAGE) from None
            if not spaces:
                raise CliError("No registered knowledge scope", EXIT_USAGE)
            if ns.command == "scope":
                emit(dict(primary=spaces[0], spaces=spaces))
                return 0

            async def scoped(client):
                if ns.command == "remember":
                    args = _pick(ns, *RECORD_FIELDS, "replaces", "revision")
                    return await call(client, "knowledge_remember", dict(space=spaces[0], **args))
                tools = await list_all_tools(client)
                available = (await call(client, "space_list", {}, tools))["result"]
                selected = [s for s in spaces if s in available]
                if not selected:
                    raise CliError("No accessible mapped spaces", EXIT_TOOL)
                args = _search_args(ns, selected)
                return dict(await call(client, "knowledge_search", args, tools), searched=selected)

            emit(asyncio.run(run_session(url, scoped)))
            return 0
        if ns.command == "tools":
            tools = asyncio.run(run_session(url, list_all_tools))
            emit([t.name for t in tools] if ns.names else [tool_to_json(t) for t in tools])
            return 0
        if ns.command == "call":
            arguments = parse_json_object(ns.json_args) if ns.json_args is not None else read_stdin_json()
            emit(asyncio.run(run_session(url, lambda c: call(c, ns.tool, arguments))))
            return 0
        tool_name, _, _, to_args = COMMANDS[ns.command]
        arguments = to_args(ns)
        emit(asyncio.run(run_session(url, lambda c: call(c, tool_name, arguments))))
        return 0
    except CliError as exc:
        extra = {k: v for k, v in exc.extra.items() if v is not None}
        return fail(str(exc), exc.exit_code, **extra)
    except KeyboardInterrupt:
        return fail("interrupted", 130)


def _run_discovered(url: str, name: str, rest: list[str]) -> int:
    async def action(client):
        tools = await list_all_tools(client)
        tool = next((t for t in tools if t.name == name), None)
        if tool is None:
            raise CliError(
                f"unknown command or tool: {name}",
                EXIT_USAGE,
                commands=sorted(set(COMMANDS) | {"call", "tools"}),
                tools=sorted(t.name for t in tools),
            )
        ns = build_schema_parser(tool).parse_args(rest)
        arguments = {k: v for k, v in vars(ns).items() if v is not None}
        return await call(client, name, arguments, tools)

    emit(asyncio.run(run_session(url, action)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
