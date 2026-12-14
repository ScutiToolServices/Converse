"""The MCP tool servers saved on the admin page. Only ticked tools reach a conversation."""
from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import urlsplit

from scuti_tool_common.runtime import load, replace

from scuti_converse import EngineFailed, McpTools, ToolSpec

MAX_SERVERS = 10
MAX_NAME = 64
MAX_URL = 300
MAX_TOKEN = 500
MAX_ENABLED = 256
_LIST_TIMEOUT_S = 10


class ToolServerStore:
    """``{name: {"url", "token", "enabled"}}`` in one JSON file.

    shortcut: the token is stored in clear text because it must be sent as it is, as ToolCommon does for
    model servers. Upgrade to a secret store if the host is shared.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = asyncio.Lock()

    async def all(self) -> dict[str, dict]:
        return await asyncio.to_thread(load, self._path)

    async def save(self, name: str, url: object, token: object, enabled: object) -> None:
        """`token` None keeps the saved one, but never carries it to a different address."""
        name = name.strip()
        if not 1 <= len(name) <= MAX_NAME or not name.isprintable():
            raise ValueError(f"The name takes 1 to {MAX_NAME} characters.")
        url = _address(url)
        if token is not None and not (isinstance(token, str) and len(token) <= MAX_TOKEN
                                      and token.isascii() and (not token or token.isprintable())):
            raise ValueError("That token is not valid.")
        if (not isinstance(enabled, list) or len(enabled) > MAX_ENABLED
                or not all(isinstance(tool, str) and len(tool) <= 200 for tool in enabled)):
            raise ValueError("Send the ticked tools as a list of names.")
        async with self._lock:
            servers = await self.all()
            old = servers.get(name)
            if old is None and len(servers) >= MAX_SERVERS:
                raise ValueError(f"At most {MAX_SERVERS} tool servers.")
            if token is None:
                token = old["token"] if old and old["url"] == url else ""
            servers[name] = {"url": url, "token": token, "enabled": sorted(set(enabled))}
            await asyncio.to_thread(replace, self._path, servers)

    async def delete(self, name: str) -> None:
        async with self._lock:
            servers = await self.all()
            if servers.pop(name, None) is not None:
                await asyncio.to_thread(replace, self._path, servers)

    async def listing(self) -> list[dict]:
        """What the admin page shows: each server's tools, asked for now. Tokens are never included."""

        async def row(name: str, server: dict) -> dict:
            tools, error = None, None
            try:
                specs = await McpTools(server["url"], server["token"], timeout_s=_LIST_TIMEOUT_S).tools("")
                tools = [{"name": spec.name, "description": spec.description} for spec in specs]
            except EngineFailed as failed:
                error = str(failed)
            return {"name": name, "url": server["url"], "has_token": bool(server["token"]),
                    "enabled": server["enabled"], "tools": tools, "error": error}

        return list(await asyncio.gather(*(row(name, server) for name, server in (await self.all()).items())))


class SavedTools:
    """One conversation's ``ToolSource``: reads the saved servers each turn, so a tick applies to the next one."""

    def __init__(self, store: ToolServerStore, timeout_s: float) -> None:
        self._store = store
        self._timeout_s = timeout_s
        self._routes: dict[str, McpTools] = {}

    async def tools(self, owner: str) -> Sequence[ToolSpec]:
        servers = [server for server in (await self._store.all()).values() if server["enabled"]]

        def source(server: dict, timeout_s: float) -> McpTools:
            return McpTools(server["url"], server["token"], allowed=server["enabled"], timeout_s=timeout_s)

        # Shorter than the session's own limit, so a silent server cannot empty the whole catalog.
        list_timeout = min(_LIST_TIMEOUT_S, self._timeout_s) * 0.9
        listed = await asyncio.gather(*(source(server, list_timeout).tools(owner) for server in servers),
                                      return_exceptions=True)
        specs: list[ToolSpec] = []
        self._routes = {}
        for server, found in zip(servers, listed):
            if isinstance(found, BaseException):
                continue  # one server being down must not take the others' tools away
            caller = source(server, self._timeout_s)
            for spec in found:
                if spec.name not in self._routes:
                    self._routes[spec.name] = caller
                    specs.append(spec)
        return specs

    async def call(self, name: str, arguments: dict, owner: str) -> str:
        source = self._routes.get(name)
        if source is None:
            raise EngineFailed("That tool is not enabled.")
        return await source.call(name, arguments, owner)


def _address(url: object) -> str:
    if not isinstance(url, str):
        raise ValueError("Enter the server's address.")
    url = url.strip()
    try:
        parts = urlsplit(url)
        parts.port  # validate the port when present
    except ValueError:
        raise ValueError("That address is not valid.") from None
    if (len(url) > MAX_URL or parts.scheme not in ("http", "https") or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment):
        raise ValueError("Enter an HTTP or HTTPS address with no username, query or fragment.")
    return url
