"""The settings the admin page can change. A saved value applies without a restart."""
from __future__ import annotations

from scuti_tool_common.runtime import Config, LiveSettings, Setting

from .config import Settings

# key, label, kind, minimum, maximum, help
_ROWS = (
    ("system_prompt", "System prompt", "text", None, None, "Sent with every turn."),
    ("temperature", "Temperature", "float", 0.0, 2.0, "Not sent to Anthropic."),
    ("max_tokens", "Longest reply (tokens)", "int", 16, 8192, ""),
    ("voice", "Voice", "text", None, None,
     "default, or a voice of the speech model. Built-in: en_US-hfc_female-medium, en_US-danny-low, en_US-ryan-low."),
    ("speed", "Speech speed", "float", 0.5, 2.0, ""),
    ("history_turns", "Turns remembered", "int", 0, 32, ""),
    ("end_silence_ms", "Silence that ends your turn (ms)", "int", 200, 3000, ""),
    ("min_speech_ms", "Speech needed to count (ms)", "int", 60, 2000, "Also how long you talk to interrupt."),
    ("max_utterance_s", "Longest turn of yours (s)", "int", 5, 120, ""),
    ("vad_threshold", "Voice detector threshold", "float", 0.001, 1.0, "Raise it in a noisy room."),
    ("timeout_s", "Model timeout (s)", "int", 5, 300, ""),
    ("tool_rounds", "Tool rounds per turn", "int", 0, 8, "0 turns tools off."),
    ("tool_timeout_s", "Tool call timeout (s)", "int", 1, 300, ""),
    ("tool_result_chars", "Tool result kept (characters)", "int", 100, 32000, ""),
    ("max_sessions", "Conversations at once", "int", 1, 16, ""),
    ("session_max_s", "Longest conversation (s)", "int", 60, 7200, ""),
    ("idle_s", "Close when no audio arrives (s)", "int", 10, 600, ""),
    ("max_frame_bytes", "Largest audio frame (bytes)", "int", 1024, 512000, ""),
    ("ollama_url", "Ollama address (built-in chat)", "text", None, None, ""),
)


def schema(base: Settings) -> list[Setting]:
    return [Setting(key, label, kind, getattr(base, key), minimum=low, maximum=high, help=text, blank=False)
            for key, label, kind, low, high, text in _ROWS]


def make_config(base: Settings) -> Config | None:
    """No admin password, no admin page: the start-up values stay."""
    return Config(base.data_dir / "settings.json", schema(base)) if base.admin_password.strip() else None


def live(base: Settings, config: Config | None):
    if config is None:
        return base
    convert = {"int": int, "float": float, "text": str}
    return LiveSettings(base, config, {key: (key, convert[kind]) for key, _, kind, *_ in _ROWS})
