"""Resolve the saved connectors without owning any session logic.

Each slot (stt, chat, speech) can run built-in or a remote HTTP connector. Built-in models are per slot and loaded once.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING

from scuti_converse import (
    HttpChat,
    HttpSpeaker,
    HttpTranscriber,
    OllamaChat,
    PiperSpeaker,
    WhisperTranscriber,
)
from scuti_tool_common.admin import Backends, ProbeError

from .config import SessionOptions, Settings

if TYPE_CHECKING:
    from .sockets import _SessionManager


_STT_SLOT = "stt"
_CHAT_SLOT = "chat"
_SPEECH_SLOT = "speech"


async def probe_stt(url: str, token: str) -> str:
    """Admin test for the transcription slot."""
    try:
        async with asyncio.timeout(5):
            await HttpTranscriber(url, token=token).ready()
    except Exception:
        raise ProbeError("Could not reach the transcription service or its model is not ready.") from None
    return "Connected; transcription model is ready."


async def probe_chat(url: str, token: str) -> str:
    """Admin test for the chat slot."""
    try:
        async with asyncio.timeout(5):
            model = await OllamaChat(url, token=token).model()
    except Exception:
        raise ProbeError("Could not reach the chat service or its model is not ready.") from None
    return f"Connected; chat model: {model}"


async def probe_speech(url: str, token: str) -> str:
    """Admin test for the speech slot."""
    try:
        async with asyncio.timeout(5):
            await HttpSpeaker(url, token=token).ready()
    except Exception:
        raise ProbeError("Could not reach the speech service or its model is not ready.") from None
    return "Connected; speech model is ready."


class _Factory:
    """Build connectors from saved slots. Shared across sessions for built-in models."""

    def __init__(
        self,
        settings: Settings,
        backends: Backends,
        voice_folder: Path,
        ticket_manager: _SessionManager,
        session_limit: int,
    ) -> None:
        self._settings = settings
        self._backends = backends
        self._models_dir: Path = settings.state_dir / "models"
        self._voice_folder = voice_folder
        self._session_manager = ticket_manager
        self._session_limit = session_limit

    def make_session_connector(
        self, slot_key: str, live_options: SessionOptions
    ) -> tuple[object, bool]:
        """Create a connector instance and whether it is remote."""
        slot_url, slot_token = self._backends.get(slot_key)
        if slot_key == _STT_SLOT:
            if slot_url is None:
                connector = WhisperTranscriber(str(self._models_dir / "whisper"))
                return connector, False
            return HttpTranscriber(slot_url, token=slot_token), True
        if slot_key == _CHAT_SLOT:
            if slot_url is None:
                connector = OllamaChat(self._settings.ollama_url, model="hf.co/LiquidAI/LFM3-1.7B-GGUF:Q4_K_M")
                return connector, False
            # Use the slot's URL but keep the default model for now; the model is fetched on first chat.
            return HttpChat(slot_url, token=slot_token, timeout_s=300), True
        if slot_key == _SPEECH_SLOT:
            default_voice = "default"
            if slot_url is None:
                connector = PiperSpeaker(str(self._voice_folder))
                return connector, False
            return HttpSpeaker(slot_url, token=slot_token), True
        raise ValueError(f"Unsupported slot: {slot_key}")

    async def is_ready(self, slot_key: str) -> bool:
        """Whether a slot's connector is ready (built-in) or its URL is reachable."""
        slot_url, slot_token = self._backends.get(slot_key)
        try:
            if slot_url is None:
                # Built-in: check for weights and try to load.
                if slot_key == _STT_SLOT:
                    model = WhisperTranscriber(str(self._models_dir / "whisper"))
                    return await model.ready()
                if slot_key == _CHAT_SLOT:
                    # OllamaChat always has a model on the server.
                    return await OllamaChat(self._settings.ollama_url).ready()
                if slot_key == _SPEECH_SLOT:
                    voices = [
                        "en_US-hfc_female-medium",
                        "en_US-danny-low",
                        "en_US-ryan-low",
                    ]
                    model = PiperSpeaker(str(self._voice_folder))
                    return await model.ready()  # checks the first voice
            # Remote: check connectivity.
            if slot_key == _STT_SLOT:
                await HttpTranscriber(slot_url, token=slot_token).ready()
            elif slot_key == _CHAT_SLOT:
                await OllamaChat(slot_url, token=slot_token).ready()
            elif slot_key == _SPEECH_SLOT:
                await HttpSpeaker(slot_url, token=slot_token).ready()
            else:
                raise ValueError(f"Unsupported slot: {slot_key}")
            return True
        except Exception:
            return False

    async def _create_session(
        self,
        transcriber: object,
        chat: object,
        speaker: object,
        options: SessionOptions | Callable[[], SessionOptions],
        owner: str,
    ) -> int:
        """Create a session and return its slot index (session id) to the caller.

        The session is closed when the client disconnects or idle, and the call does not wait for it.
        """
        import uuid

        from scuti_converse import Session

        slot_id = str(uuid.uuid4())
        vad = scuti_converse.vad.EnergyVad(options.vad_threshold)

        session = Session(
            transcriber=transcriber,
            chat=chat,
            speaker=speaker,
            vad=vad,
            send_json=lambda d: None,  # WebSocket will handle
            send_bytes=lambda _: None,  # WebSocket will handle
            options=options,
            owner=owner,
        )

        await self._session_manager.add_session(slot_id, session)
        return slot_id

    async def init_session(
        self,
        slot_keys: tuple[int, int, int],
        options_factory: Callable[[], SessionOptions],
        owner: str,
    ) -> int:
        """Create a session given slot keys (stt, chat, speech) and options. Returns session id (slot index)."""
        # Check session limits first; session will be closed after idle.
        if await self._session_manager.max_sessions_exceeded(owner):
            return -1

        slot_keys = tuple(k % 3 for k in slot_keys)  # map to 0-2
        stt_conn, stt_remote = self.make_session_connector(_STT_SLOT, options_factory())
        chat_conn, _ = self.make_session_connector(_CHAT_SLOT, options_factory())
        speech_conn, _ = self.make_session_connector(_SPEECH_SLOT, options_factory())

        slot_id = await self._create_session(stt_conn, chat_conn, speech_conn, options_factory, owner)
        return slot_id

    async def builtins_ready(self) -> bool:
        """Whether all three built-in connectors are ready."""
        return (
            await self.is_ready(_STT_SLOT)
            and await self.is_ready(_CHAT_SLOT)
            and await self.is_ready(_SPEECH_SLOT)
        )
