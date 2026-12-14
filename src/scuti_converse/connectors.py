"""Connectors: the built-in Whisper / Ollama / Piper models and HTTP transcription,
chat and speech services.

Each connector is a small adapter over one engine. The built-in connectors import
their model library inside their methods (so importing this module stays fast and
works without the ``builtin`` extra); the HTTP connectors speak the OpenAI-compatible
routes LocalRouter serves. Errors raised are :class:`InvalidInput` (this input is bad)
and :class:`EngineFailed` (the engine could not do it); messages are safe to show a
user.
"""

from __future__ import annotations

import array
import asyncio
import io
import json
import sys
import time
import wave
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from pathlib import Path
from typing import Any

from urllib.parse import quote

import httpx

from .errors import _SafeEngineFailed as EngineFailed
from .errors import _SafeInvalidInput as InvalidInput
from .models import ChatDelta, SpeechChunk, ToolCall, ToolSpec

CHAT_MODEL = "hf.co/LiquidAI/LFM3-1.7B-GGUF:Q4_K_M"
# Without reasoning LFM3 can leak a closing think tag and then repeat itself, so stop there. Setting "stop"
# replaces the model's own stop list, which is why that list is repeated.
_CHAT_STOP = ("<|startoftext|>", "<|im_start|>", "<|im_end|>", "</think>")
VOICES = ("en_US-hfc_female-medium", "en_US-danny-low", "en_US-ryan-low")  # first is "default"

_MODELS_TTL_S = 30.0
_BAD_INPUT = (400, 413, 415, 422)
_MAX_MODEL_ID = 512
_MAX_REPLY_BYTES = 16 * 1024 * 1024
# Speakers yield chunks of at most half a second of audio.
_MAX_CHUNK_SECONDS = 0.5


async def _finish_native[T](lock: asyncio.Lock, run: Callable[[], Awaitable[T]]) -> T:
    """Cancellation stops waiting, not the native thread or its lock."""
    await lock.acquire()

    async def work() -> T:
        try:
            return await run()
        finally:
            lock.release()

    task = asyncio.create_task(work())
    # Retrieve a failure even when barge-in has stopped waiting for this task.
    task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
    return await asyncio.shield(task)


class _BoundedStream(httpx.AsyncByteStream):
    """Cap bytes before a parser (or HTTPX's buffering) sees them."""

    def __init__(self, source: httpx.AsyncByteStream) -> None:
        self._source = source

    async def __aiter__(self) -> AsyncIterator[bytes]:
        total = 0
        async for chunk in self._source:
            total += len(chunk)
            if total > _MAX_REPLY_BYTES:
                raise EngineFailed("The service reply is too large.")
            yield chunk

    async def aclose(self) -> None:
        await self._source.aclose()


async def _bound_reply(reply: httpx.Response) -> None:
    if reply.headers.get("content-encoding", "identity").lower() != "identity":
        raise EngineFailed("The service sent an unsupported reply encoding.")
    if reply.is_stream_consumed:
        if len(reply.content) > _MAX_REPLY_BYTES:
            raise EngineFailed("The service reply is too large.")
    else:
        reply.stream = _BoundedStream(reply.stream)


# --------------------------------------------------------------------------
# Built-in transcription: scuti_stt_whisper
# --------------------------------------------------------------------------


async def download_whisper(folder: str | Path) -> None:
    """Pull the built-in Whisper weights into *folder* (off the event loop)."""
    try:
        import scuti_stt_whisper
    except ImportError:
        raise EngineFailed("Install scuti-converse[builtin] to use the built-in transcription model.") from None
    try:
        await scuti_stt_whisper.download(folder)
    except Exception:
        raise EngineFailed("The built-in transcription model could not be downloaded. Try again.") from None


