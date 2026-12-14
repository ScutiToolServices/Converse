"""Data models for the converse package.

The records are frozen; tool schemas and arguments remain plain dicts.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolSpec:
    """A specification for a tool that can be called."""

    name: str
    description: str
    parameters: dict  # JSON Schema object


@dataclass(frozen=True)
class ToolCall:
    """A tool call with its ID, name and arguments."""

    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ChatDelta:
    """A streaming chunk of text or tool calls from the chat model."""

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


@dataclass(frozen=True)
class SpeechChunk:
    """Whole 16-bit mono PCM samples (s16le) at the given rate."""

    rate: int
    pcm: bytes