"""OpenAI and Anthropic connectors."""

import json

import httpx

from scuti_converse import AnthropicChat, OpenAIChat, OpenAISpeaker, ToolSpec

TOOL = ToolSpec("weather", "Weather", {"type": "object"})


def client(seen, **reply):
    def handler(request):
        seen.append(request)
        return httpx.Response(200, **(reply if request.method == "POST" else {"json": {}}))

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def sse(*events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()


async def test_anthropic_streams_text_and_whole_tool_calls():
    seen = []
    body = sse(
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "t1", "name": "weather"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"city":'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '"Cebu"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
        {"type": "message_stop"},
    )
    chat = AnthropicChat("m1", "k", client=client(seen, content=body))
    messages = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "weather?"}]
    deltas = [d async for d in chat.stream(messages, [TOOL], temperature=0.5, max_tokens=100)]
    assert deltas[0].text == "Hi"
    call = deltas[1].tool_calls[0]
    assert (call.id, call.name, call.arguments) == ("t1", "weather", {"city": "Cebu"})
    sent = json.loads(seen[-1].content)
    assert sent["system"] == "Be brief." and sent["tools"][0]["input_schema"] == {"type": "object"}
    assert "temperature" not in sent and seen[-1].headers["x-api-key"] == "k"


async def test_anthropic_gets_tool_results_as_one_user_message():
    calls = [type("Call", (), {"id": i, "name": "weather", "arguments": {}})() for i in ("a", "b")]
    _, out = AnthropicChat._convert_messages([
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "tool_calls": calls},
        {"role": "tool", "tool_call_id": "a", "content": "1"},
        {"role": "tool", "tool_call_id": "b", "content": "2"},
    ])
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert [b["tool_use_id"] for b in out[2]["content"]] == ["a", "b"]


async def test_openai_chat_and_speech_send_what_openai_takes():
    seen = []
    done = sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]})
    chat = OpenAIChat("m1", "k", client=client(seen, content=done))
    assert [d.text async for d in chat.stream([], [], temperature=1, max_tokens=5)] == ["ok"]
    sent = json.loads(seen[-1].content)
    assert sent["max_completion_tokens"] == 5 and "max_tokens" not in sent

    speaker = OpenAISpeaker("tts-1", "k", client=client(seen, content=b"\x00\x00" * 100))
    chunks = [c async for c in speaker.speak("hi", voice="default", speed=1.0)]
    assert chunks[0].rate == 24000
    sent = json.loads(seen[-1].content)
    assert (sent["voice"], sent["response_format"]) == ("alloy", "pcm")
