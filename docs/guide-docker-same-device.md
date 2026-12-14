# Converse: Docker on this PC

Needs Docker with Compose v2, the `citadel_core` network (`docker network create citadel_core`) and, for the built-in
chat model, [Ollama](https://ollama.com) running on this PC.

## Settings

`.env` beside `docker-compose.yml` (copy `.env.example`) holds only what the admin page cannot change:

| Variable | Default | Effect |
|---|---|---|
| `SERVICE_ADMIN_PASSWORD` | empty | Unlocks `/admin/` and turns token checks on. Required for Docker and any non-loopback address. |
| `SERVICE_HOST` / `SERVICE_PORT` | `127.0.0.1` / `29405` | Listen address outside Docker. |
| `SERVICE_BIND` | `0.0.0.0` | Docker only: address the port is published on. A loopback value hides it from ServiceHub. |
| `BUILTIN` | `1` | Docker only: `0` leaves the built-in Whisper and Piper libraries out of the image. |

Everything else is set on the admin page.

## Start

```bash
docker compose up -d --build
```

Then open `/admin/`, press **Download** for the built-ins or save a server per job, and make a token per caller. From
inside the container a server on this PC is `http://host.docker.internal:<port>`, not `127.0.0.1`.

Open the talk page at `http://127.0.0.1:29405/`.

## Updating

`docker compose up -d --build`. Weights, tokens and settings stay in the `converse_data` volume.

## Problems

| Symptom | Likely cause |
|---|---|
| "weights are missing" | Press **Download** on the admin page. |
| "Ollama server could not be reached" | Start Ollama, or point Chat at another server. |
| 401 | No token, a wrong token, or no username. |
| No microphone | Plain http on another host, or a frame without permission. |
| Refuses to start | Non-loopback address with no `SERVICE_ADMIN_PASSWORD`. |
