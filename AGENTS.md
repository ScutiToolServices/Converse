# Converse

Voice agent: a package `scuti_converse` and a service on port 29405. Design: `_plan/design.md`.

## Commands

- Install: `uv sync --extra service` (add `--extra builtin` for the built-in models). Set `UV_CACHE_DIR=D:/User/.uv-cache`.
- Test: `uv run --no-sync pytest -q` (fake models).
- Run: `uv run --no-sync python -m scuti_converse.service --dotenv`.

## Rules

- Package code is in `src/scuti_converse/`. It imports no web server, `scuti_tool_common`, or model library at module level.
- `session.py` is the conversation loop; `connectors.py` the three model jobs; `tools.py` MCP tool servers.
- The service in `service/` adds no conversation logic.
- Workspace rules and the `tool-service-build` skill apply.
