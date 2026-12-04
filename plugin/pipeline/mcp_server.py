"""PreCheck's tools as an MCP server (stdio), so an agent calls them as tools rather than through a shell.

    precheck mcp          (what the plugin's .mcp.json starts; Claude Code then lists mcp__...__fit_check etc.)

The tools are the ones in pipeline/tools.py, with the same arguments and answers; this module only speaks the Model
Context Protocol's transport: one JSON-RPC 2.0 message per line on stdin and stdout. It answers `initialize`, `ping`,
`tools/list` and `tools/call`, ignores notifications, and refuses any other method. Nothing else ever reaches stdout:
PyLabRobot's prints, and anything else a tool prints, go to stderr, where the client logs them.

A tool that fails answers with `isError: true` and the reason, so the agent can correct the call; an unknown tool or
malformed arguments are protocol errors. `initialize` echoes the protocol version the client asks for: the server
uses only what every version has (tools, text content).

It is written against the protocol rather than the `mcp` package so the plugin needs nothing beyond its own
dependencies.
"""

import json
import sys
from typing import Any, Dict, Optional, TextIO

from pipeline import tools

SERVER = {"name": "precheck", "version": "0.1.0"}
FALLBACK_VERSION = "2025-06-18"
INSTRUCTIONS = (
    "PreCheck's tools for checking a liquid-handling protocol for the lab's Hamilton STARlet. Protocols, plans and "
    "decks are named by path, relative to the working folder Claude Code started in (where precheck writes "
    "drafts/, healed/, decks/). Read the precheck skill for when to use each tool. The full check-and-repair of a "
    "protocol (minutes long) is not a tool: run `precheck --protocol <ir> --heal --yes` in the shell.")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602


def _error(mid: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _result(mid: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def handle(msg: Any) -> Optional[Dict[str, Any]]:
    """The reply to one message, or None for a notification (or a response the client sent)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(msg.get("id") if isinstance(msg, dict) else None, INVALID_REQUEST, "not a JSON-RPC 2.0 message")
    if "method" not in msg:
        return None  # a response to something we never asked: nothing to say
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None  # notifications/initialized, notifications/cancelled, ...
    if method == "initialize":
        version = params.get("protocolVersion")
        return _result(mid, {"protocolVersion": version if isinstance(version, str) else FALLBACK_VERSION,
                             "capabilities": {"tools": {"listChanged": False}},
                             "serverInfo": SERVER, "instructions": INSTRUCTIONS})
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        return _result(mid, {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.params}
                                       for t in tools.TOOLS.values()]})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in tools.TOOLS:
            return _error(mid, INVALID_PARAMS, f"no tool {name!r}; tools: {', '.join(tools.TOOLS)}")
        if not isinstance(args, dict):
            return _error(mid, INVALID_PARAMS, "arguments must be an object")
        try:
            answer = tools.call(name, args)
            text, failed = json.dumps(answer, indent=2, default=str), False
        except Exception as e:  # the tool's own failure: the agent reads it and corrects the call
            text, failed = json.dumps({"error": f"{type(e).__name__}: {e}"}), True
        return _result(mid, {"content": [{"type": "text", "text": text}], "isError": failed})
    return _error(mid, METHOD_NOT_FOUND, f"method {method!r} is not supported")


def serve(stdin: TextIO = sys.stdin, stdout: Optional[TextIO] = None) -> int:
    """Read messages from `stdin` until it closes, answering each on `stdout`."""
    out = stdout or sys.stdout
    sys.stdout = sys.stderr  # from here on, only this loop writes to the protocol stream

    def send(reply: Dict[str, Any]) -> None:
        out.write(json.dumps(reply) + "\n")
        out.flush()

    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            send(_error(None, PARSE_ERROR, "not JSON"))
            continue
        for m in msg if isinstance(msg, list) else [msg]:  # a batch (older protocol versions)
            reply = handle(m)
            if reply is not None:
                send(reply)
    return 0
