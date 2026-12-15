# Changelog

## Unreleased

- **Breaking:** `SERVICE_ADMIN_PASSWORD` is no longer read. On the first start, open `/admin/`, enter the setup code from the log and choose a password. `/api` and `/mcp` answer 403 until then, and always need a caller token. Existing tokens and settings are kept.
- `run.bat` can reset a lost admin password.
## 3.0.0 - 2026-12-15

- Set the first admin password at `/admin/` with the one-time code from the startup log. Remove the old `SERVICE_ADMIN_PASSWORD` override; the service no longer reads it. The password hash stays in `admin.db` beside the caller token store.
- `/api` and `/mcp` block requests until setup is complete. After setup, callers need a token in `X-Internal-Token`, even on loopback. `/health` stays open.
- Choose **Reset the admin password** in `run.bat` or run the `reset-password` command to print a new setup code. Existing caller tokens, settings, connections and stored files are kept.
- Program WebSocket clients send a caller token. Browser clients use the token to obtain a single-use ticket.

## 2.0.0 - 2026-12-14

Converse is rebuilt as a package and a service. Breaking changes from the old service:

- New package `scuti_converse`; the service is `python -m scuti_converse.service`.
- Built-in models run in the service (Whisper, Piper) or on your Ollama (LFM3). Each job can instead use LocalRouter,
  OpenAI or Anthropic.
- New talk page at `/`, tool servers at `/tools`, admin page at `/admin/`; callers each get their own token.