class WhisperTranscriber:
    """The built-in Whisper model: weights in *folder*, loaded once on first use.

    It never downloads by itself; call :func:`download_whisper` first when the
    weights are missing. A failed load may be retried on the next use.
    """

    def __init__(self, folder: str | Path) -> None:
        self._folder = Path(folder)
        self._lock = asyncio.Lock()
        self._model: Any = None
        self._inference = asyncio.Lock()

    async def _load(self) -> Any:
        if self._model is not None:
            return self._model
        return await _finish_native(self._lock, self._load_locked)

    async def _load_locked(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            import scuti_stt_whisper
        except ImportError:
            raise EngineFailed(
                "Install scuti-converse[builtin] to use the built-in transcription model."
            ) from None
        if not await asyncio.to_thread(self._downloaded):
            raise EngineFailed(
                "The built-in transcription model weights are missing. Download the model first."
            )
        try:
            self._model = await scuti_stt_whisper.Whisper.load(
                self._folder, build="int8", english_only=True
            )
        except ImportError:
            raise EngineFailed("Install scuti-converse[builtin] to use the built-in transcription model.") from None
        except Exception:
            # Keep the failure unremembered so the next use retries the load.
            raise EngineFailed("The built-in transcription model could not be loaded. Try again.") from None
        return self._model

    async def transcribe(self, wav: bytes) -> str:
        model = await self._load()
        try:
            transcript = await _finish_native(self._inference, lambda: model.transcribe(wav))
        except Exception:
            raise EngineFailed("The built-in transcription model could not transcribe that audio.") from None
        return transcript.text

    async def ready(self) -> bool:
        try:
            import scuti_stt_whisper  # noqa: F401
            return await asyncio.to_thread(self._downloaded)
        except Exception:
            return False

    def _downloaded(self) -> bool:
        names = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
        return all((self._folder / name).is_file() for name in names)

    async def download(self) -> None:
        """Pull the weights this connector reads from; safe while the model is loaded."""
        await download_whisper(self._folder)


# --------------------------------------------------------------------------
# Shared HTTP behaviour
# --------------------------------------------------------------------------


class _HttpBase:
    """Shared behaviour for the HTTP connectors: bearer token, no redirects,
    identity encoding, bounded replies, and the model id from ``/v1/models``."""

    _slot = ""

    def __init__(
        self,
        url: str,
        token: str = "",
        *,
        timeout_s: float = 110,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._token = token
        self._timeout_s = timeout_s
        self._client = client
        self._model: str | None = None
        self._model_at = 0.0

    def _headers(self) -> dict[str, str]:
        headers = {"Accept-Encoding": "identity"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self._timeout_s, follow_redirects=False)

    async def model(self) -> str:
        """The id of the router's matching slot, kept for 30 s."""
        if self._model is not None and time.monotonic() - self._model_at < _MODELS_TTL_S:
            return self._model
        own = self._client is None
        http = self._client if self._client is not None else self._new_client()
        try:
            _, body = await self._request(http, "GET", "/v1/models")
            try:
                data = json.loads(body)["data"]
            except (ValueError, KeyError, TypeError, RecursionError):
                raise EngineFailed("The model could not be read.") from None
            if not isinstance(data, list):
                raise EngineFailed("The model could not be read.")
            model: str | None = None
            for entry in data:
                if isinstance(entry, dict) and entry.get("slot") == self._slot:
                    candidate = entry.get("id")
                    model = candidate if isinstance(candidate, str) and 0 < len(candidate) <= _MAX_MODEL_ID else None
                    break
            if model is None:
                raise EngineFailed("The model could not be read.")
            self._model = model
            self._model_at = time.monotonic()
            return model
        finally:
            if own:
                await http.aclose()

    async def _request(
        self,
        http: httpx.AsyncClient,
        method: str,
        path: str,
        *,
        data: dict | None = None,
        files: dict | None = None,
        json: dict | None = None,
    ) -> tuple[int, bytes]:
        """Bounded reply; status in _BAD_INPUT becomes InvalidInput, anything else EngineFailed."""
        try:
            async with asyncio.timeout(self._timeout_s), http.stream(
                method, self._url + path, headers=self._headers(), follow_redirects=False, timeout=self._timeout_s,
                data=data, files=files, json=json,
            ) as reply:
                if reply.status_code in _BAD_INPUT:
                    raise InvalidInput("The service rejected that input.")
                if not 200 <= reply.status_code < 300:
                    raise EngineFailed("The service could not reach the model.")
                await _bound_reply(reply)
                body = await reply.aread()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, TimeoutError):
            raise EngineFailed("The service could not be reached.") from None
        return reply.status_code, bytes(body)

    async def ready(self) -> bool:
        try:
            await self.model()
            return True
        except Exception:
            return False


# --------------------------------------------------------------------------
# HTTP transcription: POST /v1/audio/transcriptions
# --------------------------------------------------------------------------


class HttpTranscriber(_HttpBase):
    """An OpenAI-compatible transcription service at *url*."""

    _slot = "transcription"

    async def transcribe(self, wav: bytes) -> str:
        """POST *wav* as multipart ``file`` to ``{url}/v1/audio/transcriptions``."""
        model = await self.model()
        own = self._client is None
        http = self._client if self._client is not None else self._new_client()
        try:
            _, body = await self._request(
                http,
                "POST",
                "/v1/audio/transcriptions",
                data={"response_format": "json", "model": model},
                files={"file": ("audio.wav", wav, "audio/wav")},
            )
        finally:
            if own:
                await http.aclose()
        try:
            parsed = json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise EngineFailed("The transcription service sent an unreadable reply.") from None
        if not isinstance(parsed, dict):
            raise EngineFailed("The transcription service sent an unreadable reply.")
        text = parsed.get("text")
        if not isinstance(text, str):
            raise EngineFailed("The transcription service sent an unreadable reply.")
        return text


# --------------------------------------------------------------------------
# Built-in chat: scuti_ollama
# --------------------------------------------------------------------------


class _OllamaHTTP:
    """The bounded HTTP operations used by the pinned Ollama library."""

    def __init__(self, http: httpx.AsyncClient, stack: AsyncExitStack) -> None:
        self._http = http
        self._stack = stack

    @asynccontextmanager
    async def stream(self, method: str, url: str, **kwargs: Any):
        # Register each response with the operation, even if the Ollama library's
        # inner async generator is abandoned at a yield during cancellation.
        reply = await self._stack.enter_async_context(self._http.stream(
            method, url, headers={"Accept-Encoding": "identity"}, follow_redirects=False, **kwargs
        ))
        await _bound_reply(reply)
        yield reply

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        async with self.stream("GET", url, **kwargs) as reply:
            await reply.aread()
            return reply


class OllamaChat:
    """The built-in chat model on a local Ollama server, through ``scuti_ollama``.

    ``stream`` turns the package's message dicts into Ollama's format and yields
    text deltas and whole tool calls; reasoning is never passed on.
    """

    def __init__(
        self,
        url: str = "http://127.0.0.1:11434",
        model: str = CHAT_MODEL,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._url = url
        self._model = model
        self._client = client
        self._ollama: Any = None
        self._lock = asyncio.Lock()

    async def _load(self) -> Any:
        if self._ollama is not None:
            return self._ollama
        async with self._lock:
            if self._ollama is not None:
                return self._ollama
            try:
                from scuti_ollama import Ollama
            except ImportError:
                raise EngineFailed("Install scuti-converse[builtin] to use the built-in chat model.") from None
            self._ollama = Ollama
            return self._ollama

    @asynccontextmanager
    async def _connection(self):
        factory = await self._load()
        async with AsyncExitStack() as stack:
            http = self._client
            if http is None:
                http = await stack.enter_async_context(httpx.AsyncClient())
            yield factory(self._url, client=_OllamaHTTP(http, stack))

    @staticmethod
    def _convert_messages(messages: list[dict]) -> list[dict]:
        """The package's message dicts in Ollama's chat format."""
        out: list[dict] = []
        for message in messages:
            role = message.get("role")
            if role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": str(message.get("content") or "")}
                calls = message.get("tool_calls") or ()
                if calls:
                    entry["tool_calls"] = [
                        {"function": {"name": call.name, "arguments": call.arguments}}
                        for call in calls
                    ]
                out.append(entry)
            elif role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "tool_name": str(message.get("name") or ""),
                        "content": str(message.get("content") or ""),
                    }
                )
            else:
                out.append(
                    {"role": "user" if role != "system" else "system", "content": str(message.get("content") or "")}
                )
        return out

    @staticmethod
    def _convert_tools(tools: Sequence[ToolSpec]) -> list[dict]:
        """The package's tool specs in Ollama's tools format."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools
        ]

    async def stream(
        self,
        messages: list[dict],
        tools: Sequence[ToolSpec],
        *,
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[ChatDelta]:
        """Stream the reply as text deltas and whole tool calls."""
        converted = self._convert_messages(messages)
        options: dict[str, Any] = {"temperature": temperature, "num_predict": max_tokens}
        if self._model == CHAT_MODEL:
            options["stop"] = list(_CHAT_STOP)
        try:
            async with self._connection() as ollama:
                from scuti_ollama import ChatChunk

                stream = ollama.stream_chat(self._model, converted, tools=self._convert_tools(tools) or None,
                                            options=options, think=False)
                async with aclosing(stream):
                    async for piece in stream:
                        if not isinstance(piece, ChatChunk):
                            continue  # the final reply repeats the text
                        if piece.text or piece.tool_calls:
                            yield ChatDelta(
                                text=piece.text,
                                tool_calls=tuple(ToolCall(call.id, call.name, dict(call.arguments)) for call in piece.tool_calls),
                            )
        except FileNotFoundError:
            raise EngineFailed("The chat model is not pulled on the Ollama server. Pull it first.") from None
        except EngineFailed:
            raise
        except Exception:
            raise EngineFailed("The Ollama server could not be reached. Is it running?") from None

    async def ready(self) -> bool:
        try:
            async with self._connection() as ollama:
                return self._model in await ollama.list_models()
        except Exception:
            return False

    async def download(self) -> None:
        """Pull the chat model on the Ollama server."""
        try:
            async with self._connection() as ollama:
                await ollama.pull(self._model)
        except EngineFailed:
            raise
        except Exception:
            raise EngineFailed("The chat model could not be pulled. Is Ollama running? Try again.") from None


# --------------------------------------------------------------------------
# HTTP chat: POST /v1/chat/completions (SSE)
# --------------------------------------------------------------------------


class HttpChat(_HttpBase):
    """An OpenAI-compatible chat service at *url*, streamed over SSE."""

    _slot = "chat"

    def __init__(
        self,
        url: str,
        token: str = "",
        *,
        timeout_s: float = 300,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(url, token, timeout_s=timeout_s, client=client)

    @staticmethod
    def _convert_messages(messages: list[dict]) -> list[dict]:
        """The package's message dicts in the OpenAI chat format."""
        out: list[dict] = []
        for message in messages:
            role = message.get("role")
            if role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": str(message.get("content") or "")}
                calls = message.get("tool_calls") or ()
                if calls:
                    entry["tool_calls"] = [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {
                                "name": call.name,
                                "arguments": json.dumps(call.arguments),
                            },
                        }
                        for call in calls
                    ]
                out.append(entry)
            elif role == "tool":
                out.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(message.get("tool_call_id") or ""),
                        "content": str(message.get("content") or ""),
                    }
                )
            else:
                out.append(
                    {"role": "user" if role != "system" else "system", "content": str(message.get("content") or "")}
                )
        return out

    @staticmethod
    def _convert_tools(tools: Sequence[ToolSpec]) -> list[dict]:
        """The package's tool specs in the OpenAI tools format."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in tools
        ]

    async def stream(
        self,
        messages: list[dict],
        tools: Sequence[ToolSpec],
        *,
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[ChatDelta]:
        """Stream the reply as text deltas and whole tool calls.

        Tool calls arrive as fragments joined by index after the SSE stream ends.
        """
        deadline = asyncio.get_running_loop().time() + self._timeout_s
        model = await self.model()
        body = self._body(model, messages, tools, temperature, max_tokens)
        fragments: dict[int, dict[str, list[str]]] = {}
        try:
            async with AsyncExitStack() as stack:
                http = self._client
                if http is None:
                    http = await stack.enter_async_context(self._new_client())
                async with asyncio.timeout_at(deadline):
                    reply = await stack.enter_async_context(http.stream(
                        "POST", self._url + "/v1/chat/completions", headers=self._headers(),
                        follow_redirects=False, timeout=self._timeout_s, json=body,
                    ))
                    if reply.status_code in _BAD_INPUT:
                        raise InvalidInput("The service rejected that input.")
                    if not 200 <= reply.status_code < 300:
                        raise EngineFailed("The service could not reach the model.")
                    await _bound_reply(reply)
                lines = reply.aiter_lines()
                async with aclosing(lines):
                    finished = False
                    while True:
                        async with asyncio.timeout_at(deadline):
                            line = await anext(lines, None)
                        if line is None:
                            if not finished:
                                raise EngineFailed("The chat service ended its stream before finishing.")
                            break
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        if not data:
                            continue
                        piece = json.loads(data)
                        if not isinstance(piece, dict):
                            continue
                        if piece.get("error"):
                            raise EngineFailed("The chat model could not answer.")
                        choices = piece.get("choices")
                        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
                            continue
                        choice = choices[0]
                        finished |= bool(choice.get("finish_reason"))
                        delta = choice.get("delta")
                        if not isinstance(delta, dict):
                            continue
                        self._fragment_calls(delta, fragments)
                        text = delta.get("content")
                        if isinstance(text, str) and text:
                            yield ChatDelta(text=text)
            if fragments:
                calls = tuple(_whole_call(fragments[index]) for index in sorted(fragments))
                if len({call.id for call in calls}) != len(calls):
                    raise EngineFailed("The chat service sent duplicate tool calls.")
                yield ChatDelta(tool_calls=calls)
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
            raise EngineFailed("The chat service could not be reached.") from None
        except (ValueError, RecursionError):
            raise EngineFailed("The chat service sent an unreadable stream.") from None

    def _body(self, model: str, messages: list[dict], tools: Sequence[ToolSpec],
              temperature: float, max_tokens: int) -> dict:
        body = {
            "model": model,
            "messages": self._convert_messages(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            body["tools"] = self._convert_tools(tools)
        return body

    @staticmethod
    def _fragment_calls(delta: dict, fragments: dict[int, dict[str, list[str]]]) -> None:
        calls = delta.get("tool_calls")
        if calls is None:
            return
        if not isinstance(calls, list):
            raise EngineFailed("The chat service sent an unreadable tool call.")
        for piece in calls:
            if not isinstance(piece, dict):
                raise EngineFailed("The chat service sent an unreadable tool call.")
            index = piece.get("index", 0)
            if type(index) is not int or not 0 <= index < 64:
                raise EngineFailed("The chat service sent an invalid tool call index.")
            fragment = fragments.setdefault(index, {"id": [], "name": [], "arguments": []})
            identifier = piece.get("id")
            if isinstance(identifier, str) and identifier:
                if fragment["id"] != [identifier]:
                    fragment["id"].append(identifier)
            function = piece.get("function")
            if isinstance(function, dict):
                for field in ("name", "arguments"):
                    value = function.get(field)
                    if isinstance(value, str) and value:
                        fragment[field].append(value)


def _whole_call(fragment: dict[str, list[str]]) -> ToolCall:
    """Do not run calls with incomplete or unreadable arguments."""
    identifier, name = "".join(fragment["id"]), "".join(fragment["name"])
    payload = "".join(fragment["arguments"])
    arguments = json.loads(payload) if payload else {}
    if not identifier or not name or not isinstance(arguments, dict):
        raise EngineFailed("The chat service sent an unreadable tool call.")
    return ToolCall(id=identifier, name=name, arguments=arguments)


# --------------------------------------------------------------------------
# Built-in speech: scuti_tts_piper
# --------------------------------------------------------------------------


async def download_piper(folder: str | Path) -> None:
    """Pull every built-in Piper voice into *folder* (off the event loop)."""
    try:
        import scuti_tts_piper
    except ImportError:
        raise EngineFailed("Install scuti-converse[builtin] to use the built-in speech model.") from None
    try:
        for voice in VOICES:
            await scuti_tts_piper.download(folder, voice)
    except Exception:
        raise EngineFailed("The built-in speech model could not be downloaded. Try again.") from None


class PiperSpeaker:
    """The built-in Piper voices: weights in *folder*, one loaded Piper per voice.

    It never downloads by itself; call :func:`download_piper` first when the
    weights are missing. A failed load may be retried on the next use.
    """

    def __init__(self, folder: str | Path) -> None:
        self._folder = Path(folder)
        self._lock = asyncio.Lock()
        self._voices: dict[str, Any] = {}
        self._inference = {voice: asyncio.Lock() for voice in VOICES}

    async def _load(self, voice: str) -> Any:
        loaded = self._voices.get(voice)
        if loaded is not None:
            return loaded
        return await _finish_native(self._lock, lambda: self._load_locked(voice))

    async def _load_locked(self, voice: str) -> Any:
        loaded = self._voices.get(voice)
        if loaded is not None:
            return loaded
        try:
            import scuti_tts_piper
            loaded = await scuti_tts_piper.Piper.load(self._folder, voice)
        except ImportError:
            raise EngineFailed("Install scuti-converse[builtin] to use the built-in speech model.") from None
        except FileNotFoundError:
            raise EngineFailed("The built-in speech model weights are missing. Download the voices first.") from None
        except Exception:
            raise EngineFailed("The built-in speech model could not be loaded. Try again.") from None
        self._voices[voice] = loaded
        return loaded

    async def speak(self, text: str, *, voice: str, speed: float) -> AsyncIterator[SpeechChunk]:
        """Synthesize *text* and yield PCM chunks of at most 0.5 s."""
        name = VOICES[0] if voice == "default" else voice
        if name not in VOICES:
            raise InvalidInput("That voice is not one this speaker knows.")
        piper = await self._load(name)
        try:
            wav = await _finish_native(self._inference[name], lambda: piper.synthesize(text, voice=name, speed=speed))
        except ValueError:
            raise InvalidInput("The speech model rejected that text or speed.") from None
        except Exception:
            raise EngineFailed("The built-in speech model could not speak that text.") from None
        rate, pcm = await asyncio.to_thread(_wav_pcm, wav)
        for chunk in _pcm_chunks(pcm, rate):
            yield SpeechChunk(rate=rate, pcm=chunk)

    async def ready(self) -> bool:
        try:
            import scuti_tts_piper  # noqa: F401
            return await asyncio.to_thread(self._downloaded, VOICES[0])
        except Exception:
            return False

    def _downloaded(self, voice: str) -> bool:
        locale, speaker, quality = voice.split("-")
        base = self._folder / locale.split("_")[0] / locale / speaker / quality / voice
        return base.with_suffix(".onnx").is_file() and base.with_suffix(".onnx.json").is_file()

    async def download(self) -> None:
        """Pull the weights this connector reads from; safe while a voice is loaded."""
        await download_piper(self._folder)


# --------------------------------------------------------------------------
# HTTP speech: POST /v1/audio/speech
# --------------------------------------------------------------------------


class HttpSpeaker(_HttpBase):
    """An OpenAI-compatible speech service at *url*."""

    _slot = "speech"

    async def speak(self, text: str, *, voice: str, speed: float) -> AsyncIterator[SpeechChunk]:
        """POST JSON to ``{url}/v1/audio/speech``; reply is WAV bytes, chunked.

        ``voice`` is sent as given: ``"default"`` asks for the service's loaded
        voice; a voice the service does not have comes back as ``InvalidInput``.
        """
        model = await self.model()
        body: dict = {
            "input": text,
            "voice": voice,
            "response_format": "wav",
            "speed": speed,
            "model": model,
        }
        own = self._client is None
        http = self._client if self._client is not None else self._new_client()
        try:
            _, wav = await self._request(http, "POST", "/v1/audio/speech", json=body)
        finally:
            if own:
                await http.aclose()
        if wav[:4] != b"RIFF" or wav[8:12] != b"WAVE":
            raise EngineFailed("The speech service did not return audio.")
        rate, pcm = await asyncio.to_thread(_wav_pcm, wav)
        for chunk in _pcm_chunks(pcm, rate):
            yield SpeechChunk(rate=rate, pcm=chunk)


# --------------------------------------------------------------------------
# WAV helpers
# --------------------------------------------------------------------------


def _wav_pcm(wav: bytes) -> tuple[int, bytes]:
    """The sample rate and PCM bytes of a WAV file."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as handle:
            rate = handle.getframerate()
            frames = handle.getnframes()
            if handle.getnchannels() != 1 or handle.getsampwidth() != 2 or rate < 2:
                raise EngineFailed("The speech engine did not return 16-bit mono audio.")
            if not 0 < frames * 2 <= _MAX_REPLY_BYTES:
                raise EngineFailed("The speech engine returned an invalid audio length.")
            pcm = handle.readframes(frames)
            if len(pcm) != frames * 2:
                raise EngineFailed("The speech engine sent incomplete audio.")
            # wave exposes native-endian samples; the wire always uses little endian.
            if sys.byteorder == "big":
                samples = array.array("h", pcm)
                samples.byteswap()
                pcm = samples.tobytes()
    except (wave.Error, EOFError):
        raise EngineFailed("The speech engine made an unreadable reply.") from None
    return rate, pcm


