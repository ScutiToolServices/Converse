"""The package with fake models: the conversation loop, the HTTP and Ollama connectors, and MCP tools."""


import asyncio
import io
import json
import wave

import httpx
import pytest

from scuti_converse import (ChatDelta, EngineFailed, HttpChat, HttpSpeaker, InvalidInput, McpTools, OllamaChat,
                            PiperSpeaker, Session, SessionOptions, SpeechChunk, ToolCall, ToolSpec)

LOUD, QUIET = b"\x01" * 960, b"\x00" * 960
OPTIONS = SessionOptions(min_speech_ms=60, end_silence_ms=90, voice="default", tool_timeout_s=2, timeout_s=2)


class FirstByteVad:
    def is_speech(self, frame):
        return frame[0] != 0


class Stt:
    def __init__(self, *answers):
        self.answers = list(answers)

    async def transcribe(self, wav):
        assert wav[:4] == b"RIFF"
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Chat:
    """Each call takes the next round: a list of deltas."""

    def __init__(self, *rounds):
        self.rounds, self.calls = list(rounds), []

    async def stream(self, messages, tools, *, temperature, max_tokens):
        self.calls.append((list(messages), [tool.name for tool in tools]))
        for delta in self.rounds.pop(0):
            yield delta


class Speaker:
    def __init__(self, delay=0.0):
        self.delay = delay

    async def speak(self, text, *, voice, speed):
        yield SpeechChunk(16000, b"ab")
        await asyncio.sleep(self.delay)
        yield SpeechChunk(16000, b"cd")


class Tools:
    def __init__(self, delay=0.0):
        self.delay, self.done = delay, []

    async def tools(self, owner):
        return [ToolSpec("lookup", "Look up.", {"type": "object"})]

    async def call(self, name, arguments, owner):
        await asyncio.sleep(self.delay)
        self.done.append((name, arguments, owner))
        return "42"


class Client:
    def __init__(self):
        self.events, self.audio = [], bytearray()

    async def json(self, event):
        self.events.append(event)

    async def bytes(self, data):
        self.audio += data

    def types(self):
        return [event["type"] for event in self.events]

    async def until(self, kind, count=1):
        async with asyncio.timeout(5):
            while self.types().count(kind) < count:
                await asyncio.sleep(0.005)


def session(stt, chat, client, speaker=None, **kwargs):
    return Session(stt, chat, speaker or Speaker(), vad=FirstByteVad(), send_json=client.json,
                   send_bytes=client.bytes, options=OPTIONS, **kwargs)


async def say(live):
    await live.feed(LOUD * 4 + QUIET * 4)


def call(id="1", name="lookup"):
    return ChatDelta(tool_calls=(ToolCall(id, name, {"q": "x"}),))


async def test_a_turn_speaks_the_reply_and_remembers_it():
    client, chat = Client(), Chat([ChatDelta("Hello there, friend. "), ChatDelta("**Bye** now.")], [ChatDelta("Again.")])
    live = session(Stt("hi", "more"), chat, client)
    await say(live)
    await client.until("turn_end")
    assert client.types() == ["speech_start", "transcript", "reply_text", "audio", "reply_text", "turn_end"]
    assert bytes(client.audio) == b"abcd" * 2
    await say(live)
    await client.until("turn_end", 2)
    assert chat.calls[1][0][1:] == [{"role": "user", "content": "hi"},
                                    {"role": "assistant", "content": "Hello there, friend. Bye now."},
                                    {"role": "user", "content": "more"}]
    await live.close()


async def test_a_tool_round_feeds_the_result_back():
    client, tools = Client(), Tools()
    chat = Chat([call()], [ChatDelta("It is forty two.")], [ChatDelta("Sure thing.")])
    live = session(Stt("q", "again"), chat, client, tools=[tools], owner="ana")
    await say(live)
    await client.until("turn_end")
    assert tools.done == [("lookup", {"q": "x"}, "ana")]
    assert [e["status"] for e in client.events if e["type"] == "tool"] == ["running", "done"]
    assert chat.calls[1][0][-1] == {"role": "tool", "name": "lookup", "tool_call_id": "1", "content": "42"}
    await say(live)
    await client.until("turn_end", 2)
    assert chat.calls[2][0][2]["content"] == "It is forty two. [used: lookup]"
    await live.close()


