# Converse

A voice agent: you talk, it answers aloud, you can interrupt it, and it can use tools. It comes as the Python
package `scuti_converse` and as a self-hosted service on port `29405`.

| Part | What you get |
|---|---|
| Package | `Session` and the model connectors, for your own program |
| Service | A talk page, a WebSocket for programs, a tool-servers page and an admin page |

## Models

| Job | Built-in | LocalRouter (or compatible) | OpenAI | Anthropic |
|---|---|---|---|---|
| Speech to text | Whisper `base.en`, CPU | `HttpTranscriber(url, token)` | `OpenAITranscriber(model, key)` | no |
| Chat | LFM3 1.7B on your Ollama | `HttpChat(url, token)` | `OpenAIChat(model, key)` | `AnthropicChat(model, key)` |
| Speech | Piper, CPU | `HttpSpeaker(url, token)` | `OpenAISpeaker(model, key)` | no |

Built-in voices: `en_US-hfc_female-medium` (also `default`), `en_US-danny-low`, `en_US-ryan-low`.
Nothing downloads by itself: press **Download** on the admin page, or call `download()` on each built-in connector.

## Run the service

1. Nothing to configure: `.env` is optional and holds no password.
2. Start it with `run.bat` (this PC) or `docker compose up -d --build`.
3. Open `/admin/`, enter the setup code from the startup log and choose an admin password. Then download the built-ins or save a server per job, and make a token for each caller.
4. Open `/`, enter a username and the token, and press **Start**.

See [deployment.md](deployment.md) for the ways to run it.

## Admin page

`/admin/` downloads the built-in models, sets a server per job, makes callers' tokens and changes the voice, prompt and
limits. `/tools` adds MCP tool servers and ticks the tools the agent may call. See
the [admin setup guide](docs/guide-web-ui.md#admin-setup) for first-run setup and `reset-password`.

## Service API

| Route | Needs | Does |
|---|---|---|
| `POST /api/ticket` | token, `X-Requester-Username` | A single-use ticket, valid 30 s |
| `WS /ws?ticket=...` | ticket | A conversation, for browsers |
| `WS /api/converse` | token, `X-Requester-Username` | A conversation, for programs |
| `GET /health` | nothing | `{"ok": true, "ready": bool}` |

After setup, `/api` and `/mcp` always need a caller token in `X-Internal-Token`. Browser clients use the token to get a ticket before connecting to `/ws`.

The client sends 16 kHz mono 16-bit PCM as binary frames and `{"type": "stop"}` to end. The server sends JSON events
(`ready`, `speech_start`, `interrupted`, `transcript`, `reply_text`, `tool`, `audio`, `turn_end`, `error`) and the
reply audio as binary. On `speech_start` or `interrupted`, stop playing and drop queued audio.

Close codes: `1000` ended, `1008` refused, `1009` frame too large, `1013` all conversations in use.

## Use the package

```python
from scuti_converse import EnergyVad, McpTools, OllamaChat, PiperSpeaker, Session, WhisperTranscriber

session = Session(
    WhisperTranscriber("models/whisper"), OllamaChat(), PiperSpeaker("models/piper"),
    vad=EnergyVad(0.015),
    send_json=send_event,     # async, receives the events above
    send_bytes=play_audio,    # async, receives 16-bit mono PCM
    tools=[McpTools("http://127.0.0.1:29406/mcp", token, allowed={"search"})],
)
await session.feed(pcm)       # microphone audio, any chunk size
await session.close()
```

The built-ins need `scuti-converse[builtin]`, and MCP tools need `scuti-converse[tools]`.

## Limits worth knowing

- A turn runs at most 4 rounds of tool calls. A tool that has started is not cancelled when you interrupt.
- There is no confirmation step: only tick tools you are happy to have run from speech.
- The username is not verified; it is passed on to tool servers.
- The voice detector is a loudness gate, so a noisy room needs a higher threshold.
- The last 8 turns are remembered in memory only.
- The built-in chat model runs with reasoning off: it answers fast, but now and then calls a tool that was not needed.

## Documentation

- [deployment.md](deployment.md)
- [docs/purpose.md](docs/purpose.md)
- [docs/guide-web-ui.md](docs/guide-web-ui.md)
- [docs/guide-docker-same-device.md](docs/guide-docker-same-device.md)
- [docs/guide-docker-deployment-device.md](docs/guide-docker-deployment-device.md)
- [docs/guide-no-docker-same-device.md](docs/guide-no-docker-same-device.md)
- [CHANGELOG.md](CHANGELOG.md)
