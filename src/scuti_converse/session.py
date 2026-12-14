"""One live conversation: microphone PCM in, spoken reply PCM out, both flowing at the same time.

The loop is listen -> transcribe -> chat -> speak, but listening never stops. While a reply is being spoken, every 30 ms
frame still goes through the voice detector; speech that lasts `min_speech_ms` cancels the turn in flight (chat request,
speech request, queued sentences) and tells the client to flush what it has not played yet (barge-in). This is the
cascaded way to feel full duplex: the models never hear tone or overlap, only text.
"""

from __future__ import annotations

import array
import asyncio
import io
import logging
import sys
import wave
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass

from scuti_converse.errors import _SafeEngineFailed, _SafeInvalidInput
from scuti_converse.interfaces import Chat, Speaker, Transcriber, ToolSource
from scuti_converse.models import ToolCall, ToolSpec
from scuti_converse.sentences import SentenceChunker, speakable
from scuti_converse.vad import FRAME_BYTES, FRAME_MS, Vad

logger = logging.getLogger(__name__)

PRE_ROLL_FRAMES = 10  # 300 ms of audio before the voice detector fired
PCM_BYTES_PER_SECOND = 16000 * 2
_MAX_TURN_CHARS = 64_000
_MAX_ROUND_CALLS = 64
_MAX_TOOLS = 256
_MAX_SENTENCE_CHARS = 1_000

DEFAULT_SYSTEM_PROMPT = (
    "You are a voice assistant in a spoken conversation. Answer in one to three short sentences of plain speech: "
    "no lists, no markdown, no emoji. "
    "Use a tool only when you need it."
)


@dataclass(frozen=True)
class SessionOptions:
    """Configuration options for a conversation session."""

    system_prompt: str = DEFAULT_SYSTEM_PROMPT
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


