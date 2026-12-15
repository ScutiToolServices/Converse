"""The Converse service: HTTP and WebSocket routes around the ``scuti_converse`` package."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from scuti_tool_common.admin import Backends, Slot, Usage, mount_admin, register
from scuti_tool_common.admin_auth import AdminAuth, AttemptGate, AuthError
from scuti_tool_common.middleware import TokenMiddleware
from scuti_tool_common.runtime import Config
from scuti_tool_common.tokens import TokenStore
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket

from .backend import APIS, CHAT, SPEECH, STT, Models, probe
from .config import Settings
from .options import live, make_config
from .sockets import Talk
from .tickets import TicketStore
from .toolservers import ToolServerStore

ICONS_DIR = Path(__file__).parent / "icons"
WEB_DIR = Path(__file__).parent / "web"
_CSP = "default-src 'self'; script-src 'self' blob:"  # blob: is the microphone worklet
_HINT = "http://127.0.0.1:29656"
_PAGES = {
    "/": ("index.html", "text/html"),
    "/tools": ("tools.html", "text/html"),
    "/talk.js": ("talk.js", "application/javascript"),
    "/talk.css": ("talk.css", "text/css"),
    "/tools.js": ("tools.js", "application/javascript"),
}
CONNECT = {
    "host": "converse",
    "port": 29405,
    "paths": [
        {"label": "Talk page", "method": "GET", "path": "/"},
        {"label": "Conversation, for programs", "method": "WS", "path": "/api/converse"},
        {"label": "Ticket for a browser", "method": "POST", "path": "/api/ticket"},
        {"label": "Health, no token", "method": "GET", "path": "/health"},
    ],
}


def _username(headers) -> str:
    name = headers.get("x-requester-username", "").strip()
    return name if len(name) <= 64 and name.isprintable() else ""


def build_app(settings: Settings, config: Config | None = None, models=None) -> Starlette:
    """Build the service. ``models`` replaces the model connectors (used by tests)."""
    data_dir = settings.data_dir
    auth = AdminAuth(data_dir)
    if config is None:
        config = make_config(settings)
    settings = live(settings, config)
    backends = Backends(data_dir / "backends.json")
    tokens = TokenStore(data_dir / "tokens.json", "converse_")
    usage = Usage()
    models = models or Models(settings, backends)
    tool_servers = ToolServerStore(data_dir / "tool_servers.json")
    tickets = TicketStore()
    talk = Talk(settings, models, tool_servers, usage)
    mcp = FastMCP(name="converse", host=settings.host, port=settings.port)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(request: Request) -> Response:
        try:
            async with asyncio.timeout(4.5):
                ready = await models.ready()
        except Exception:
            logging.getLogger(__name__).debug("Readiness check failed", exc_info=True)
            ready = False
        return JSONResponse({"ok": True, "ready": ready})

    @mcp.custom_route("/api/ticket", methods=["POST"])
    async def ticket(request: Request) -> Response:
        owner = _username(request.headers)
        if not owner:
            return JSONResponse({"error": "identity_required", "message": "Send X-Requester-Username."},
                                status_code=401)
        return JSONResponse({"ticket": tickets.create(owner)})

    async def status() -> list[dict[str, str]]:
        return [*await models.describe(),
                {"label": "Conversations now", "value": f"{talk.active} of {settings.max_sessions}"}]

    register(
        mcp, connect=CONNECT, service="Converse", auth=auth, usage=usage,
        backends=backends, tokens=tokens, status=status, config=config, download=models.download,
        slots=[
            Slot(STT, "Speech to text", "Empty runs the built-in Whisper model. Or LocalRouter (or compatible) "
                 "or OpenAI.", probe(STT), _HINT, apis=APIS[STT]),
            Slot(CHAT, "Chat", "Empty runs the built-in LFM3 model on your Ollama server. Or LocalRouter "
                 "(or compatible), OpenAI or Anthropic.", probe(CHAT), _HINT, apis=APIS[CHAT]),
            Slot(SPEECH, "Speech", "Empty runs the built-in Piper voices. Or LocalRouter (or compatible) "
                 "or OpenAI.", probe(SPEECH), _HINT, apis=APIS[SPEECH]),
        ],
    )
    password_gate = AttemptGate()

    async def denied(request: Request) -> Response | None:
        if await asyncio.to_thread(auth.needs_setup):
            return JSONResponse({"detail": "Admin setup is required. Set it up on /admin/ first."}, status_code=401)
        given = request.headers.get("x-admin-password", "")
        if not given:
            return JSONResponse({"detail": "Admin sign-in required."}, status_code=401)
        try:
            await password_gate.check(lambda: auth.check_password(given))
        except AuthError as error:
            return JSONResponse({"detail": str(error)}, status_code=error.status)
        return None

    @mcp.custom_route("/admin/tool-servers", methods=["GET"])
    async def list_servers(request: Request) -> Response:
        if (refused := await denied(request)) is not None:
            return refused
        return JSONResponse({"servers": await tool_servers.listing()})

    @mcp.custom_route("/admin/tool-servers/{name}", methods=["PUT", "DELETE"])
    async def change_server(request: Request) -> Response:
        if (refused := await denied(request)) is not None:
            return refused
        name = request.path_params["name"]
        if request.method == "DELETE":
            await tool_servers.delete(name)
        else:
            try:
                body = await request.json()
                if not isinstance(body, dict):
                    raise ValueError("Send a JSON object.")
                await tool_servers.save(name, body.get("url"), body.get("token"), body.get("enabled", []))
            except ValueError as error:
                return JSONResponse({"message": str(error)}, status_code=422)
        return JSONResponse({"servers": await tool_servers.listing()})

    app = mcp.streamable_http_app()

    async def browser_socket(socket: WebSocket) -> None:
        owner = tickets.consume(socket.query_params.get("ticket", ""))
        await (talk.run(socket, owner) if owner else talk.refuse(socket))

    async def program_socket(socket: WebSocket) -> None:
        # TokenMiddleware has already checked the token on /api/.
        owner = _username(socket.headers)
        await (talk.run(socket, owner) if owner else talk.refuse(socket))

    def page(name: str, media_type: str):
        content = (WEB_DIR / name).read_bytes()

        async def serve(request: Request) -> Response:
            return Response(content, media_type=media_type,
                            headers={"Cache-Control": "no-cache", "Content-Security-Policy": _CSP,
                                     "X-Content-Type-Options": "nosniff"})

        return serve

    app.router.routes.extend(Route(path, page(*file), methods=["GET"]) for path, file in _PAGES.items())
    app.router.routes.append(WebSocketRoute("/ws", browser_socket))
    app.router.routes.append(WebSocketRoute("/api/converse", program_socket))

    session_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application: Starlette):
        await asyncio.to_thread(data_dir.mkdir, parents=True, exist_ok=True)
        await auth.log_setup_code(logging.getLogger(__name__))
        async with session_lifespan(application) as state:
            yield state

    app.router.lifespan_context = lifespan
    mount_admin(app, override_dir=ICONS_DIR)
    app.add_middleware(TokenMiddleware, tokens=tokens, auth=auth)
    return app
