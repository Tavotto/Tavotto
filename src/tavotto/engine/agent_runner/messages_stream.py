"""Anthropic Messages 协议的「边写边收」：给长回答用。

有的端点在回答写完之前一个字节也不发，中间的网关等上一两分钟就把连接断开（opencode go，2026-12-23 实测：
两轮试画断线 14 次，每次都在 90 秒以后）。流式请求一直有数据过来，不会被当成空闲连接。

**对上层没有区别**：`fold_messages` 是传输层的读取器（`wires.post_json(reader=…)`，只用于 2xx），把事件流折叠成与
非流式**同形**的 JSON 字节，`AnthropicWire.parse` 照旧解析。对端不理会 `stream`、直接回整份 JSON 的，原样交回。
事件形状按官方文档「Streaming messages」：message_start / content_block_start / content_block_delta /
content_block_stop / message_delta / message_stop / ping / error。
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from .siwc_wire import MAX_STREAM_BYTES, _Frames
from .wires import MAX_RESPONSE_BYTES, AnthropicWire, Request, RunnerFailure

#: 增量帧里的字段 → 内容块里接着往后写的字段
_GROWS = {
    "text_delta": ("text", "text"),
    "thinking_delta": ("thinking", "thinking"),
    "signature_delta": ("signature", "signature"),
}


class _Message:
    """一条正在写的回答。"""

    def __init__(self) -> None:
        self.head: dict | None = None
        self.blocks: dict[int, dict] = {}
        self.grown: dict[tuple[int, str], list[str]] = {}
        self.size = 0
        self.done = False

    def take(self, ev: dict) -> None:
        kind = ev.get("type")
        if kind == "error":
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            if err.get("type") == "rate_limit_error":
                raise RunnerFailure("quota", "rate_limited")
            raise RunnerFailure("network", "stream_error", retryable=True)
        if kind == "message_start" and isinstance(ev.get("message"), dict):
            self.head = dict(ev["message"])
        elif kind == "content_block_start" and isinstance(ev.get("content_block"), dict):
            self.blocks[self._index(ev)] = dict(ev["content_block"])
        elif kind == "content_block_delta" and isinstance(ev.get("delta"), dict):
            self._grow(self._index(ev), ev["delta"])
        elif kind == "message_delta" and self.head is not None:
            if isinstance(ev.get("delta"), dict):
                self.head.update(ev["delta"])
            if isinstance(ev.get("usage"), dict):  # 只带这一帧知道的几项：并进开头那份，不整份替换
                known = self.head.get("usage")
                fresh = {k: v for k, v in ev["usage"].items() if v is not None}
                self.head["usage"] = {**(known if isinstance(known, dict) else {}), **fresh}
        elif kind == "message_stop":
            self.done = True

    @staticmethod
    def _index(ev: dict) -> int:
        i = ev.get("index")
        if not isinstance(i, int) or isinstance(i, bool):
            raise RunnerFailure("network", "bad_response")
        return i

    def _grow(self, i: int, delta: dict) -> None:
        if delta.get("type") == "input_json_delta":
            into, piece = "_input", delta.get("partial_json")
        elif delta.get("type") in _GROWS:
            into, source = _GROWS[delta["type"]]
            piece = delta.get(source)
        else:
            return
        if i not in self.blocks or not isinstance(piece, str):
            raise RunnerFailure("network", "bad_response")
        self.size += len(piece)
        if self.size > MAX_RESPONSE_BYTES:
            raise RunnerFailure("network", "response_too_large")
        self.grown.setdefault((i, into), []).append(piece)

    def whole(self) -> bytes:
        if self.head is None or not self.done:
            # 流断在半路：不是成功。写了一半的回答不能当完整的用
            raise RunnerFailure("network", "stream_incomplete", retryable=True)
        for (i, into), pieces in self.grown.items():
            block, text = self.blocks[i], "".join(pieces)
            if into != "_input":
                block[into] = str(block.get(into) or "") + text
                continue
            try:
                block["input"] = json.loads(text)
            except ValueError:
                block["input"] = text  # 参数写坏了：原文交给 `parse`，与非流式同一条错误路径
        self.head["content"] = [self.blocks[i] for i in sorted(self.blocks)]
        return json.dumps(self.head, ensure_ascii=False).encode("utf-8")


def fold_messages(resp: Any) -> bytes:
    """事件流 → 与非流式同形的 JSON 字节；`message_stop` 之后不再读。"""
    frames, message = _Frames(), _Message()
    # `read1`：有多少给多少，不等凑满
    pull = getattr(resp, "read1", None) or resp.read

    def read(n: int) -> bytes:
        try:
            return pull(n)
        except ValueError:  # 分块传输断在半路：标准库把空的分块长度当数字解析，抛的是 ValueError
            raise RunnerFailure("network", "stream_incomplete", retryable=True) from None

    first = b""
    while len(first.lstrip()) < 1:
        chunk = read(64 * 1024)
        if not chunk:
            return first
        first += chunk
    if first.lstrip()[:1] in (b"{", b"<"):  # 没有按流式回：整份读完原样交回
        rest = resp.read(MAX_RESPONSE_BYTES + 1)
        return first + rest
    chunk, total = first, 0
    while chunk:
        total += len(chunk)
        if total > MAX_STREAM_BYTES:
            raise RunnerFailure("network", "response_too_large")
        for _event, raw in frames.feed(chunk):
            _take(message, raw)
            if message.done:
                return message.whole()
        chunk = read(64 * 1024)
    for _event, raw in frames.close():
        _take(message, raw)
    return message.whole()


def _take(message: _Message, raw: bytes) -> None:
    if raw.strip() == b"[DONE]":
        return
    try:
        ev = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise RunnerFailure("network", "bad_response") from None
    if not isinstance(ev, dict):
        raise RunnerFailure("network", "bad_response")
    message.take(ev)


class AnthropicStreamWire(AnthropicWire):
    """同一协议、同一解析，只是请求带 `stream: true`。不在 `WIRES` 里：只有目录 `long_stream` 登记过的端点、
    而且调用方说这一问会写很久时才用（`fixsession._wire_for`）。"""

    def build(self, **kw) -> Request:
        req = super().build(**kw)
        req.body["stream"] = True
        return replace(
            req, headers={**req.headers, "Accept": "text/event-stream"}, reader=fold_messages
        )
