#!/usr/bin/env python3
"""serve_http.py — remote-transport entrypoint for proton-mcp.

This is the ONLY new server code in the remote migration. It imports the
unmodified `server` object from proton_mcp.py and runs it over streamable
HTTP instead of stdio. Do NOT edit proton_mcp.py to make this work.

Place this file in the SAME directory as proton_mcp.py (so the import and the
signature/.env self-discovery paths resolve identically).

Environment:
  MCP_BIND_HOST   default 127.0.0.1  (NEVER set to 0.0.0.0 — Caddy is the edge)
  MCP_BIND_PORT   default 8000
  MCP_PATH        default /mcp

Run:  python3 serve_http.py
"""
from __future__ import annotations

import os

# Import the already-built FastMCP instance with all 31 tools registered.
from proton_mcp import server

HOST = os.environ.get("MCP_BIND_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_BIND_PORT", "8000"))
PATH = os.environ.get("MCP_PATH", "/mcp")

# FastMCP (mcp.server.fastmcp) exposes a `settings` object for transport config.
# If the installed version names these differently, adjust ONLY here — never in
# proton_mcp.py. Verify attribute names against the installed package before run.
server.settings.host = HOST
server.settings.port = PORT
server.settings.streamable_http_path = PATH

# Optional tool allowlist: if MCP_TOOL_PREFIXES is set (comma-separated), only
# tools whose names start with one of those prefixes are exposed. Used to hide
# backends that aren't provisioned on this host (e.g. drive__/pass__/vpn__ when
# only hydroxide mail is set up). Unset = expose everything.
_prefixes = os.environ.get("MCP_TOOL_PREFIXES", "").strip()
if _prefixes:
    _allowed = tuple(p.strip() for p in _prefixes.split(",") if p.strip())
    try:
        _tools = server._tool_manager._tools  # dict[name -> Tool]
        _removed = [n for n in list(_tools) if not n.startswith(_allowed)]
        for _n in _removed:
            del _tools[_n]
        print(f"tool filter: kept {len(_tools)} (prefixes {_allowed}), removed {len(_removed)}: {_removed}")
    except Exception as _e:  # pragma: no cover - defensive against SDK internals
        print(f"tool filter FAILED ({_e}); exposing all tools")

if __name__ == "__main__":
    # transport="streamable-http" is required for remote custom connectors.
    server.run(transport="streamable-http")
