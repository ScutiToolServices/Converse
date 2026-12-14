# Converse

A voice agent: you talk, it answers aloud, you can interrupt it, and it can use tools. It comes as the Python
package `scuti_converse`; the self-hosted service is not built yet.

## Built-in models

| Job | Built-in connector | Other connector |
|---|---|---|
| Speech to text | `WhisperTranscriber(folder)` (Whisper `base.en`, CPU) | `HttpTranscriber(url, token)` |
| Chat | `OllamaChat()` (LFM3 1.7B on a running Ollama) | `HttpChat(url, token)` |
| Speech | `PiperSpeaker(folder)` (CPU) | `HttpSpeaker(url, token)` |

The HTTP connectors speak LocalRouter's routes. For OpenAI use `OpenAITranscriber(model, key)`, `OpenAIChat(model, key)`
and `OpenAISpeaker(model, key)`; for Anthropic, `AnthropicChat(model, key)`. Voices: `en_US-hfc_female-medium` (also `default`),
`en_US-danny-low`, `en_US-ryan-low`. Over HTTP, `default` means the voice the service has loaded.

The built-ins need `scuti-converse[builtin]`, and MCP tools need `scuti-converse[tools]`. Nothing downloads by
itself: call `download()` on each built-in connector first.

## Use

```python
from scuti_converse import EnergyVad, McpTools, OllamaChat, PiperSpeaker, Session, WhisperTranscriber

session = Session(
    WhisperTranscriber("models/whisper"), OllamaChat(), PiperSpeaker("models/piper"),
    vad=EnergyVad(0.015),
    send_json=send_event,     # async, receives the events below
    send_bytes=play_audio,    # async, receives 16-bit mono PCM
    tools=[McpTools("http://127.0.0.1:29407/mcp", token, allowed={"search"})],
)
await session.feed(pcm)       # microphone audio: 16 kHz mono 16-bit, any chunk size
await session.close()
```

Events: `speech_start`, `interrupted`, `transcript`, `reply_text`, `tool`, `audio` (sample rate), `turn_end`,
`error`. On `speech_start` or `interrupted`, a client should stop playing and drop queued audio.

## Tools

A turn runs at most 4 rounds of tool calls. A tool that has started is not cancelled when you interrupt. There is
no confirmation step: only allow tools you are happy to have run from speech.

## Limits

The built-in chat model runs with its reasoning off: it answers in about half a second and always says something,
but it now and then calls a tool that was not needed. A LocalRouter or other chat service keeps its own setting.

The voice detector is a loudness gate, so a noisy room needs a higher threshold. The last 8 turns are remembered
in memory only.
