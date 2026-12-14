"""One WebSocket, one conversation: audio and events both ways, within the service's limits."""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import fields

from scuti_tool_common.admin import Usage
from starlette.websockets import WebSocket, WebSocketDisconnect

from scuti_converse import EnergyVad, Session, SessionOptions

from .toolservers import SavedTools, ToolServerStore

_OPTION_NAMES = tuple(field.name for field in fields(SessionOptions))


class _Cached:
    """The session asks for its options on every 30 ms frame; the settings file is read once a second."""

    def __init__(self, settings) -> None:
        self._settings = settings
        self._read_at: float | None = None

    def options(self) -> SessionOptions:
        self._refresh()
        return self._options

    def threshold(self) -> float:
        self._refresh()
        return self._threshold

    def _refresh(self) -> None:
        now = time.monotonic()
        if self._read_at is None or now - self._read_at >= 1.0:
            self._options = SessionOptions(**{name: getattr(self._settings, name) for name in _OPTION_NAMES})
            self._threshold = self._settings.vad_threshold
            self._read_at = now


class Talk:
    """Runs conversations and keeps count of them. It holds no conversation logic: that is ``Session``."""

    def __init__(self, settings, models, tools: ToolServerStore, usage: Usage) -> None:
        self._settings = settings
        self._models = models
        self._tools = tools
        self._usage = usage
        self.active = 0

    async def refuse(self, socket: WebSocket) -> None:
        # Accept first: a browser only sees the close code of an accepted socket.
        await socket.accept()
        await socket.close(1008)

    async def run(self, socket: WebSocket, owner: str) -> None:
        await socket.accept()
        if self.active >= self._settings.max_sessions:
            await socket.close(1013)
            return
        self.active += 1
        try:
            async with self._usage.track(owner, "talk"):
                await self._converse(socket, owner)
        except (WebSocketDisconnect, RuntimeError, OSError):
            pass  # the client went away while something was being sent
        finally:
            self.active -= 1

    async def _converse(self, socket: WebSocket, owner: str) -> None:
        sending = asyncio.Lock()  # the turn and the voice detector both send

        async def send_json(event: dict) -> None:
            async with sending:
                await socket.send_json(event)

        async def send_bytes(audio: bytes) -> None:
            async with sending:
                await socket.send_bytes(audio)

        cached = _Cached(self._settings)
        transcriber, chat, speaker = await self._models.connectors()
        session = Session(
            transcriber, chat, speaker, vad=EnergyVad(cached.threshold), send_json=send_json,
            send_bytes=send_bytes, tools=[SavedTools(self._tools, self._settings.tool_timeout_s)],
            options=cached.options, owner=owner,
        )
        try:
            await send_json({"type": "ready"})
            await self._receive(socket, session, send_json)
        finally:
            await session.close()

    async def _receive(self, socket: WebSocket, session: Session, send_json) -> None:
        clock = asyncio.get_running_loop().time
        deadline = clock() + self._settings.session_max_s
        while True:
            left = deadline - clock()
            idle = self._settings.idle_s
            try:
                async with asyncio.timeout(max(0.0, min(idle, left))):
                    message = await socket.receive()
            except TimeoutError:
                text = ("The conversation reached its time limit." if left <= idle
                        else "No audio arrived, so the conversation was closed.")
                await send_json({"type": "error", "message": text})
                await socket.close(1000)
                return
            if message["type"] == "websocket.disconnect":
                return
            audio = message.get("bytes")
            if audio is not None:
                if len(audio) > self._settings.max_frame_bytes:
                    await socket.close(1009)
                    return
                await session.feed(audio)
            elif _is_stop(message.get("text")):
                await socket.close(1000)
                return


def _is_stop(text: str | None) -> bool:
    try:
        return json.loads(text or "").get("type") == "stop"
    except (ValueError, AttributeError, RecursionError):
        return False
