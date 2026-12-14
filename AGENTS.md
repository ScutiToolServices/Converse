# Converse

Voice agent: a package `scuti_converse` and, in wave 2, a service on port 29405. Design: `_plan/design.md`.

- Package code is in `src/scuti_converse/`. It imports no web server, `scuti_tool_common`, or model library at module level.
- `session.py` is the conversation loop; `connectors.py` the three model jobs; `tools.py` MCP tool servers.
- Tests: `uv run pytest -q` (`tests/test_package.py`, fake models).
- Workspace rules and the `tool-service-build` skill apply.