async def test_tool_rounds_end_with_words_and_unknown_tools_fail_safely():
    client = Client()
    rounds = [[call(str(i), "nope")] for i in range(OPTIONS.tool_rounds)]
    chat = Chat(*rounds, [ChatDelta("I could not do that.")])
    live = session(Stt("q"), chat, client, tools=[Tools()])
    await say(live)
    await client.until("turn_end")
    assert chat.calls[-1][1] == [] and chat.calls[0][1] == ["lookup"]
    assert client.types().count("tool") == OPTIONS.tool_rounds
    await live.close()


async def test_speech_interrupts_the_reply():
    client, chat = Client(), Chat([ChatDelta("A very long answer here.")], [ChatDelta("Short.")])
    live = session(Stt("first", "second"), chat, client, Speaker(delay=10))
    await say(live)
    await client.until("audio")
    await asyncio.sleep(0.02)
    await live.feed(LOUD * 4)
    assert client.types()[-2:] == ["interrupted", "speech_start"]
    live._speaker = Speaker()
    await live.feed(QUIET * 4)
    await client.until("turn_end")
    assert chat.calls[1][0][2] == {"role": "assistant", "content": "A very long answer here."}
    await live.close()


async def test_an_interrupted_tool_still_finishes_and_is_remembered():
    client, tools = Client(), Tools(delay=0.2)
    chat = Chat([call()], [ChatDelta("Okay, done.")])
    live = session(Stt("do it", "and now"), chat, client, tools=[tools])
    await say(live)
    await client.until("tool")
    await asyncio.sleep(0.02)
    await say(live)
    await client.until("turn_end")  # the next turn does not wait for the tool
    assert chat.calls[1][0][2] == {"role": "assistant", "content": " [used: lookup]"}
    assert tools.done == []
    await live.close()
    assert len(tools.done) == 1


async def test_a_failed_turn_reports_once_and_the_session_stays_usable():
    client, chat = Client(), Chat([ChatDelta("Fine now.")])
    live = session(Stt(RuntimeError("secret http://x"), "", "ok"), chat, client)
    await say(live)
    await client.until("error")
    assert "secret" not in client.events[-1]["message"]
    await say(live)
    await client.until("turn_end")  # nothing heard
    await say(live)
    await client.until("turn_end", 2)
    assert client.types().count("error") == 1 and client.types().count("reply_text") == 1
    await live.close()


