"""Anthropic Messages 的流式读取：折叠出来的与非流式同形；断在半路不算成功；只给登记过的端点用。"""

import io
import json

import pytest

from tavotto.engine import ai_catalog, ai_structured, fixsession
from tavotto.engine.agent_runner import messages_stream as ms
from tavotto.engine.agent_runner.wires import AnthropicWire, RunnerFailure

GO = "https://opencode.ai/inference/go/anthropic"
EVENTS = [
    {
        "type": "message_start",
        "message": {
            "role": "assistant",
            "content": [],
            "usage": {"input_tokens": 9, "output_tokens": 1},
        },
    },
    {
        "type": "content_block_start",
        "index": 0,
        "content_block": {"type": "thinking", "thinking": ""},
    },
    {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "thinking_delta", "thinking": "嗯"},
    },
    {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "signature_delta", "signature": "s"},
    },
    {"type": "ping"},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": '{"a":'}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": " 1}"}},
    {"type": "content_block_stop", "index": 1},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn"},
        "usage": {"output_tokens": 42},
    },
    {"type": "message_stop"},
]


class Slow(io.BytesIO):
    """每次只给几个字节：帧会被切在任意位置。"""

    def read1(self, _n=-1):
        return self.read(7)


def _sse(events):
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return Slow(text.encode())


def test_the_folded_answer_reads_like_an_ordinary_one():
    turn = AnthropicWire().parse(json.loads(ms.fold_messages(_sse(EVENTS))))
    assert (turn.text, turn.stop, turn.thinking_chars) == ('{"a": 1}', "end", 1)
    assert (turn.usage.input_tokens, turn.usage.output_tokens) == (9, 42)


def test_tool_arguments_are_put_back_together():
    events = [
        EVENTS[0],
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": "t", "name": "f", "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": '{"x"'},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": ": 2}"},
        },
        EVENTS[-1],
    ]
    turn = AnthropicWire().parse(json.loads(ms.fold_messages(_sse(events))))
    assert turn.tool_calls[0].args == {"x": 2}


def test_half_an_answer_is_not_an_answer():
    with pytest.raises(RunnerFailure) as exc:
        ms.fold_messages(_sse(EVENTS[:-1]))
    assert exc.value.detail == "stream_incomplete" and exc.value.retryable


def test_an_error_midway_is_a_failure():
    event = {"type": "error", "error": {"type": "overloaded_error", "message": "x"}}
    with pytest.raises(RunnerFailure) as exc:
        ms.fold_messages(_sse([*EVENTS[:3], event]))
    assert exc.value.detail == "stream_error"


def test_a_plain_answer_is_handed_back_untouched():
    plain = json.dumps({"content": [], "pad": "x" * 200}).encode()
    assert ms.fold_messages(Slow(plain)) == plain


def test_only_long_questions_to_known_endpoints_are_streamed():
    conn = {"base_url": GO, "wire": "anthropic", "long": True}
    wire = fixsession._wire_for("anthropic", conn)
    req = wire.build(
        base_url=GO, api_key="k", model="m", system="s", tools=[], history=[],
        effort=None, max_output_tokens=9,
    )  # fmt: skip
    assert req.body["stream"] is True and req.reader is ms.fold_messages
    for other in ({**conn, "long": False}, {**conn, "base_url": "https://gateway.example.com"}):
        assert not isinstance(fixsession._wire_for("anthropic", other), ms.AnthropicStreamWire)
    assert not ai_catalog.needs_stream(GO, "openai-chat")


def test_a_chunked_stream_cut_short_is_an_unfinished_answer():
    class Cut(Slow):
        def read1(self, _n=-1):
            return self.read(7) or int(b"", 16)

    with pytest.raises(RunnerFailure) as exc:
        ms.fold_messages(Cut(_sse(EVENTS[:-1]).getvalue()))
    assert exc.value.detail == "stream_incomplete"


def test_only_measured_models_think_lightly_and_only_on_long_answers():
    kimi = {"base_url": GO, "wire": "anthropic", "model": "kimi-k3.1-pro"}
    light = {"thinking": "adaptive", "effort": "low"}
    assert ai_structured._effort_kwargs({**kimi, "long": True}, None) == light
    assert ai_structured._effort_kwargs(kimi, None) == {}
    assert ai_structured._effort_kwargs({**kimi, "long": True, "think": False}, None) == {
        "thinking": "off"
    }
    for other in ({"model": "qwen4-max"}, {"base_url": "https://gateway.example.com"}):
        assert ai_structured._effort_kwargs({**kimi, **other, "long": True}, None) == {}
