# Converse: without Docker, on Windows

Needs uv (`winget install astral-sh.uv`) and, for the built-in chat model, Ollama.

`run.bat run` installs both extras, loads `.env` and starts the service on `http://127.0.0.1:29405`. For a smaller
install that only connects to model servers:

```bash
uv sync --python 3.12 --extra service
uv run --no-sync python -m scuti_converse.service --dotenv
```

Complete [admin setup](guide-web-ui.md#admin-setup) with the code from the console.

Stop with Ctrl+C. Settings are listed in [guide-docker-same-device.md](guide-docker-same-device.md#settings).

## Tests

```bash
uv sync --extra service
uv run --no-sync pytest -q
```

They use fake models.