def http(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def models(request):
    return httpx.Response(200, json={"data": [{"id": "m", "slot": slot} for slot in ("chat", "speech")]})


def sse(*chunks):
    lines = [f"data: {json.dumps({'choices': [chunk]})}\n\n" for chunk in chunks]
    return httpx.Response(200, content="".join(lines) + "data: [DONE]\n\n")


async def test_http_chat_streams_text_and_joins_tool_calls():
    seen = {}

    def handler(request):
        if request.url.path == "/v1/models":
            return models(request)
        seen.update(json.loads(request.content))
        parts = [{"index": 0, "id": "c1", "function": {"name": "lookup", "arguments": '{"q":'}},
                 {"index": 0, "function": {"arguments": '"x"}'}}]
        return sse({"delta": {"reasoning_content": "hmm"}}, {"delta": {"content": "Hi"}},
                   *({"delta": {"tool_calls": [part]}} for part in parts), {"delta": {}, "finish_reason": "tool_calls"})

    async with http(handler) as client:
        chat = HttpChat("http://router", "t", client=client)
        messages = [{"role": "assistant", "content": "", "tool_calls": (ToolCall("a", "lookup", {"q": 1}),)}]
        got = [delta async for delta in chat.stream(messages, [ToolSpec("lookup", "d", {})], temperature=0, max_tokens=5)]
    assert got == [ChatDelta("Hi"), ChatDelta(tool_calls=(ToolCall("c1", "lookup", {"q": "x"}),))]
    assert seen["model"] == "m" and seen["messages"][0]["tool_calls"][0]["function"]["arguments"] == '{"q": 1}'


async def test_http_chat_refuses_a_cut_stream():
    handler = lambda request: models(request) if request.url.path == "/v1/models" else httpx.Response(200, content="")
    async with http(handler) as client:
        with pytest.raises(EngineFailed):
            [d async for d in HttpChat("http://router", client=client).stream([], [], temperature=0, max_tokens=5)]


def wav(seconds=1.2, rate=16000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        handle.writeframes(b"\0\0" * int(rate * seconds))
    return buffer.getvalue()


async def test_http_speaker_chunks_audio_and_reports_a_refused_voice():
    def handler(request):
        if request.url.path == "/v1/models":
            return models(request)
        if json.loads(request.content)["voice"] != "default":
            return httpx.Response(422)
        return httpx.Response(200, content=wav())

    async with http(handler) as client:
        speaker = HttpSpeaker("http://router", client=client)
        chunks = [c async for c in speaker.speak("hi", voice="default", speed=1)]
        assert [len(c.pcm) for c in chunks] == [16000, 16000, 6400] and chunks[0].rate == 16000
        with pytest.raises(InvalidInput):
            [c async for c in speaker.speak("hi", voice="en_US-danny-low", speed=1)]


async def test_piper_refuses_an_unknown_voice(tmp_path):
    with pytest.raises(InvalidInput):
        [c async for c in PiperSpeaker(tmp_path).speak("hi", voice="other", speed=1)]


async def test_ollama_chat_converts_messages_and_hides_reasoning():
    pytest.importorskip("scuti_ollama")
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        lines = [{"message": {"thinking": "hmm"}}, {"message": {"content": "Hi"}},
                 {"message": {"tool_calls": [{"function": {"name": "lookup", "arguments": {"q": 1}}}]}, "done": True}]
        return httpx.Response(200, content="".join(json.dumps(line) + "\n" for line in lines))

    async with http(handler) as client:
        messages = [{"role": "tool", "name": "lookup", "tool_call_id": "1", "content": "42"}]
        got = [d async for d in OllamaChat(client=client).stream(messages, [], temperature=0.2, max_tokens=9)]
    assert "".join(d.text for d in got) == "Hi"  # the library holds a short tail, so text may follow the call
    assert [c.arguments for d in got for c in d.tool_calls] == [{"q": 1}]
    assert seen["messages"] == [{"role": "tool", "tool_name": "lookup", "content": "42"}]
    assert seen["think"] is False and "tools" not in seen
    assert seen["options"]["num_predict"] == 9 and "</think>" in seen["options"]["stop"]


async def test_mcp_tools_against_a_real_server():
    pytest.importorskip("mcp")
    uvicorn = pytest.importorskip("uvicorn")
    from mcp.server.fastmcp import Context, FastMCP

    server = FastMCP("fake", stateless_http=True)

    @server.tool()
    def whoami(ctx: Context) -> str:
        """Who calls."""
        headers = ctx.request_context.request.headers
        return f"{headers.get('x-requester-username')} {headers.get('x-internal-token')}"

    @server.tool()
    def broken() -> str:
        """Fails."""
        raise ValueError("secret")

    web = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), port=29902, log_level="error"))
    task = asyncio.create_task(web.serve())
    try:
        async with asyncio.timeout(10):
            while not web.started:
                await asyncio.sleep(0.02)
        url = "http://127.0.0.1:29902/mcp"
        everything = McpTools(url, "tok", timeout_s=10)
        assert [spec.name for spec in await everything.tools("ana")] == ["whoami", "broken"]
        assert await everything.call("whoami", {}, "ana") == "ana tok"
        with pytest.raises(EngineFailed) as failed:
            await everything.call("broken", {}, "ana")
        assert "secret" not in str(failed.value)
        only = McpTools(url, allowed=["broken"], timeout_s=10)
        assert [spec.name for spec in await only.tools("")] == ["broken"]
        with pytest.raises(EngineFailed):
            await only.call("whoami", {}, "")
    finally:
        web.should_exit = True
        await task
    with pytest.raises(EngineFailed):
        await McpTools("http://127.0.0.1:29902/mcp", timeout_s=3).tools("")


async def test_a_reply_with_no_words_is_reported():
    client = Client()
    live = session(Stt("q"), Chat([]), client)
    await say(live)
    await client.until("turn_end")
    assert client.types() == ["speech_start", "transcript", "error", "turn_end"]
    await live.close()
