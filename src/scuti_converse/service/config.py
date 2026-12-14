"""Converse service settings, read from the environment and saved settings.json."""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, replace
from pathlib import Path


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class SessionOptions:
    """The session options the admin page can change."""

    system_prompt: str = (
        "You are a voice assistant in a spoken conversation. Answer in one to three short sentences of plain speech: "
        "no lists, no markdown, no emoji. Use a tool only when you need it."
    )
    temperature: float = 0.2
    max_tokens: int = 256
    voice: str = "default"
    speed: float = 1.0
    history_turns: int = 8
    end_silence_ms: int = 700
    min_speech_ms: int = 240
    max_utterance_s: int = 30
    timeout_s: int = 60
    tool_rounds: int = 4
    tool_timeout_s: int = 30
    tool_result_chars: int = 4000
    vad_threshold: float = 0.015
    max_sessions: int = 2
    session_max_s: int = 900
    idle_s: int = 60
    max_frame_bytes: int = 64_000
    ollama_url: str = "http://127.0.0.1:11434"


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 29405
    data_dir: Path = Path(".data")
    config_dir: Path | None = None  # set when the data folder was moved
    admin_password: str = ""

    def __post_init__(self) -> None:
        if self.host not in LOOPBACK_HOSTS and not self.admin_password.strip():
            raise ValueError(
                "Converse refuses to start: SERVICE_HOST is not a loopback address and "
                "SERVICE_ADMIN_PASSWORD is empty (it unlocks the admin page)."
            )

    @property
    def state_dir(self) -> Path:
        """Where settings.json and backends.json live: the first data folder, even after the data folder was moved."""
        return self.config_dir or self.data_dir


def _from_environment() -> Settings:
    env = os.environ.get
    return Settings(
        host=env("SERVICE_HOST", "127.0.0.1"),
        port=int(env("SERVICE_PORT", "29405")),
        data_dir=Path(env("SERVICE_DATA_DIR") or ".data"),
        admin_password=env("SERVICE_ADMIN_PASSWORD", ""),
        ollama_url=env("SERVICE_OLLAMA_URL", "http://127.0.0.1:11434"),
    )


def with_saved_data_path(settings: Settings) -> Settings:
    """The admin page's "Data folder" setting moves stored data to another folder. It is read once, here at start."""
    try:
        saved = json.loads((settings.data_dir / "settings.json").read_text("utf-8")).get("data_path")
    except (OSError, ValueError, AttributeError):
        return settings
    if not isinstance(saved, str) or not saved.strip():
        return settings
    target = Path(saved.strip()).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write-test"
        probe.write_text("x")
        probe.unlink()
    except OSError:
        logging.getLogger(__name__).warning("Data folder %s cannot be written; using %s", target, settings.data_dir)
        return settings
    return replace(settings, data_dir=target, config_dir=settings.data_dir)


def load_settings() -> Settings:
    return with_saved_data_path(_from_environment())