class Session:
    """Manages a live conversation session with voice input and output.

    Attributes:
        send_json: Async function to send JSON events to the client.
        send_bytes: Async function to send audio bytes to the client.
        vad: Voice activity detector for real-time speech detection.
    """

    def __init__(
        self,
        transcriber: Transcriber,
        chat: Chat,
        speaker: Speaker,
        *,
        vad: Vad,
        send_json: Callable[[dict], Awaitable[None]],
        send_bytes: Callable[[bytes], Awaitable[None]],
        tools: Sequence[ToolSource] = (),
        options: SessionOptions | Callable[[], SessionOptions] = SessionOptions(),
        owner: str = "",
    ) -> None:
        self._transcriber = transcriber
        self._chat = chat
        self._speaker = speaker
        self._vad = vad
        self._json = send_json
        self._bytes = send_bytes
        self._tools = list(tools)
        self._options_factory = options
        self._owner = owner
        self._pending = bytearray()
        self._pre: deque[bytes] = deque(maxlen=PRE_ROLL_FRAMES)
        self._utterance = bytearray()
        self._in_speech = False
        self._announced = False
        self._speech_ms = 0
        self._silence_ms = 0
        self._turn: asyncio.Task | None = None
        self._history: list[tuple[str, str]] = []
        self._rate = 0
        self._feed_lock = asyncio.Lock()
        self._closed = False
        self._shutdown: asyncio.Task | None = None
        self._tool_task: asyncio.Task[tuple[bool, str]] | None = None

    async def feed(self, pcm: bytes) -> None:
        """Process a frame of PCM audio.

        Args:
            pcm: 16-bit mono s16le PCM at 16 kHz, any size.
        """
        async with self._feed_lock:
            # Keep only a partial frame, even when callers pass a large buffer.
            for start in range(0, len(pcm), FRAME_BYTES):
                if self._closed:
                    break
                self._pending.extend(pcm[start : start + FRAME_BYTES])
                if len(self._pending) >= FRAME_BYTES:
                    frame = bytes(self._pending[:FRAME_BYTES])
                    del self._pending[:FRAME_BYTES]
                    await self._frame(frame)

    async def close(self) -> None:
        """Stop listening and wait for the turn and any started tool call."""
        if self._shutdown is None:
            self._closed = True
            self._shutdown = asyncio.create_task(self._finish_close())
        await asyncio.shield(self._shutdown)

    async def _finish_close(self) -> None:
        await self._cancel_turn()
        if self._tool_task is not None:
            await self._tool_task
        async with self._feed_lock:
            self._pre.clear()
            self._pending.clear()
            self._utterance.clear()

    def _get_options(self) -> SessionOptions:
        """Get options, calling factory if needed."""
        return self._options_factory() if callable(self._options_factory) else self._options_factory

    def _messages(self, question: str, opts: SessionOptions) -> list[dict]:
        """Build the message list for the chat model."""
        turns = self._history[-opts.history_turns :] if opts.history_turns else []
        messages = [{"role": "system", "content": opts.system_prompt}]
        for asked, answered in turns:
            messages.extend([{"role": "user", "content": asked}, {"role": "assistant", "content": answered}])
        return [*messages, {"role": "user", "content": question}]

    async def _frame(self, frame: bytes) -> None:
        """Process a single 30ms frame."""
        s = self._get_options()

        if self._vad.is_speech(frame):
            if not self._in_speech:
                self._in_speech = True
                self._speech_ms = 0
                self._silence_ms = 0
                self._utterance = bytearray(b"".join(self._pre))
                self._pre.clear()
            self._utterance += frame
            self._speech_ms += FRAME_MS
            self._silence_ms = 0
            if self._speech_ms >= s.min_speech_ms and not self._announced:
                interrupted = await self._cancel_turn()
                if interrupted and not self._closed:
                    self._rate = 0
                    await self._json({"type": "interrupted"})
                if not self._closed:
                    await self._json({"type": "speech_start"})
                    self._announced = True
        elif self._in_speech:
            self._utterance += frame
            self._silence_ms += FRAME_MS
            if self._silence_ms >= s.end_silence_ms:
                await self._end_utterance()
        else:
            self._pre.append(frame)

        if self._in_speech and len(self._utterance) >= s.max_utterance_s * PCM_BYTES_PER_SECOND:
            await self._end_utterance()

    async def _end_utterance(self) -> None:
        """End the current utterance and start processing it."""
        pcm = bytes(self._utterance)
        announced = self._announced
        self._in_speech = self._announced = False
        self._utterance = bytearray()
        if announced and not self._closed:
            self._turn = asyncio.create_task(self._run_turn(pcm))

    async def _cancel_turn(self) -> bool:
        """Cancel the current turn if one exists. Returns True if there was a turn."""
        turn = self._turn
        if turn is None or turn.done():
            return False
        if not turn.cancelling():
            turn.cancel()
        # A concurrent close or cancelled feed must not cancel the turn twice
        # while its streams are closing.
        await asyncio.shield(asyncio.gather(turn, return_exceptions=True))
        return True

    async def _run_turn(self, pcm: bytes) -> None:
        """Run one turn; chat and speech stop together if either fails."""
        question = ""
        spoken: list[str] = []
        used: list[str] = []
        try:
            opts = self._get_options()
            async with asyncio.timeout(opts.timeout_s):
                question = (await self._transcriber.transcribe(_wav(pcm))).strip()
            if question:
                if len(question) > _MAX_TURN_CHARS:
                    raise _SafeEngineFailed("The transcript is too large.")
                await self._json({"type": "transcript", "text": question})
                catalog = await self._tool_catalog(opts)
                messages = self._messages(question, opts)
                sentences: asyncio.Queue[str | None] = asyncio.Queue(maxsize=4)
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(self._produce(messages, catalog, opts, sentences, used))
                    tasks.create_task(self._speak(sentences, opts, spoken))
                if not spoken:  # never end a heard question in silence
                    await self._json({"type": "error", "message": "The model gave no reply. Try asking again."})
            await self._json({"type": "turn_end"})
        except Exception as error:
            while isinstance(error, ExceptionGroup):
                error = error.exceptions[0]
            if isinstance(error, TimeoutError):
                message = "A model took too long to answer."
            elif isinstance(error, (_SafeEngineFailed, _SafeInvalidInput)):
                message = str(error)
            else:
                message = "The conversation could not finish this turn."
            try:
                await self._json({"type": "error", "message": message})
            except Exception:
                logger.warning("Could not deliver a conversation error event.")
        finally:
            if question and (spoken or used):
                answer = " ".join(spoken)
                if used:
                    answer += f" [used: {', '.join(dict.fromkeys(used))}]"
                self._history.append((question, answer))
                if opts.history_turns > 0:
                    del self._history[:-opts.history_turns]
                else:
                    self._history.clear()

    async def _tool_catalog(self, opts: SessionOptions) -> dict[str, tuple[ToolSpec, ToolSource]]:
        """Snapshot each source once, keeping the first source for each name."""
        catalog: dict[str, tuple[ToolSpec, ToolSource]] = {}
        for source in self._tools:
            try:
                async with asyncio.timeout(opts.tool_timeout_s):
                    specs = await source.tools(self._owner)
                for spec in specs:
                    if len(catalog) >= _MAX_TOOLS:
                        break
                    catalog.setdefault(spec.name, (spec, source))
            except Exception:
                logger.debug("Tool source failed, skipping.")
        return catalog

    async def _produce(
        self, messages: list[dict], catalog: dict[str, tuple[ToolSpec, ToolSource]], opts: SessionOptions,
        sentences: asyncio.Queue[str | None], used: list[str],
    ) -> None:
        """Speak text as it arrives; run tools only after their round is complete."""
        specs = [spec for spec, _ in catalog.values()]
        remaining_chars = _MAX_TURN_CHARS
        for round_num in range(max(0, opts.tool_rounds) + 1):
            tools = specs if round_num < opts.tool_rounds else []
            calls: list[ToolCall] = []
            content: list[str] = []
            chunker = SentenceChunker()
            stream = self._chat.stream(messages, tools, temperature=opts.temperature, max_tokens=opts.max_tokens)
            async with _pieces(stream, opts.timeout_s) as pieces:
                async for delta in pieces:
                    remaining_chars -= len(delta.text)
                    if remaining_chars < 0 or len(calls) + len(delta.tool_calls) > _MAX_ROUND_CALLS:
                        raise _SafeEngineFailed("The chat reply is too large.")
                    if delta.text:
                        content.append(delta.text)
                        for sentence in chunker.push(delta.text):
                            await _queue_sentence(sentences, sentence)
                        # Bound text with no sentence punctuation, too.
                        if chunker.buffered_chars >= _MAX_SENTENCE_CHARS:
                            await _queue_sentence(sentences, chunker.flush())
                    calls.extend(delta.tool_calls)
            await _queue_sentence(sentences, chunker.flush())
            if len({call.id for call in calls}) != len(calls):
                raise _SafeEngineFailed("The chat model returned duplicate tool calls.")
            if not calls or round_num >= opts.tool_rounds:
                break
            messages.append({"role": "assistant", "content": "".join(content), "tool_calls": tuple(calls)})
            for call in calls:
                result = await self._run_tool(call, catalog, opts, used)
                messages.append({"role": "tool", "name": call.name, "tool_call_id": call.id, "content": result})
        # Only normal completion needs a sentinel. On failure TaskGroup cancels speech.
        await sentences.put(None)

    async def _speak(self, sentences: asyncio.Queue[str | None], opts: SessionOptions, spoken: list[str]) -> None:
        while (sentence := await sentences.get()) is not None:
            text = speakable(sentence)
            if not text:
                continue
            await self._json({"type": "reply_text", "text": sentence})
            stream = self._speaker.speak(text, voice=opts.voice, speed=opts.speed)
            started = False
            async with _pieces(stream, opts.timeout_s) as pieces:
                async for chunk in pieces:
                    if chunk.rate != self._rate:
                        await self._json({"type": "audio", "rate": chunk.rate})
                        self._rate = chunk.rate
                    await self._bytes(chunk.pcm)
                    if not started:
                        spoken.append(text)
                        started = True

    async def _run_tool(
        self, call: ToolCall, catalog: dict[str, tuple[ToolSpec, ToolSource]], opts: SessionOptions, used: list[str],
    ) -> str:
        entry = catalog.get(call.name)
        if entry is None:
            await self._json({"type": "tool", "name": call.name, "status": "failed"})
            return "That tool is not available."

        # At most one tool per session can be active, even across interrupted turns.
        if self._tool_task is not None:
            await asyncio.shield(self._tool_task)
        await self._json({"type": "tool", "name": call.name, "status": "running"})
        _, source = entry

        async def invoke() -> tuple[bool, str]:
            used.append(call.name)
            try:
                async with asyncio.timeout(opts.tool_timeout_s):
                    result = await source.call(call.name, call.arguments, self._owner)
                    if not isinstance(result, str):
                        raise TypeError("Tool results must be text.")
                    return True, result[:max(0, opts.tool_result_chars)]
            except (Exception, asyncio.CancelledError):
                return False, "The tool could not complete the request."

        task = self._tool_task = asyncio.create_task(invoke())

        def discard(done: asyncio.Task[tuple[bool, str]]) -> None:
            if self._tool_task is done:
                self._tool_task = None

        task.add_done_callback(discard)
        ok, result = await asyncio.shield(task)
        await self._json({"type": "tool", "name": call.name, "status": "done" if ok else "failed"})
        return result


def _wav(pcm: bytes) -> bytes:
    """Wrap 16 kHz mono s16le microphone samples in a WAV header."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        if sys.byteorder == "big":
            samples = array.array("h", pcm)
            samples.byteswap()
            pcm = samples.tobytes()
        handle.writeframes(pcm)
    return buffer.getvalue()


@asynccontextmanager
async def _pieces(stream: AsyncIterator, timeout_s: float):
    """Time each read, not speech backpressure, and close closeable iterators."""
    iterator = aiter(stream)

    async def read():
        while True:
            try:
                async with asyncio.timeout(timeout_s):
                    piece = await anext(iterator)
            except StopAsyncIteration:
                return
            yield piece

    try:
        yield read()
    finally:
        if close := getattr(iterator, "aclose", None):
            await close()


async def _queue_sentence(sentences: asyncio.Queue[str | None], sentence: str) -> None:
    while sentence:
        end = len(sentence)
        if end > _MAX_SENTENCE_CHARS:
            end = sentence.rfind(" ", 1, _MAX_SENTENCE_CHARS + 1)
            if end == -1:
                end = _MAX_SENTENCE_CHARS
        await sentences.put(sentence[:end])
        sentence = sentence[end:].lstrip()
