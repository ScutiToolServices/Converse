"""scuti_converse: Voice agent package for conversation with speech input/output and tool calling."""

from scuti_converse.errors import ConverseError, EngineFailed, InvalidInput
from scuti_converse.interfaces import Chat, Speaker, Transcriber, ToolSource
from scuti_converse.models import ChatDelta, SpeechChunk, ToolCall, ToolSpec
from scuti_converse.sentences import SentenceChunker, speakable
from scuti_converse.session import Session, SessionOptions
from scuti_converse.vad import EnergyVad, Vad

from scuti_converse.connectors import (
    AnthropicChat,
    OpenAIChat,
    OpenAISpeaker,
    OpenAITranscriber,
    HttpChat,
    HttpSpeaker,
    HttpTranscriber,
    OllamaChat,
    PiperSpeaker,
    WhisperTranscriber,
)

from scuti_converse.tools import McpTools

__all__ = [
    "AnthropicChat",
    "OpenAIChat",
    "OpenAISpeaker",
    "OpenAITranscriber",
    # Errors
    "ConverseError",
    "EngineFailed",
    "InvalidInput",
    # Models
    "ChatDelta",
    "SpeechChunk",
    "ToolCall",
    "ToolSpec",
    # Interfaces
    "Chat",
    "Speaker",
    "Transcriber",
    "ToolSource",
    # VAD
    "EnergyVad",
    "Vad",
    # Sentences
    "SentenceChunker",
    "speakable",
    # Session
    "Session",
    "SessionOptions",
    # Connectors
    "HttpChat",
    "HttpSpeaker",
    "HttpTranscriber",
    "OllamaChat",
    "PiperSpeaker",
    "WhisperTranscriber",
    # Tools
    "McpTools",
]