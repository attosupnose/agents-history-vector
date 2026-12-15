"""Read-only MCP stdio adapter for the local conversation index.

This small adapter intentionally has no optional SDK or web-server dependency.
It speaks the widely supported 2025-11-25 MCP stdio lifecycle.
"""

import json
import os
import sqlite3
import sys

from . import __version__
from .agent_tools import index_health, investigate
from .config import load_config
from .search import context, read_message


INSTRUCTIONS = (
    "Use these read-only tools when a question depends on earlier agent conversations, "
    "decisions, fixes, or their outcomes. Start with investigate_history, then read full "
    "messages or context as needed. Check index_health for recent conversations. A final "
    "agent reply does not prove the user confirmed success; follow later feedback and dates."
)

TOOLS = [
    {
        "name": "investigate_history",
        "description": "Find past conversations, preferring the user's own words; return source citations, nearby messages, and late user/final exchanges. Read-only.",
        "inputSchema": {
            "type": "object", "properties": {
                "query": {"type": "string", "description": "Words or phrase to find"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 5},
                "since": {"type": "string", "description": "Inclusive ISO date/time"},
                "until": {"type": "string", "description": "Exclusive ISO date/time"},
                "engines": {"type": "array", "items": {"type": "string", "enum": ["codex", "claude", "zcode"]}},
                "machines": {"type": "array", "items": {"type": "string"}},
                "projects": {"type": "array", "items": {"type": "string"}},
            }, "required": ["query"], "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "read_history_message",
        "description": "Read a complete indexed message in Unicode chunks using id and next_start. Read-only.",
        "inputSchema": {
            "type": "object", "properties": {
                "id": {"type": "integer"}, "start": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50000, "default": 20000},
            }, "required": ["id"], "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "read_history_context",
        "description": "Read nearby text messages from the same session around an indexed message. Read-only.",
        "inputSchema": {
            "type": "object", "properties": {
                "id": {"type": "integer"},
                "radius": {"type": "integer", "minimum": 1, "maximum": 30, "default": 5},
            }, "required": ["id"], "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "history_index_health",
        "description": "Check last refresh, source states and import errors without a full database status scan. Read-only.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True},
    },
]


def call_tool(database, name, arguments):
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be an object")
    if name == "investigate_history":
        return investigate(database, arguments["query"], arguments.get("limit", 5),
                           arguments.get("since", ""), arguments.get("until", ""),
                           arguments.get("engines"), arguments.get("machines"),
                           arguments.get("projects"))
    if name == "read_history_message":
        return read_message(database, arguments["id"], arguments.get("start", 0),
                            arguments.get("limit", 20000))
    if name == "read_history_context":
        return context(database, arguments["id"], arguments.get("radius", 5), types=["text"])
    if name == "history_index_health":
        return index_health(database)
    raise LookupError("Unknown tool: " + str(name))


def dispatch(request, database):
    method = request.get("method")
    if method == "initialize":
        requested = request.get("params", {}).get("protocolVersion", "2025-11-25")
        version = requested if requested in {"2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"} else "2025-11-25"
        return {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "agents-memory", "version": __version__},
                "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        params = request.get("params", {})
        try:
            result = call_tool(database, params.get("name"), params.get("arguments", {}))
            return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                    "structuredContent": result}
        except (ValueError, TypeError, KeyError, LookupError, RuntimeError, OSError, sqlite3.Error) as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    raise LookupError("Unknown method: " + str(method))


def main():
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    database = load_config(os.environ.get("AGENT_LOGS_CONFIG"))["database"]
    for line in sys.stdin:
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("JSON-RPC request must be an object")
            if "id" not in request:
                continue  # notification
            if request.get("jsonrpc") != "2.0":
                raise ValueError("Expected JSON-RPC 2.0")
            try:
                result = dispatch(request, database)
                response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
            except LookupError as exc:
                response = {"jsonrpc": "2.0", "id": request["id"],
                            "error": {"code": -32601, "message": str(exc)}}
            except (ValueError, TypeError) as exc:
                response = {"jsonrpc": "2.0", "id": request["id"],
                            "error": {"code": -32602, "message": str(exc)}}
        except (ValueError, TypeError) as exc:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": str(exc)}}
        sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
