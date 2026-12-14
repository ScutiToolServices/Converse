"""Converse service settings: start-up values from the environment, the rest from the admin page."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from scuti_converse import SessionOptions

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_SESSION = SessionOptions()


@dataclass(frozen=True)
class Settings:
    """Everything the service reads. The values from ``ollama_url`` down can be changed on the admin page."""

    host: str = "127.0.0.1"
    port: int = 29405
    data_dir: Path = Path(".data")
    admin_password: str = ""
    ollama_url: str = "http://127.0.0.1:11434"
    system_prompt: str = _SESSION.system_prompt
    temperature: float = _SESSION.temperature
    max_tokens: int = _SESSION.max_tokens
    voice: str = _SESSION.voice
    speed: float = _SESSION.speed
    history_turns: int = _SESSION.history_turns
    end_silence_ms: int = _SESSION.end_silence_ms
    min_speech_ms: int = _SESSION.min_speech_ms
    max_utterance_s: int = _SESSION.max_utterance_s
    timeout_s: int = _SESSION.timeout_s
    tool_rounds: int = _SESSION.tool_rounds
    tool_timeout_s: int = _SESSION.tool_timeout_s
    tool_result_chars: int = _SESSION.tool_result_chars
    vad_threshold: float = 0.015
    max_sessions: int = 2
    session_max_s: int = 900
    idle_s: int = 60
    max_frame_bytes: int = 64_000

    @property
    def exposed_without_auth(self) -> bool:
        """Beyond loopback with no admin password there are no tokens, so anyone could talk to it."""
        return not self.admin_password.strip() and self.host not in LOOPBACK_HOSTS


def load_settings() -> Settings:
    env = os.environ.get
    return Settings(
        host=env("SERVICE_HOST", "127.0.0.1"),
        port=int(env("SERVICE_PORT", "29405")),
        data_dir=Path(env("SERVICE_DATA_DIR") or ".data"),
        admin_password=env("SERVICE_ADMIN_PASSWORD", ""),
        ollama_url=env("SERVICE_OLLAMA_URL") or "http://127.0.0.1:11434",
    )
