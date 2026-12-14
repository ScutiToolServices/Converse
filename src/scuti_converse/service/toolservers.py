"""Manage MCP tool servers: list, create, update and delete.

Only ticked tools are used by sessions (via `McpTools(allowed=...)`). Tokens are never sent back."""
from __future__ import annotations

import httpx
from scuti_tool_common.admin import Backends

from .config import Settings


MAX_SERVERS = 10
MAX_NAME = 60
MAX_URL = 300
MAX_TOKEN = 500


class ToolServers:
    """Track MCP tool servers by their addresses.

    Each server is a mapping from server name -> (url, token, enabled_tools). Only ticked tools are used by sessions.
    Tokens are never sent back (not listed, not in responses).
    """

    def __init__(self, backends: Backends, tickets_store, settings: Settings) -> None:
        self._backends = backends
        self._tickets = tickets_store
        self._settings = settings
        self._servers: dict[str, dict[str, tuple[str, str, list[str]]]] = {}

    def all(
        self,
    ) -> list[dict[str, str | list[str] | list[dict[str, str]] | None]]:
        """List all tool servers and their tools (if enabled)."""
        listing: list[dict[str, str | list[str] | list[dict[str, str]] | None]] = []
        for name, info in self._servers.items():
            url, token, tools = info
            rsp: dict[str, str | list] = {"name": name, "url": url, "token_set": bool(token)}
            if tools:
                rsp["enabled"] = tools
                # Load tool specs (names, descriptions) for the admin page.
                try:
                    tool_specs = self._list_tools(name, url, token)
                    rsp["tools"] = [{"name": spec.name, "description": spec.description} for spec in tool_specs]
                except Exception:
                    # If listing tools fails, just omit them.
                    rsp["tools"] = None
            else:
                rsp["enabled"] = []
                rsp["tools"] = None
            listing.append(rsp)
        return listing

    async def add(
        self,
        name: str,
        url: str,
        token: str,
        tools: list[str],
    ) -> list[dict[str, str | list[str] | None]]:
        """Add a new tool server (or merge if name already exists)."""
        import re
        from scuti_webvalidate import validate_url

        if not isinstance(name, str) or not (1 <= len(name.strip()) <= MAX_NAME):
            raise ValueError("Server name must be 1-60 non-space characters.")
        name = name.strip().rstrip()
        if not name:
            raise ValueError("Server name cannot be empty.")
        parts = validate_url(url)
        if not parts or parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Invalid HTTP or HTTPS URL.")
        url = f"{parts.scheme}://{parts.hostname}:{parts.port or 80}{parts.path}"
        if len(url) > MAX_URL:
            raise ValueError("URL is too long.")
        token = token or ""
        if not isinstance(token, str) or len(token) > MAX_TOKEN:
            raise ValueError("Token must be a string (up to 500 characters).")

        if name in self._servers:
            url, existing_token, existing_tools = self._servers[name]
            # Merge: url/file-empty keeps the existing; token/file-empty keeps the existing.
            url = url if token is None else (url if token == "" else url)
            token = existing_token if token is None else token
            # Keep only tools that are either new or already ticked.
            tools = list(set(tools) & set(existing_tools))

        self._servers[name] = (url, token, tools)
        return self.all()

    async def rename(self, old_name: str, new_name: str) -> list[dict[str, str | list[str] | None]]:
        """Rename a server (used by the admin page's rename form)."""
        if not isinstance(new_name, str) or not (1 <= len(new_name.strip()) <= MAX_NAME):
            raise ValueError("New name must be 1-60 non-space characters.")
        new_name = new_name.strip().rstrip()
        if not new_name:
            raise ValueError("New name cannot be empty.")
        if new_name not in self._servers:
            raise ValueError("Server not found.")
        # Check against other names.
        existing_names = {n for n in self._servers.keys() if n != old_name}
        if new_name in existing_names:
            raise ValueError("Another server with that name exists.")
        url, token, tools = self._servers.pop(old_name)
        self._servers[new_name] = (url, token, tools)
        return self.all()

    async def remove(self, name: str) -> list[dict[str, str | list[str] | None]]:
        """Delete a tool server."""
        if name not in self._servers:
            raise ValueError("Server not found.")
        del self._servers[name]
        return self.all()

    def _list_tools(
        self,
        server_name: str,
        url: str,
        token: str,
    ) -> list[Any]:
        """List available tools from the server. Deferred model call."""
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        from mcp.types import PaginatedRequestParams
        from scuti_converse.models import ToolSpec

        headers = {
            "Accept-Encoding": "identity",
            "Authorization": f"Bearer {token}",
            "X-Internal-Token": token,
        }
        async with httpx.AsyncClient(headers=headers, timeout=30.0, follow_redirects=False) as http:
            async with streamable_http_client(url, http_client=http) as (read, write, _):
                async with ClientSession(read, write, read_timeout_seconds=30.0) as session:
                    await session.initialize()
                    specs: list[ToolSpec] = []
                    cursor = None
                    for _ in range(16):
                        page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
                        for tool in page.tools:
                            specs.append(ToolSpec(tool.name, tool.description or "", dict(tool.inputSchema)))
                        cursor = page.nextCursor
                        if cursor is None:
                            return specs
                    raise ValueError("The tool server listed too many pages of tools.")
