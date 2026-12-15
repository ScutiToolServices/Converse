"""The service around the package, with fake models. Skipped where the service extra is not installed."""
import array
import asyncio

import pytest

pytest.importorskip("scuti_tool_common")

from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from scuti_converse import (AnthropicChat, ChatDelta, HttpSpeaker, OllamaChat, OpenAITranscriber, PiperSpeaker,
                            SpeechChunk, WhisperTranscriber)
from scuti_converse.service.app import build_app
from scuti_tool_common.admin_auth import AdminAuth
from scuti_converse.service.backend import Models
from scuti_converse.service.config import Settings
from scuti_converse.service.toolservers import ToolServerStore
from scuti_tool_common.admin import Backends

LOUD = array.array("h", [10000] * 480).tobytes()
QUIET = bytes(960)
ADMIN = {"X-Admin-Password": "test-admin-pass"}


class Fake:
    """All three jobs in one object."""

    async def transcribe(self, wav):
        return "hello"

    async def stream(self, messages, tools, *, temperature, max_tokens):
        yield ChatDelta(text="Hi there.")

    async def speak(self, text, *, voice, speed):
        yield SpeechChunk(rate=16000, pcm=QUIET)

    async def ready(self):
        return True


class FakeModels:
    async def connectors(self):
        fake = Fake()
        return fake, fake, fake

    async def ready(self):
        return True

    async def download(self):
        pass

    async def describe(self):
        return []


@pytest.fixture
def client(tmp_path):
    auth = AdminAuth(tmp_path)
    assert auth.setup(auth.reset_password(), ADMIN["X-Admin-Password"])
    with TestClient(build_app(Settings(data_dir=tmp_path), models=FakeModels())) as test:
        yield test


def token(client):
    return client.post("/admin/tokens", headers=ADMIN, json={"name": "test"}).json()["token"]


def headers(client):
    return {"X-Internal-Token": token(client), "X-Requester-Username": "lex"}


def test_pages_health_and_ticket_rules(client):
    for path in ("/", "/tools", "/talk.js", "/talk.css", "/tools.js", "/admin/"):
        assert client.get(path).status_code == 200, path
    assert client.get("/health").json() == {"ok": True, "ready": True}
    assert client.post("/api/ticket", headers={"X-Requester-Username": "lex"}).status_code == 401
    assert client.post("/api/ticket", headers={"X-Internal-Token": token(client)}).status_code == 401


def test_a_spoken_turn_and_a_ticket_works_once(client):
    ticket = client.post("/api/ticket", headers=headers(client)).json()["ticket"]
    with client.websocket_connect(f"/ws?ticket={ticket}") as socket:
        assert socket.receive_json() == {"type": "ready"}
        for frame in [LOUD] * 10 + [QUIET] * 30:
            socket.send_bytes(frame)
        seen = []
        while not seen or seen[-1] != "turn_end":
            message = socket.receive()
            seen.append("bytes" if message.get("bytes") is not None else __import__("json").loads(message["text"])["type"])
        assert seen == ["speech_start", "transcript", "reply_text", "audio", "bytes", "turn_end"]
    with client.websocket_connect(f"/ws?ticket={ticket}") as socket, pytest.raises(WebSocketDisconnect) as closed:
        socket.receive_json()
    assert closed.value.code == 1008


def test_session_limit_and_frame_limit(client):
    client.put("/admin/settings", headers=ADMIN, json={"values": {"max_sessions": 1, "max_frame_bytes": 1024}})
    given = headers(client)
    with client.websocket_connect("/api/converse", headers=given) as first:
        assert first.receive_json() == {"type": "ready"}
        with client.websocket_connect("/api/converse", headers=given) as second, \
                pytest.raises(WebSocketDisconnect) as busy:
            second.receive_json()
        assert busy.value.code == 1013
        first.send_bytes(bytes(2048))
        with pytest.raises(WebSocketDisconnect) as large:
            first.receive_json()
        assert large.value.code == 1009


def test_the_program_socket_needs_a_token(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/converse", headers={"X-Requester-Username": "lex"}) as socket:
            socket.receive_json()


def test_tool_server_routes_hide_the_token(client):
    assert client.get("/admin/tool-servers").status_code == 401
    bad = client.put("/admin/tool-servers/a", headers=ADMIN, json={"url": "ftp://x", "token": None, "enabled": []})
    assert bad.status_code == 422
    saved = client.put("/admin/tool-servers/a", headers=ADMIN,
                       json={"url": "http://127.0.0.1:1/mcp", "token": "secret-token", "enabled": []})
    [server] = saved.json()["servers"]
    assert server["has_token"] and server["error"] and "secret-token" not in saved.text
    assert client.delete("/admin/tool-servers/a", headers=ADMIN).json() == {"servers": []}


def test_a_saved_token_is_not_carried_to_another_address(tmp_path):
    async def run():
        store = ToolServerStore(tmp_path / "tools.json")
        await store.save("a", "http://one/mcp", "secret", [])
        await store.save("a", "http://one/mcp", None, ["x"])
        kept = (await store.all())["a"]["token"]
        await store.save("a", "http://two/mcp", None, [])
        return kept, (await store.all())["a"]["token"]

    assert asyncio.run(run()) == ("secret", "")


def test_built_in_models_by_default_and_saved_servers_swap_in(tmp_path):
    backends = Backends(tmp_path / "backends.json")
    models = Models(Settings(data_dir=tmp_path), backends)

    async def types():
        return tuple(type(connector) for connector in await models.connectors())

    assert asyncio.run(types()) == (WhisperTranscriber, OllamaChat, PiperSpeaker)
    backends.set("stt", "https://api.openai.com", "k", api="openai", model="m")
    backends.set("chat", "https://api.anthropic.com", "k", api="anthropic", model="m")
    backends.set("speech", "http://127.0.0.1:1", "k")
    assert asyncio.run(types()) == (OpenAITranscriber, AnthropicChat, HttpSpeaker)


def test_tool_servers_stay_closed_before_setup_and_limit_guesses(tmp_path):
    with TestClient(build_app(Settings(host="0.0.0.0", data_dir=tmp_path), models=FakeModels())) as test:
        refused = test.get("/admin/tool-servers", headers=ADMIN)
        assert refused.status_code == 401 and "/admin/" in refused.json()["detail"]
        auth = AdminAuth(tmp_path)
        assert auth.setup(auth.reset_password(), ADMIN["X-Admin-Password"])
        assert test.get("/admin/tool-servers", headers=ADMIN).status_code == 200
        wrong = {"X-Admin-Password": "not-the-password"}
        codes = [test.get("/admin/tool-servers", headers=wrong).status_code for _ in range(6)]
        assert codes == [401] * 5 + [429]
