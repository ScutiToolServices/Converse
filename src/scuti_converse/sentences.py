"""Sentence chunking for streaming text output."""

from __future__ import annotations

import re

_BOUNDARY = re.compile(r"[.!?…]+[\"')\]]*\s+|[。！？]+|\n+")
_MARKDOWN = re.compile(r"[*_`#]+")
_EMOJI = re.compile(
    r"[0-9#*]\ufe0f?\u20e3|[\U0001f000-\U0001faff\U000e0020-\U000e007f"
    r"\u2600-\u27bf\u2300-\u23ff\u2b50\u2b55\u2764\ufe0f]\u200d?"
)
MIN_SENTENCE_CHARS = 12  # shorter pieces ("Hi.", "Yes.") wait for the next sentence: one speech request is cheaper than two


def speakable(text: str) -> str:
    """Strip markdown marks and emoji, and surrounding space.

    Args:
        text: The text to process.

    Returns:
        The text with markdown stripped and whitespace trimmed.
    """
    return _MARKDOWN.sub("", _EMOJI.sub("", text)).strip()


class SentenceChunker:
    """Cuts streamed text into sentences as soon as one is complete, so speech can start before the reply ends."""

    def __init__(self) -> None:
        self._buffer = ""

    def push(self, text: str) -> list[str]:
        """Push new text and return any completed sentences.

        Args:
            text: New text to add to the buffer.

        Returns:
            A list of completed sentences (may be empty).
        """
        self._buffer += text
        out: list[str] = []
        start = 0
        for match in _BOUNDARY.finditer(self._buffer):
            if len(self._buffer[start : match.end()].strip()) >= MIN_SENTENCE_CHARS:
                out.append(self._buffer[start : match.end()].strip())
                start = match.end()
        self._buffer = self._buffer[start:]
        return out

    @property
    def buffered_chars(self) -> int:
        """Number of characters waiting for a sentence boundary."""
        return len(self._buffer)

    def flush(self) -> str:
        """Flush any remaining text in the buffer.

        Returns:
            Any remaining unprocessed text.
        """
        rest, self._buffer = self._buffer.strip(), ""
        return rest