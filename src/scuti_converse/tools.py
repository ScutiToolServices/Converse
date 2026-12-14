"""The MCP tool source: tools from one MCP server over streamable HTTP.

``mcp`` is imported inside the methods only, so the package works without the
``tools`` extra until an MCP source is actually used.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Sequence
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx

from .connectors import _bound_reply
from .errors import _SafeEngineFailed as EngineFailed
from .models import ToolSpec


class McpTools:
    """A ``ToolSource`` over one MCP server (streamable HTTP, ``mcp`` SDK).

    ``allowed=None`` lists every tool the server offers; otherwise only those
    names are listed and any other call is refused. The token goes as both
    ``Authorization: Bearer`` and ``X-Internal-Token`` (our tool services read
    the latter), and the owner goes as ``X-Requester-Username`` when it is not
    empty. ``call`` returns the text parts of the result; an error result or any
    failure raises :class:`EngineFailed`.
    """

    def __init__(
        self,
        url: str,
        token: str = "",
        *,
        allowed: Collection[str] | None = None,
        timeout_s: float = 30,
    ) -> None:
        self._url = url
        self._token = token
        self._allowed = set(allowed) if allowed is not None else None
        self._timeout_s = timeout_s

    def _headers(self, owner: str = "") -> dict[str, str]:
        headers: dict[str, str] = {}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
            headers["X-Internal-Token"] = self._token
        if owner:
            headers["X-Requester-Username"] = owner
        return headers

    @asynccontextmanager
    async def _session(self, owner: str):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        headers = {"Accept-Encoding": "identity", **self._headers(owner)}
        async with asyncio.timeout(self._timeout_s), httpx.AsyncClient(
            headers=headers, timeout=self._timeout_s, follow_redirects=False,
            event_hooks={"response": [_bound_reply]},
        ) as http:
            async with streamable_http_client(self._url, http_client=http) as (read, write, _):
                async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=self._timeout_s)) as session:
                    await session.initialize()
                    yield session

    async def tools(self, owner: str) -> Sequence[ToolSpec]:
        """List the server's tools, filtered by ``allowed``."""
        try:
            from mcp.types import PaginatedRequestParams

            specs: list[ToolSpec] = []
            cursor = None
            async with self._session(owner) as session:
                for _ in range(16):
                    page = await session.list_tools(params=PaginatedRequestParams(cursor=cursor))
                    for tool in page.tools:
                        if self._allowed is not None and tool.name not in self._allowed:
                            continue
                        if len(specs) >= 256:
                            raise EngineFailed("The tool server listed too many tools.")
                        specs.append(ToolSpec(tool.name, tool.description or "", dict(tool.inputSchema)))
                    cursor = page.nextCursor
                    if cursor is None:
                        return specs
                raise EngineFailed("The tool server listed too many pages of tools.")
        except ImportError:
            raise EngineFailed("Install scuti-converse[tools] to use an MCP tool server.") from None
        except EngineFailed:
            raise
        except Exception:
            raise EngineFailed("The tool server could not list its tools.") from None

    async def call(self, name: str, arguments: dict, owner: str) -> str:
        """Call one tool and return the text parts of its result."""
        if self._allowed is not None and name not in self._allowed:
            raise EngineFailed("That tool is not enabled.")
        try:
            async with self._session(owner) as session:
                result = await session.call_tool(name, arguments)
        except ImportError:
            raise EngineFailed("Install scuti-converse[tools] to use an MCP tool server.") from None
        except Exception:
            raise EngineFailed("The tool could not run. The tool server may be down.") from None
        if result.isError:
            raise EngineFailed("The tool ran and reported a failure.")
        return "\n".join(piece.text for piece in result.content if piece.type == "text" and piece.text)
