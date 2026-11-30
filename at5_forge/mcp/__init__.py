"""Model Context Protocol (MCP) stdio JSON-RPC 2.0 server package."""

from __future__ import annotations

from at5_forge.mcp.server import MCPServer, main, serve_stdio
from at5_forge.mcp.tools import TOOL_DEFINITIONS, dispatch_tool

__all__ = [
    "MCPServer",
    "TOOL_DEFINITIONS",
    "dispatch_tool",
    "main",
    "serve_stdio",
]
