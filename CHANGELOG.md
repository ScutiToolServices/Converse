# Changelog

## 2.0.0 - 2026-12-14

Converse is rebuilt as a package and a service. Breaking changes from the old service:

- New package `scuti_converse`; the service is `python -m scuti_converse.service`.
- Built-in models run in the service (Whisper, Piper) or on your Ollama (LFM3). Each job can instead use LocalRouter,
  OpenAI or Anthropic.
- New talk page at `/`, tool servers at `/tools`, admin page at `/admin/`; callers each get their own token.
