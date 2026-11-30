"""Stdlib JSON-RPC 2.0 MCP stdio server (at5-forge-mcp) exposing the 6 forge tools."""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from at5_forge import __version__
from at5_forge.mcp.tools import TOOL_DEFINITIONS, dispatch_tool

_PROTOCOL_VERSION = "2024-11-05"


def _jsonrpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class MCPServer:
    """Stateless JSON-RPC 2.0 handler implementing MCP tools/list and tools/call."""

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = str(req.get("method", ""))
        has_id = "id" in req
        req_id = req.get("id")
        params = req.get("params")
        if not isinstance(params, dict):
            params = {}

        if method == "initialize":
            return _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": _PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "at5-preset-forge", "version": __version__},
                },
            )
        if method in ("notifications/initialized", "notifications/cancelled"):
            return None
        if method == "ping":
            return _jsonrpc_ok(req_id, {}) if has_id else None
        if method == "tools/list":
            return _jsonrpc_ok(req_id, {"tools": TOOL_DEFINITIONS})
        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            raw_args = params.get("arguments")
            args = raw_args if isinstance(raw_args, dict) else {}
            try:
                res = dispatch_tool(tool_name, args)
                return _jsonrpc_ok(
                    req_id,
                    {"content": [{"type": "text", "text": json.dumps(res, indent=2)}], "isError": False},
                )
            except Exception as exc:
                return _jsonrpc_ok(
                    req_id,
                    {"content": [{"type": "text", "text": json.dumps({"error": str(exc)})}], "isError": True},
                )
        if not has_id:
            return None
        return _jsonrpc_err(req_id, -32601, f"Method not found: {method!r}")


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Run NDJSON / optional Content-Length JSON-RPC 2.0 loop over stdio."""
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    server = MCPServer()

    while True:
        line = in_stream.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue

        use_lsp_frame = False
        if stripped.lower().startswith("content-length:"):
            use_lsp_frame = True
            length = int(stripped.split(":", 1)[1].strip())
            while True:
                hdr = in_stream.readline()
                if not hdr or hdr.strip() == "":
                    break
            raw_payload = in_stream.read(length)
        else:
            raw_payload = stripped

        try:
            req = json.loads(raw_payload)
        except json.JSONDecodeError as exc:
            resp: dict[str, Any] | None = _jsonrpc_err(None, -32700, f"Parse error: {exc}")
        else:
            if isinstance(req, dict):
                resp = server.handle_request(req)
            else:
                resp = _jsonrpc_err(None, -32600, "Invalid Request: expected JSON object")

        if resp is not None:
            encoded = json.dumps(resp)
            if use_lsp_frame:
                byte_len = len(encoded.encode("utf-8"))
                out_stream.write(f"Content-Length: {byte_len}\r\n\r\n{encoded}")
            else:
                out_stream.write(encoded + "\n")
            out_stream.flush()
    return 0


def main() -> int:
    """Console script entrypoint for at5-forge-mcp."""
    return serve_stdio()


if __name__ == "__main__":
    raise SystemExit(main())
