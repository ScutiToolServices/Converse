"""Protocol interfaces for the converse package.

Defines the expected behavior for transcribers, chat models, speakers, and tool sources.
"""

from collections.abc import AsyncIterator, Sequence
from typing import Protocol

from scuti_converse.models import ChatDelta, SpeechChunk, ToolSpec


class Transcriber(Protocol):
    """Protocol for speech-to-text engines."""

    async def transcribe(self, wav: bytes) -> str:
        """Transcribe a WAV file to text.

        Args:
            wav: 16-bit mono PCM WAV audio data.

        Returns:
            The transcribed text, or empty string if no speech was recognized.
        """
        ...

    async def ready(self) -> bool:
        """Check if the transcriber is ready for use.

        Never raises; returns False if not ready due to missing models or network issues.
        """
        ...


class Chat(Protocol):
    """Protocol for chat models."""

    def stream(
        self,
        messages: list[dict],
        tools: Sequence[ToolSpec],
        *,
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[ChatDelta]:
        """Stream chat responses.

        Args:
            messages: List of chat messages with "role" and "content" keys.
            tools: Tool specifications available to the model.
            temperature: Sampling temperature.
            max_tokens: Maximum tokens to generate.

        Yields:
            ChatDelta instances with text and/or tool_calls.
        """
        ...

    async def ready(self) -> bool:
        """Check if the chat model is ready for use.

        Never raises; returns False if not ready due to missing models or network issues.
        """
        ...


class Speaker(Protocol):
    """Protocol for text-to-speech engines."""

    def speak(self, text: str, *, voice: str, speed: float) -> AsyncIterator[SpeechChunk]:
        """Speak text and yield audio chunks.

        Args:
            text: The text to speak.
            voice: The voice to use for speech.
            speed: The speaking speed multiplier.

        Yields:
            SpeechChunk instances with rate and PCM data.
        """
        ...

    async def ready(self) -> bool:
        """Check if the speaker is ready for use.

        Never raises; returns False if not ready due to missing models or network issues.
        """
        ...


class ToolSource(Protocol):
    """Protocol for sources of tools that can be called."""

    async def tools(self, owner: str) -> Sequence[ToolSpec]:
        """Get the available tools from this source.

        Args:
            owner: The owner/username requesting the tools.

        Returns:
            A sequence of ToolSpec instances, or empty if unavailable.
        """
        ...

    async def call(self, name: str, arguments: dict, owner: str) -> str:
        """Call a tool and return its result as text.

        Args:
            name: The name of the tool to call.
            arguments: The arguments to pass to the tool.
            owner: The owner/username making the call.

        Returns:
            The text result of the tool call.

        Raises:
            EngineFailed: If the tool call fails or times out.
        """
        ...