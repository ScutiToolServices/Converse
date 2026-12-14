"""Live settings the admin page can change.

Each setting is read once when the app starts (defaults from .env or environment variables; saved overrides) and can be
changed at run time."""
from __future__ import annotations

from .config import Settings
from scuti_tool_common.runtime import Config, LiveSettings, Setting


# attribute of Settings -> (setting key, conversion to the attribute's unit)
FIELDS = {
    "system_prompt": ("system_prompt", str),
    "temperature": ("temperature", float),
    "max_tokens": ("max_tokens", int),
    "voice": ("voice", str),
    "speed": ("speed", float),
    "history_turns": ("history_turns", int),
    "end_silence_ms": ("end_silence_ms", int),
    "min_speech_ms": ("min_speech_ms", int),
    "max_utterance_s": ("max_utterance_s", int),
    "timeout_s": ("timeout_s", int),
    "tool_rounds": ("tool_rounds", int),
    "tool_timeout_s": ("tool_timeout_s", int),
    "tool_result_chars": ("tool_result_chars", int),
    "vad_threshold": ("vad_threshold", float),
    "max_sessions": ("max_sessions", int),
    "session_max_s": ("session_max_s", int),
    "idle_s": ("idle_s", int),
    "max_frame_bytes": ("max_frame_bytes", int),
    "ollama_url": ("ollama_url", str),
}


def schema(base: Settings) -> list[Setting]:
    """The settings schema exposed to the admin page.

    The defaults are the values from `base` (from .env or environment). A saved value wins over it.
    Restart is needed for: tool_rounds, max_sessions, max_frame_bytes, ollama_url.
    """
    return [
        Setting("system_prompt", "System prompt", "text", base.system_prompt, restart=False),
        Setting("temperature", "Temperature", "float", base.temperature, minimum=0.0, maximum=2.0, restart=False),
        Setting("max_tokens", "Max tokens per reply", "int", base.max_tokens, minimum=1, maximum=16384, restart=False),
        Setting("voice", "Voice", "text", base.voice, is_multiselect=True, options=["default", "en_US-hfc_female-medium", "en_US-danny-low", "en_US-ryan-low"], restart=False),
        Setting("speed", "Speech speed", "float", base.speed, minimum=0.1, maximum=2.0, restart=False),
        Setting("history_turns", "History turns", "int", base.history_turns, minimum=0, maximum=16, restart=False),
        Setting("end_silence_ms", "End silence before turn", "int", base.end_silence_ms, minimum=100, maximum=3000, restart=False),
        Setting("min_speech_ms", "Model must speak this long", "int", base.min_speech_ms, minimum=100, maximum=2000, restart=False),
        Setting("max_utterance_s", "Max utterance time before cut-off", "int", base.max_utterance_s, minimum=5, maximum=120, restart=False),
        Setting("timeout_s", "Timeout for model streaming", "int", base.timeout_s, minimum=5, maximum=300, restart=False),
        Setting("tool_rounds", "Tool rounds before normal speech", "int", base.tool_rounds, minimum=0, maximum=8, restart=True),
        Setting("tool_timeout_s", "Tool call timeout", "int", base.tool_timeout_s, minimum=1, maximum=300, restart=True),
        Setting("tool_result_chars", "Kept result length", "int", base.tool_result_chars, minimum=100, maximum=32_000, restart=False),
        Setting("vad_threshold", "VAD threshold", "float", base.vad_threshold, minimum=0.0, maximum=1.0, restart=False),
        Setting("max_sessions", "Max concurrent sessions (restart)", "int", base.max_sessions, minimum=1, maximum=10, restart=True),
        Setting("session_max_s", "Max session length (restart)", "int", base.session_max_s, minimum=60, maximum=7200, restart=True),
        Setting("idle_s", "Max idle before close (restart)", "int", base.idle_s, minimum=10, maximum=600, restart=True),
        Setting("max_frame_bytes", "Max frame size (restart)", "int", base.max_frame_bytes, minimum=1024, maximum=512_000, restart=True),
        Setting("ollama_url", "Ollama URL (restart)", "text", base.ollama_url, restart=True),
    ]


def make_config(base: Settings) -> Config | None:
    return Config(base.state_dir / "settings.json", schema(base)) if base.admin_password else None


def live(base: Settings, config: Config | None):
    return LiveSettings(base, config, FIELDS) if config else base
