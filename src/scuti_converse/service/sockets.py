"""WebSocket connections for live conversation.

Clients connect via `/ws?ticket=...` (browsers) or `/api/converse` (programs with a token). The socket sends JSON events and
binary audio, receives PCM frames.

Close codes:
- 1008: Forbidden (invalid ticket or format)
- 1013: Service Unavailable (max sessions reached)
- 1009: Payload Too Large (frame exceeds max_frame_bytes)
- 1000: Normal Closure
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import PaginatedRequestParams
from starlette.requests import Request as StarletteRequest
from starlette.websockets import WebSocket as StarletteWebSocket
from starlette.websockets import WebSocketDisconnect

from scuti_tool_common.admin import Backends
from scuti_tool_common.identity import owner_from_context

from .backend import _Factory
from .config import SessionOptions
from .tickets import TicketStore
from .toolservers import ToolServers

if TYPE_CHECKING:
    from scuti_converse import Session


class _SessionManager:
    """Manage open sessions.

    Sessions are tied to a slot index (returned from init_session). A session is closed when the client disconnects or on
    idle timeout or when session max elapsed.
    """

    def __init__(
        self,
        factory: _Factory,
        tool_servers: ToolServers,
        settings: SessionOptions,
    ) -> None:
        self._factory = factory
        self._tool_servers = tool_servers
        self._options = settings
        self._sessions: dict[int, tuple[Session, asyncio.Future[None]]] = {}
        self._lock = asyncio.Lock()

    async def add_session(self, slot_id: int, session: Session) -> None:
        """Add a session; the caller is responsible for closing it."""
        self._sessions[slot_id] = session, asyncio.Future()

    async def remove_session(self, slot_id: int) -> None:
        """Close the session if it still exists."""
        existing = self._sessions.get(slot_id)
        if existing:
            session, _ = existing
            async with self._lock:
                del self._sessions[slot_id]
            await session.close()

    async def max_sessions_exceeded(self, owner: str) -> bool:
        """Check if the owner has reached max concurrent sessions."""
        owned = sum(1 for (_, sess) in self._sessions.values() if sess and sess._owner == owner)
        return owned >= self._options.max_sessions