def _pcm_chunks(pcm: bytes, rate: int) -> Iterator[bytes]:
    """Split 16-bit mono PCM into chunks of at most half a second."""
    size = int(rate * 2 * _MAX_CHUNK_SECONDS)
    size -= size % 2  # whole 16-bit samples only
    if size <= 0:
        size = 2
    for start in range(0, len(pcm), size):
        yield pcm[start : start + size]


# --------------------------------------------------------------------------
# OpenAI and Anthropic
# --------------------------------------------------------------------------

_OPENAI_URL = "https://api.openai.com"
_ANTHROPIC_URL = "https://api.anthropic.com"
_OPENAI_PCM_RATE = 24000  # OpenAI's "pcm" speech: 16-bit mono at 24 kHz


class _Named(_HttpBase):
    """A connector whose model the user names; the provider is asked that it exists."""

    def __init__(
        self,
        model: str,
        token: str,
        url: str,
        *,
        timeout_s: float = 110,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(url, token, timeout_s=timeout_s, client=client)
        self._name = model

    async def model(self) -> str:
        if self._model is None or time.monotonic() - self._model_at >= _MODELS_TTL_S:
            own = self._client is None
            http = self._client if self._client is not None else self._new_client()
            try:
                await self._request(http, "GET", f"/v1/models/{quote(self._name, safe='')}")
            except InvalidInput:
                raise EngineFailed("The model could not be read.") from None
            finally:
                if own:
                    await http.aclose()
            self._model, self._model_at = self._name, time.monotonic()
        return self._name


class OpenAITranscriber(_Named, HttpTranscriber):
    """Transcription by OpenAI with the model you name."""

    def __init__(self, model: str, token: str, url: str = "", **options: Any) -> None:
        super().__init__(model, token, url or _OPENAI_URL, **options)


class OpenAISpeaker(_Named, HttpSpeaker):
    """Speech by OpenAI. The "default" voice is ``alloy``."""

    def __init__(self, model: str, token: str, url: str = "", **options: Any) -> None:
        super().__init__(model, token, url or _OPENAI_URL, **options)

    async def speak(self, text: str, *, voice: str, speed: float) -> AsyncIterator[SpeechChunk]:
        # Raw PCM: a streamed WAV header need not carry the real length.
        body = {"model": await self.model(), "input": text, "voice": "alloy" if voice == "default" else voice,
                "response_format": "pcm", "speed": speed}
        own = self._client is None
        http = self._client if self._client is not None else self._new_client()
        try:
            _, pcm = await self._request(http, "POST", "/v1/audio/speech", json=body)
        finally:
            if own:
                await http.aclose()
        if not pcm or len(pcm) % 2:
            raise EngineFailed("The speech service did not return audio.")
        for chunk in _pcm_chunks(pcm, _OPENAI_PCM_RATE):
            yield SpeechChunk(rate=_OPENAI_PCM_RATE, pcm=chunk)


class OpenAIChat(_Named, HttpChat):
    """Chat by OpenAI with the model you name."""

    def __init__(self, model: str, token: str, url: str = "", *, timeout_s: float = 300, **options: Any) -> None:
        super().__init__(model, token, url or _OPENAI_URL, timeout_s=timeout_s, **options)

    def _body(self, model, messages, tools, temperature, max_tokens) -> dict:
        body = super()._body(model, messages, tools, temperature, max_tokens)
        body["max_completion_tokens"] = body.pop("max_tokens")
        return body


class AnthropicChat(_Named):
    """Chat by Anthropic (``/v1/messages``), streamed.

    ``temperature`` is not sent: current Anthropic models refuse it.
    """

    def __init__(self, model: str, token: str, url: str = "", *, timeout_s: float = 300, **options: Any) -> None:
        super().__init__(model, token, url or _ANTHROPIC_URL, timeout_s=timeout_s, **options)

    def _headers(self) -> dict[str, str]:
        return {"Accept-Encoding": "identity", "x-api-key": self._token, "anthropic-version": "2023-06-01"}

    @staticmethod
    def _convert_messages(messages: list[dict]) -> tuple[str, list[dict]]:
        """(system prompt, messages). Tool results are user content, and neighbours of one role are joined."""
        system: list[str] = []
        out: list[dict] = []
        for message in messages:
            role, text = message.get("role"), str(message.get("content") or "")
            if role == "system":
                system.append(text)
                continue
            if role == "tool":
                role, blocks = "user", [{"type": "tool_result",
                                         "tool_use_id": str(message.get("tool_call_id") or ""), "content": text}]
            else:
                role = "assistant" if role == "assistant" else "user"
                blocks = [{"type": "text", "text": text}] if text else []
                blocks += [{"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments}
                           for call in message.get("tool_calls") or ()]
            if not blocks:
                continue
            if out and out[-1]["role"] == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": blocks})
        return "\n\n".join(system), out

    async def stream(
        self,
        messages: list[dict],
        tools: Sequence[ToolSpec],
        *,
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[ChatDelta]:
        """Stream the reply as text deltas and whole tool calls; thinking is never passed on."""
        deadline = asyncio.get_running_loop().time() + self._timeout_s
        system, converted = self._convert_messages(messages)
        body: dict = {"model": await self.model(), "messages": converted, "max_tokens": max_tokens, "stream": True}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
                             for tool in tools]
        fragments: dict[int, dict[str, list[str]]] = {}
        stop = None
        try:
            async with AsyncExitStack() as stack:
                http = self._client
                if http is None:
                    http = await stack.enter_async_context(self._new_client())
                async with asyncio.timeout_at(deadline):
                    reply = await stack.enter_async_context(http.stream(
                        "POST", self._url + "/v1/messages", headers=self._headers(),
                        follow_redirects=False, timeout=self._timeout_s, json=body,
                    ))
                    if reply.status_code in _BAD_INPUT:
                        raise InvalidInput("The service rejected that input.")
                    if not 200 <= reply.status_code < 300:
                        raise EngineFailed("The service could not reach the model.")
                    await _bound_reply(reply)
                lines = reply.aiter_lines()
                async with aclosing(lines):
                    while True:
                        async with asyncio.timeout_at(deadline):
                            line = await anext(lines, None)
                        if line is None:
                            raise EngineFailed("The chat service ended its stream before finishing.")
                        if not line.startswith("data:"):
                            continue
                        event = json.loads(line[5:].strip())
                        kind = event.get("type")
                        if kind == "message_stop":
                            break
                        if kind == "error":
                            raise EngineFailed("The chat model could not answer.")
                        if kind == "message_delta":
                            stop = event.get("delta", {}).get("stop_reason")
                        elif kind == "content_block_start" and event.get("content_block", {}).get("type") == "tool_use":
                            block = event["content_block"]
                            fragments[event["index"]] = {"id": [block["id"]], "name": [block["name"]], "arguments": []}
                        elif kind == "content_block_delta":
                            delta = event["delta"]
                            if delta.get("type") == "text_delta" and delta.get("text"):
                                yield ChatDelta(text=delta["text"])
                            elif delta.get("type") == "input_json_delta":
                                fragments[event["index"]]["arguments"].append(delta["partial_json"])
            if stop == "refusal" or (stop == "max_tokens" and fragments):
                raise EngineFailed("The chat model could not finish its answer.")
            if fragments:
                yield ChatDelta(tool_calls=tuple(_whole_call(fragments[index]) for index in sorted(fragments)))
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
            raise EngineFailed("The chat service could not be reached.") from None
        except (ValueError, RecursionError, KeyError, TypeError, AttributeError):
            raise EngineFailed("The chat service sent an unreadable stream.") from None
