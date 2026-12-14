# Purpose

**Kind:** live speech → spoken reply

**Tags:** `cpu`, `http`, `websocket`

| | |
|---|---|
| Input | Microphone audio (16 kHz mono PCM) over a WebSocket. |
| Output | The reply as audio, plus transcript and tool events. |
| Needs | Ollama for the built-in chat model; or a LocalRouter / compatible server, OpenAI or Anthropic per job. |
| Runs on | CPU. Only Ollama uses a GPU, on the host. |

**Use for:** talking with an agent that can call tools and be interrupted.
**Not for:** transcribing files (see `Scribe`) or reading text aloud (see `Bard`).
