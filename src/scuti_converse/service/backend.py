"""Which connector runs each model job: the built-in model, or the server saved on the admin page."""
from __future__ import annotations

import asyncio

from scuti_tool_common.admin import Backends, ProbeError

from scuti_converse import (
    AnthropicChat,
    HttpChat,
    HttpSpeaker,
    HttpTranscriber,
    OllamaChat,
    OpenAIChat,
    OpenAISpeaker,
    OpenAITranscriber,
    PiperSpeaker,
    WhisperTranscriber,
)

STT, CHAT, SPEECH = "stt", "chat", "speech"
SLOTS = (STT, CHAT, SPEECH)
APIS = {STT: ("localrouter", "openai"), CHAT: ("localrouter", "openai", "anthropic"), SPEECH: ("localrouter", "openai")}
_LOCALROUTER = {STT: HttpTranscriber, CHAT: HttpChat, SPEECH: HttpSpeaker}
_PROVIDERS = {
    (STT, "openai"): OpenAITranscriber,
    (CHAT, "openai"): OpenAIChat,
    (CHAT, "anthropic"): AnthropicChat,
    (SPEECH, "openai"): OpenAISpeaker,
}


def probe(slot: str):
    """The admin page's Test button for a LocalRouter address (ToolCommon tests OpenAI and Anthropic itself)."""

    async def run(url: str, token: str) -> str:
        try:
            async with asyncio.timeout(5):
                model = await _LOCALROUTER[slot](url, token).model()
        except Exception:
            raise ProbeError("Could not find a model for this job at that address.") from None
        return f"Connected; model: {model}"

    return run


class Models:
    """Built-in models are created once and shared by every conversation, so weights load once."""

    def __init__(self, settings, backends: Backends) -> None:
        self._settings = settings
        self._backends = backends
        folder = settings.data_dir / "models"
        self._whisper = WhisperTranscriber(folder / "whisper")
        self._piper = PiperSpeaker(folder / "piper")
        self._ollama: tuple[str, OllamaChat] | None = None

    def _builtin(self, slot: str):
        if slot == STT:
            return self._whisper
        if slot == SPEECH:
            return self._piper
        url = self._settings.ollama_url
        if self._ollama is None or self._ollama[0] != url:
            self._ollama = (url, OllamaChat(url))
        return self._ollama[1]

    def _connector(self, slot: str):
        saved = self._backends.get(slot)
        if saved is None:
            return self._builtin(slot)
        url, token = saved
        api, model = self._backends.provider(slot)
        if api == "localrouter":
            return _LOCALROUTER[slot](url, token)
        return _PROVIDERS[slot, api](model, token, url)

    async def connectors(self) -> tuple:
        """(transcriber, chat, speaker) as saved now."""
        return await self._backends.call(lambda: tuple(self._connector(slot) for slot in SLOTS))

    async def ready(self) -> bool:
        connectors = await self.connectors()
        return all(await asyncio.gather(*(connector.ready() for connector in connectors)))

    async def download(self) -> None:
        """Pull all three built-in models. The chat model is pulled by the Ollama server."""
        await self._whisper.download()
        await self._piper.download()
        await self._builtin(CHAT).download()

    async def describe(self) -> list[dict[str, str]]:
        saved = await self._backends.call(lambda: [self._backends.get(slot) for slot in SLOTS])
        labels = ("Speech to text", "Chat", "Speech")
        return [{"label": label, "value": "connected server" if row else "built-in model"}
                for label, row in zip(labels, saved)]
