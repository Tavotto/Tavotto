"""模型自带的服务端联网搜索（ADR 0221 §十-2，修订分期第 11 期）。

不联网、不调真实模型：wire 请求体 / 回复体用字面量，`HttpModel` 的 `post` 用假的，修复会话用假的卡片回答。
核心不变式：**没同意不附带；关着的时候请求体逐字节不变；查询原文不出内存。**
"""

from __future__ import annotations

# ruff: noqa: F811 — 夹具从兄弟文件导入复用
import json
import threading
import time
from pathlib import Path

import pytest

from tavotto.engine import ai_catalog, fixsession
from tavotto.engine.agent_runner import loop, wires
from tavotto.engine.agent_runner.redact import NO_REDACTION
from tavotto.engine.fixtools.audit import AuditLog
from tavotto.engine.fixtools.base import FixContext
from test_fixtools import box, put  # noqa: F401

OFFICIAL_ANTHROPIC = "https://api.anthropic.com"
OFFICIAL_OPENAI = "https://api.openai.com/v1"
RELAY = "https://relay.example.test/v1"
#: 模型自拟的查询原文：它出现在任何落盘 / 转录 / 事件 / 诊断里都是泄漏
QUERY = "SENTINEL-QUERY-4417 numpy ABI /Users/alice/secret-project"


REAL_CATALOG_TESTS = {
    "test_real_catalog_opens_only_the_verified_openai_row",
    "test_catalog_capability_names_match_the_wire_constant_and_every_row_has_a_source",
}


@pytest.fixture(autouse=True)
def _anthropic_verified(request, monkeypatch, tmp_path):
    """真实目录里 Anthropic 那行还没真服务冒烟（`verified: false`，不开放）。依赖它被开放的用例改用一份把它标成 verified 的目录副本；
    断言的含义不变。直接测真实目录的用例（`REAL_CATALOG_TESTS`）不替换。"""
    if request.node.name in REAL_CATALOG_TESTS:
        return
    raw = json.loads(ai_catalog.CATALOG_PATH.read_text(encoding="utf-8"))
    for row in raw["server_tools"]:
        row["verified"] = True
    copy = tmp_path / "catalog_verified.json"
    copy.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(ai_catalog, "CATALOG_PATH", copy)


# --------------------------------------------------------------------------- 请求体：关 / 开
HISTORY = [wires.Msg("user", text="hi")]
SPEC = wires.ToolSpec(
    "read_file", "Read", {"type": "object", "properties": {"path": {"type": "string"}}}
)


def _build(wire, base="https://x.test/v1", tools=(SPEC,), **kw):
    return wire.build(
        base_url=base,
        api_key="K",
        model="m",
        system="S",
        tools=list(tools),
        history=HISTORY,
        effort=None,
        max_output_tokens=100,
        **kw,
    )


#: 关着时的金样（字面量，不是「关对关」）：这几个字节就是第 11 期之前这两个 wire 发出去的东西
ANTHROPIC_OFF = {
    "model": "m",
    "max_tokens": 100,
    "system": [{"type": "text", "text": "S", "cache_control": {"type": "ephemeral"}}],
    "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}],
    "tools": [
        {
            "name": "read_file",
            "description": "Read",
            "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
            "cache_control": {"type": "ephemeral"},
        }
    ],
}
RESPONSES_OFF = {
    "model": "m",
    "instructions": "S",
    "input": [{"role": "user", "content": "hi"}],
    "max_output_tokens": 100,
    "store": False,
    "tools": [
        {
            "type": "function",
            "name": "read_file",
            "description": "Read",
            "parameters": {"type": "object", "properties": {"path": {"type": "string"}}},
        }
    ],
}


def test_off_request_bodies_are_golden_bytes():
    a = _build(wires.AnthropicWire())
    assert json.dumps(a.body, sort_keys=True) == json.dumps(ANTHROPIC_OFF, sort_keys=True)
    assert a.headers == {
        "x-api-key": "K",
        "Authorization": "Bearer K",
        "anthropic-version": "2023-06-01",
    }
    r = _build(wires.OpenAIResponsesWire())
    assert json.dumps(r.body, sort_keys=True) == json.dumps(RESPONSES_OFF, sort_keys=True)
    # 空的 server_tools 与没传一样
    assert _build(wires.AnthropicWire(), server_tools=()).body == a.body
    assert _build(wires.OpenAIResponsesWire(), server_tools=()).body == r.body


def test_anthropic_on_appends_the_server_tool_after_the_local_ones():
    on = _build(wires.AnthropicWire(), server_tools=(wires.SERVER_TOOL_WEB_SEARCH,)).body
    assert on["tools"][:-1] == ANTHROPIC_OFF["tools"]  # 本地工具（含缓存断点）原样在前
    assert on["tools"][-1] == {
        "type": wires.ANTHROPIC_WEB_SEARCH_TYPE,
        "name": "web_search",
        "max_uses": wires.ANTHROPIC_WEB_SEARCH_MAX_USES,
    }
    assert {k: v for k, v in on.items() if k != "tools"} == {
        k: v for k, v in ANTHROPIC_OFF.items() if k != "tools"
    }
    # 没有本地工具时也只多这一项
    only = _build(wires.AnthropicWire(), tools=(), server_tools=("web_search",)).body
    assert [t["name"] for t in only["tools"]] == ["web_search"]


def test_responses_on_appends_web_search():
    on = _build(wires.OpenAIResponsesWire(), server_tools=("web_search",)).body
    assert on["tools"][:-1] == RESPONSES_OFF["tools"]
    assert on["tools"][-1] == {"type": "web_search"}
    assert "include" not in on  # 不请求 web_search_call.action.sources


def test_unknown_capability_name_is_rejected_by_the_wire():
    with pytest.raises(ValueError):
        _build(wires.AnthropicWire(), server_tools=("code_execution",))


def test_unsupported_wires_do_not_take_the_argument():
    with pytest.raises(TypeError):
        _build(wires.OpenAIChatWire(), server_tools=("web_search",))


# --------------------------------------------------------------------------- 回复体
SERVER_USE = {
    "type": "server_tool_use",
    "id": "srvtoolu_01",
    "name": "web_search",
    "input": {"query": QUERY},
}
SERVER_RESULT = {
    "type": "web_search_tool_result",
    "tool_use_id": "srvtoolu_01",
    "content": [
        {
            "type": "web_search_result",
            "url": "https://example.test/a",
            "title": "A",
            "encrypted_content": "ENC",
            "page_age": "x",
        }
    ],
}
CITED = {
    "type": "text",
    "text": "answer",
    "citations": [
        {
            "type": "web_search_result_location",
            "url": "https://example.test/a",
            "title": "A",
            "encrypted_index": "IDX",
            "cited_text": "t",
        }
    ],
}


def _anthropic_body(content, stop="end_turn", searches=1):
    return {
        "content": content,
        "stop_reason": stop,
        "usage": {
            "input_tokens": 10,
            "output_tokens": 5,
            "server_tool_use": {"web_search_requests": searches},
        },
    }


def test_anthropic_server_blocks_are_not_local_calls_but_are_kept_and_counted():
    content = [{"type": "text", "text": "searching"}, SERVER_USE, SERVER_RESULT, CITED]
    turn = wires.AnthropicWire().parse(_anthropic_body(content))
    assert turn.tool_calls == []
    assert turn.stop == "end" and turn.text == "searchinganswer"
    assert turn.usage.server_searches == 1
    assert turn.native == content  # 原样保留（含 encrypted_content / encrypted_index）
    # 下一轮把它原样放回 assistant 消息
    nxt = (
        wires.AnthropicWire()
        .build(
            base_url="https://x.test",
            api_key="K",
            model="m",
            system="S",
            tools=[SPEC],
            history=[*HISTORY, wires.Msg("assistant", turn=turn), wires.Msg("user", text="more")],
            effort=None,
            max_output_tokens=10,
            server_tools=("web_search",),
        )
        .body
    )
    assert nxt["messages"][1] == {"role": "assistant", "content": content}


def test_anthropic_counts_blocks_when_the_gateway_drops_usage_detail():
    body = _anthropic_body([SERVER_USE, SERVER_RESULT, CITED])
    del body["usage"]["server_tool_use"]
    assert wires.AnthropicWire().parse(body).usage.server_searches == 1


def test_anthropic_mixed_turn_runs_only_the_client_call():
    content = [
        SERVER_USE,  # 没有结果块：API 在下一个请求里才跑它
        {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a"}},
    ]
    turn = wires.AnthropicWire().parse(_anthropic_body(content, stop="tool_use", searches=0))
    assert [c.name for c in turn.tool_calls] == ["read_file"]
    assert turn.stop == "tool_use"


def test_pause_turn_is_its_own_stop():
    turn = wires.AnthropicWire().parse(
        _anthropic_body([SERVER_USE, SERVER_RESULT], stop="pause_turn")
    )
    assert turn.stop == "pause" and turn.tool_calls == []
    assert turn.stop_value == "pause_turn"


WS_CALL = {
    "type": "web_search_call",
    "id": "ws_1",
    "status": "completed",
    "action": {"type": "search", "query": QUERY},
}


def _responses_body(output):
    return {
        "status": "completed",
        "output": output,
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def test_responses_web_search_call_is_counted_kept_and_replayed():
    msg = {
        "type": "message",
        "content": [
            {
                "type": "output_text",
                "text": "ok",
                "annotations": [{"type": "url_citation", "url": "https://e.test"}],
            }
        ],
    }
    turn = wires.OpenAIResponsesWire().parse(_responses_body([WS_CALL, msg]))
    assert turn.tool_calls == [] and turn.stop == "end" and turn.text == "ok"
    assert turn.usage.server_searches == 1
    body = (
        wires.OpenAIResponsesWire()
        .build(
            base_url="https://x.test",
            api_key="K",
            model="m",
            system="S",
            tools=[SPEC],
            history=[*HISTORY, wires.Msg("assistant", turn=turn)],
            effort=None,
            max_output_tokens=10,
            server_tools=("web_search",),
        )
        .body
    )
    assert body["input"][1:] == [WS_CALL, msg]


def test_responses_truncated_turn_with_search_keeps_no_reasoning_alone():
    reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "E"}
    turn = wires.Turn(native=[reasoning, WS_CALL])
    assert wires.truncated_continuation("openai-responses", turn) is None
    plain = wires.Turn(native=[reasoning])
    assert wires.truncated_continuation("openai-responses", plain) is not None


def test_zero_searches_and_ordinary_replies_report_zero():
    t = wires.AnthropicWire().parse(
        {"content": [{"type": "text", "text": "x"}], "stop_reason": "end_turn", "usage": {}}
    )
    assert t.usage.server_searches == 0


# --------------------------------------------------------------------------- 目录里的能力登记
def test_catalog_registers_only_official_endpoints_per_protocol():
    assert ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "anthropic") == ("web_search",)
    assert ai_catalog.server_tools("https://api.anthropic.com/v1", "anthropic") == ("web_search",)
    assert ai_catalog.server_tools(OFFICIAL_OPENAI, "openai-responses") == ("web_search",)
    # 协议不对 / 中转站 / 自填 / 别家的 Anthropic 兼容地址 / chat / siwc：一律没有
    assert ai_catalog.server_tools(OFFICIAL_OPENAI, "openai-chat") == ()
    assert ai_catalog.server_tools(OFFICIAL_OPENAI, "siwc-responses") == ()
    assert ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "openai-responses") == ()
    assert ai_catalog.server_tools(RELAY, "anthropic") == ()
    assert ai_catalog.server_tools(RELAY, "openai-responses") == ()
    assert ai_catalog.server_tools("https://api.deepseek.com/anthropic", "anthropic") == ()
    assert ai_catalog.server_tools("", "anthropic") == ()
    assert ai_catalog.server_tools("http://api.anthropic.com", "anthropic") == ()


def test_real_catalog_opens_only_the_verified_openai_row():
    assert ai_catalog.server_tools(OFFICIAL_OPENAI, "openai-responses") == ("web_search",)
    assert ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "anthropic") == ()
    raw = json.loads(ai_catalog.CATALOG_PATH.read_text(encoding="utf-8"))
    by_wire = {r["wire"]: r for r in raw["server_tools"]}
    assert by_wire["openai-responses"]["verified"] is True
    assert by_wire["anthropic"]["verified"] is False
    assert all(r["verified_note"].strip() for r in raw["server_tools"])


def test_unverified_row_is_not_returned_and_missing_verified_is_a_broken_catalog(
    tmp_path, monkeypatch
):
    def row(**kw):
        return {
            "origin": "https://api.anthropic.com",
            "wire": "anthropic",
            "tools": ["web_search"],
            "source": "s",
            **kw,
        }

    cat = tmp_path / "c.json"
    monkeypatch.setattr(ai_catalog, "CATALOG_PATH", cat)
    cat.write_text(
        json.dumps({"server_tools": [row(verified=False, verified_note="n")]}), encoding="utf-8"
    )
    assert ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "anthropic") == ()
    cat.write_text(
        json.dumps({"server_tools": [row(verified=True, verified_note="n")]}), encoding="utf-8"
    )
    assert ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "anthropic") == ("web_search",)
    for bad in (row(verified_note="n"), row(verified="yes", verified_note="n"), row(verified=True)):
        cat.write_text(json.dumps({"server_tools": [bad]}), encoding="utf-8")
        with pytest.raises(ai_catalog.CatalogError):
            ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "anthropic")


def test_catalog_capability_names_match_the_wire_constant_and_every_row_has_a_source():
    assert ai_catalog.SERVER_TOOL_NAMES == (wires.SERVER_TOOL_WEB_SEARCH,)
    raw = json.loads(ai_catalog.CATALOG_PATH.read_text(encoding="utf-8"))
    assert raw["server_tools"]
    for row in raw["server_tools"]:
        assert row["source"].strip() and row["tools"] == ["web_search"]
        assert isinstance(row["verified"], bool) and row["verified_note"].strip()
        assert row["wire"] in ("anthropic", "openai-responses")


def test_a_broken_catalog_row_fails_loudly(tmp_path, monkeypatch):
    bad = tmp_path / "c.json"
    bad.write_text(
        json.dumps(
            {
                "server_tools": [
                    {
                        "origin": "https://api.anthropic.com",
                        "wire": "anthropic",
                        "tools": ["code_execution"],
                        "source": "s",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(ai_catalog, "CATALOG_PATH", bad)
    with pytest.raises(ai_catalog.CatalogError):
        ai_catalog.server_tools(OFFICIAL_ANTHROPIC, "anthropic")


# --------------------------------------------------------------------------- HttpModel
def _ok_anthropic(text="done"):
    return (
        200,
        {},
        json.dumps(
            {
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        ).encode(),
    )


class _Post:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.bodies: list[dict] = []
        self.urls: list[str] = []

    def __call__(self, url, headers, body, *, timeout, **_):
        self.urls.append(url)
        self.bodies.append(json.loads(json.dumps(body)))
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def _model(post, base=OFFICIAL_ANTHROPIC, wire="anthropic", fallbacks=()):
    return loop.HttpModel(
        wires.WIRES[wire],
        base_url=base,
        api_key="K",
        model="m",
        retry_base=0.0,
        request_timeout=5,
        post=post,
        fallbacks=fallbacks,
    )


def _complete(model):
    return model.complete(
        system="S",
        tools=[SPEC],
        history=[wires.Msg("user", text="hi")],
        max_output_tokens=100,
        cancel=threading.Event(),
        deadline=time.monotonic() + 30,
    )


def test_default_model_never_attaches_even_on_the_official_endpoint():
    post = _Post(_ok_anthropic())
    _complete(_model(post))
    assert post.bodies[0] == ANTHROPIC_OFF | {"tools": post.bodies[0]["tools"]}
    assert [t["name"] for t in post.bodies[0]["tools"]] == ["read_file"]


def test_resolver_attaches_on_official_and_not_after_switching_to_a_relay():
    post = _Post(_ok_anthropic())
    m = _model(post)
    m.server_tools_resolver = ai_catalog.server_tools
    _complete(m)
    assert post.bodies[0]["tools"][-1]["name"] == "web_search"
    # 自填地址（中转站）：同一个解析器也不附带
    post2 = _Post(_ok_anthropic())
    m2 = _model(post2, base=RELAY)
    m2.server_tools_resolver = ai_catalog.server_tools
    _complete(m2)
    assert [t["name"] for t in post2.bodies[0]["tools"]] == ["read_file"]


def test_wire_switch_to_chat_drops_the_server_tools():
    post = _Post((404, {}, b"{}"), _ok_chat())
    m = _model(
        post,
        base=OFFICIAL_OPENAI,
        wire="openai-responses",
        fallbacks=[(wires.WIRES["openai-chat"], OFFICIAL_OPENAI)],
    )
    m.server_tools_resolver = ai_catalog.server_tools
    _complete(m)
    assert post.urls[0].endswith("/responses") and post.bodies[0]["tools"][-1] == {
        "type": "web_search"
    }
    assert post.urls[1].endswith("/chat/completions")
    assert all(t.get("type") == "function" for t in post.bodies[1]["tools"])


def _ok_chat():
    return (
        200,
        {},
        json.dumps(
            {
                "choices": [{"finish_reason": "stop", "message": {"content": "x"}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        ).encode(),
    )


def test_provider_rejecting_the_tool_degrades_once_for_the_session_without_a_record():
    post = _Post((400, {}, b'{"error":"anything"}'), _ok_anthropic())
    m = _model(post)
    m.server_tools_resolver = ai_catalog.server_tools
    _complete(m)
    assert len(post.bodies) == 2
    assert post.bodies[0]["tools"][-1]["name"] == "web_search"
    assert [t["name"] for t in post.bodies[1]["tools"]] == ["read_file"]
    _complete(m)  # 之后每轮都不再带
    assert [t["name"] for t in post.bodies[2]["tools"]] == ["read_file"]
    assert m.report()["dropped_fields"] == []  # 不写进连接记录的字段降级


def test_rejection_after_a_success_with_the_tool_is_not_blamed_on_it():
    post = _Post(_ok_anthropic(), (400, {}, b"{}"))
    m = _model(post)
    m.server_tools_resolver = ai_catalog.server_tools
    _complete(m)
    with pytest.raises(wires.RunnerFailure):
        _complete(m)
    assert len(post.bodies) == 2 and post.bodies[1]["tools"][-1]["name"] == "web_search"


# --------------------------------------------------------------------------- loop：pause_turn 续接
class _Scripted:
    def __init__(self, turns):
        self.turns = list(turns)
        self.histories: list[int] = []

    def complete(self, *, history, **_):
        self.histories.append(len(history))
        return self.turns.pop(0)


def _run(model, tmp_path):
    from tavotto.engine.agent_runner.tools import Limits, RunEnvelope

    class TS:
        task_type = "t"
        default_limits = Limits(
            max_turns=20, max_total_tokens=100000, max_seconds=60.0, max_output_tokens=100
        )

        def tools(self, env):
            return []

        def first_message(self, env):
            return "go"

        def system_prompt(self, env):
            return "sys"

        def budget(self, env):
            return self.default_limits

    env = RunEnvelope(
        task_type="t",
        cwd=tmp_path,
        target="x",
        instruction="",
        limits=TS.default_limits,
        redactor=NO_REDACTION,
    )
    events: list[dict] = []
    loop.run(model, TS(), env, events.append, threading.Event())
    return events


def test_loop_continues_a_paused_turn_without_a_new_user_message(tmp_path):
    pause = lambda: wires.Turn(  # noqa: E731
        text="",
        stop="pause",
        native=[SERVER_USE],
        usage=wires.Usage(input_tokens=3, output_tokens=2, server_searches=1),
    )
    end = wires.Turn(text="fin", stop="end", usage=wires.Usage(input_tokens=1, output_tokens=1))
    model = _Scripted([pause(), end])
    events = _run(model, tmp_path)
    assert events[-1]["type"] == "done" and events[-1]["ok"] is True
    # 第二次请求比第一次只多一条（暂停的 assistant 轮），没有多出 user 消息
    assert model.histories == [1, 2]
    usage_events = [e for e in events if e["type"] == "usage"]
    assert usage_events[0]["server_searches"] == 1
    assert "server_searches" not in usage_events[1]  # 没用就不带这个键：事件形状不变


def test_loop_caps_consecutive_pauses(tmp_path):
    pauses = [
        wires.Turn(stop="pause", usage=wires.Usage(input_tokens=1, output_tokens=1))
        for _ in range(loop.MAX_PAUSE_CONTINUATIONS + 2)
    ]
    events = _run(_Scripted(pauses), tmp_path)
    done = events[-1]
    assert done["ok"] is False and done["detail"] == "pause_turn_limit"


# --------------------------------------------------------------------------- 修复会话
def _start(box, model, *, answers, tmp_path, monkeypatch):
    """起一个修复会话；`answers` = 卡片弹出时的回答（按 tool 名查，缺 = 不应弹）。→ (sessions, session, audit_path, cards)"""
    put(box.proj / "fig.py", "print(1)\n")
    audit_path = tmp_path / "audit.jsonl"
    sessions = fixsession.FixSessions()
    cards: list[dict] = []
    real_ask = fixsession.FixSessions._ask

    def ask(self, s, card, redactor):
        if card.get("kind") == "done":
            return real_ask(self, s, card, redactor)
        cards.append(card)
        return {"answer": answers.get(card.get("tool"), "no")}

    monkeypatch.setattr(fixsession.FixSessions, "_ask", ask)
    s = sessions.start(
        scope="proj",
        prep_session_id="prep",
        script="fig.py",
        project_root=box.proj,
        model=model,
        audit=AuditLog(audit_path),
        ctx_kwargs={"home": box.home, "case_insensitive": False},
        background=False,
    )
    return sessions, s, audit_path, cards


def _finish_reply():
    return (
        200,
        {},
        json.dumps(
            {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_9",
                        "name": "finish",
                        "input": {"outcome": "not_fixed", "summary": "nothing"},
                    }
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 2, "output_tokens": 2},
            }
        ).encode(),
    )


def _search_reply():
    return (
        200,
        {},
        json.dumps(
            _anthropic_body([SERVER_USE, SERVER_RESULT], stop="pause_turn", searches=2)
        ).encode(),
    )


def _session_model(post, base=OFFICIAL_ANTHROPIC):
    return _model(post, base=base)


def _audit_lines(path: Path) -> list[dict]:
    return (
        [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        if path.exists()
        else []
    )


def test_approved_session_attaches_prompts_replays_audits_counts_and_never_leaks_the_query(
    box, tmp_path, monkeypatch
):
    post = _Post(_search_reply(), _finish_reply())
    sessions, s, audit_path, cards = _start(
        box,
        _session_model(post),
        answers={"server_web_search": "yes"},
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    assert [c["tool"] for c in cards] == ["server_web_search"]
    assert cards[0]["kind"] == "approve"
    assert len(post.bodies) == 2
    for body in post.bodies:
        assert body["tools"][-1]["name"] == "web_search"
        assert "Never put file paths, user names" in body["system"][0]["text"]
    # 第二次请求把暂停的那轮原样带回（含查询块——这是协议要求，只在内存）
    assert post.bodies[1]["messages"][-1] == {
        "role": "assistant",
        "content": [SERVER_USE, SERVER_RESULT],
    }
    lines = [x for x in _audit_lines(audit_path) if x["tool"] == "server_web_search"]
    assert len(lines) == 1
    assert lines[0]["approved_by"] == "user" and lines[0]["tier"] == "outward"
    assert lines[0]["args"] == {"uses": 2}
    assert lines[0]["result"]["summary"] == "server search used 2 times"
    # 查询原文：审计文件、转录、诊断包、会话公开状态里都没有
    leaked = [
        audit_path.read_text(encoding="utf-8"),
        json.dumps(s.ctx.transcript),
        json.dumps(sessions.diagnostics_for("proj")),
        json.dumps(sessions.public(s)),
    ]
    assert not [t for t in leaked if "SENTINEL-QUERY-4417" in t or "alice" in t]


def test_declined_session_attaches_nothing_and_says_nothing_extra(box, tmp_path, monkeypatch):
    post = _Post(_finish_reply())
    _, s, audit_path, cards = _start(
        box,
        _session_model(post),
        answers={"server_web_search": "no"},
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    assert [c["tool"] for c in cards] == ["server_web_search"]
    body = post.bodies[0]
    assert [t["name"] for t in body["tools"]] == [
        t["name"] for t in body["tools"] if t["name"] != "web_search"
    ]
    assert "web_search" not in json.dumps(body)
    assert "Never put file paths" not in body["system"][0]["text"]
    lines = [x for x in _audit_lines(audit_path) if x["tool"] == "server_web_search"]
    assert (
        len(lines) == 1 and lines[0]["approved_by"] == "blocked" and lines[0]["args"] == {"uses": 0}
    )


def test_unsupported_provider_asks_nothing_and_attaches_nothing(box, tmp_path, monkeypatch):
    post = _Post(_finish_reply())
    _, _, audit_path, cards = _start(
        box,
        _session_model(post, base=RELAY),
        answers={},
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
    )
    assert cards == []
    assert "web_search" not in json.dumps(post.bodies[0])
    assert not [x for x in _audit_lines(audit_path) if x["tool"] == "server_web_search"]


def test_account_login_bearer_connection_is_not_offered(box, tmp_path, monkeypatch):
    post = _Post(_finish_reply())
    model = loop.HttpModel(
        wires.AnthropicWire(bearer_only=True),
        base_url=OFFICIAL_ANTHROPIC,
        api_key="K",
        model="m",
        retry_base=0.0,
        post=post,
    )
    _, _, _, cards = _start(box, model, answers={}, tmp_path=tmp_path, monkeypatch=monkeypatch)
    assert cards == [] and "web_search" not in json.dumps(post.bodies[0])


def test_system_prompt_is_byte_identical_when_the_rule_is_not_set():
    ctx = FixContext.for_fix_session("s", Path("."), case_insensitive=False)
    ts = fixsession.FixToolset(ctx, "fig.py", None, language="")
    assert ts.system_prompt(None) == fixsession.SYSTEM_PROMPT


def test_official_openai_responses_session_is_offered_too(box, tmp_path, monkeypatch):
    reply = (
        200,
        {},
        json.dumps(
            _responses_body(
                [
                    WS_CALL,
                    {
                        "type": "function_call",
                        "call_id": "c1",
                        "name": "finish",
                        "arguments": json.dumps({"outcome": "not_fixed", "summary": "n"}),
                    },
                ]
            )
        ).encode(),
    )
    post = _Post(reply)
    model = _model(post, base=OFFICIAL_OPENAI, wire="openai-responses")
    _, s, audit_path, cards = _start(
        box, model, answers={"server_web_search": "yes"}, tmp_path=tmp_path, monkeypatch=monkeypatch
    )
    assert [c["tool"] for c in cards] == ["server_web_search"]
    assert post.bodies[0]["tools"][-1] == {"type": "web_search"}
    line = [x for x in _audit_lines(audit_path) if x["tool"] == "server_web_search"][0]
    assert line["args"] == {"uses": 1}
    assert QUERY not in audit_path.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- 混合回合与降级重发
MIXED_NATIVE = [
    SERVER_USE,  # 没有结果块：API 等本地 tool_result 到了才跑它
    {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a"}},
]


def test_mixed_turn_gets_no_extra_user_text_after_tool_results(tmp_path):
    """预算提醒（本来在工具结果后追加一条 user 文本）在混合回合里推迟到下一轮。"""
    from tavotto.engine.agent_runner.tools import Limits, RunEnvelope, Tool

    limits = Limits(max_turns=2, max_total_tokens=100000, max_seconds=60.0, max_output_tokens=100)
    seen: list[list[wires.Msg]] = []

    class Model:
        def __init__(self):
            self.n = 0

        def complete(self, *, history, **_):
            seen.append(
                [wires.Msg(m.role, text=m.text, turn=m.turn, results=m.results) for m in history]
            )
            self.n += 1
            if self.n == 1:
                return wires.Turn(
                    stop="tool_use",
                    native=MIXED_NATIVE,
                    tool_calls=[wires.ToolCall("toolu_1", "read_file", {"path": "a"})],
                    usage=wires.Usage(input_tokens=1, output_tokens=1),
                )
            return wires.Turn(stop="end", usage=wires.Usage(input_tokens=1, output_tokens=1))

    class TS:
        task_type = "t"
        default_limits = limits
        budget_hint = "HINT"

        def tools(self, env):
            return [
                Tool(
                    "read_file",
                    "d",
                    {"type": "object"},
                    lambda a: wires.ToolResult("", "read_file", "ok"),
                )
            ]

        def first_message(self, env):
            return "go"

        def system_prompt(self, env):
            return "s"

        def budget(self, env):
            return limits

    env = RunEnvelope(
        task_type="t",
        cwd=tmp_path,
        target="x",
        instruction="",
        limits=limits,
        redactor=NO_REDACTION,
    )
    model = Model()
    # 第二次请求前已用 1/2 轮 = 过半，必然触发提醒
    events: list[dict] = []
    loop.run(model, TS(), env, events.append, threading.Event())
    second = seen[1]
    assert [m.role for m in second] == ["user", "assistant", "tool"]  # 没有夹带 user 提醒
    assert _server_pending(second)
    # 对照：同样的预算、没有悬空的服务端调用时，提醒照常追加（证明上面的「没有」不是因为提醒根本没触发）
    assert loop._server_call_pending(second) and not loop._server_call_pending(second[:1])


def _server_pending(history):
    return loop._server_call_pending(history)


def test_pending_detection_only_for_unanswered_server_calls():
    answered = wires.Turn(native=[SERVER_USE, SERVER_RESULT])
    assert not loop._server_call_pending([wires.Msg("assistant", turn=answered)])
    pending = wires.Turn(native=MIXED_NATIVE)
    assert loop._server_call_pending([wires.Msg("assistant", turn=pending)])
    assert not loop._server_call_pending([wires.Msg("user", text="x")])


def test_degraded_resend_strips_leftover_server_blocks_from_the_request():
    paused = wires.Turn(native=[SERVER_USE, SERVER_RESULT, CITED], stop="pause")
    only_server = wires.Turn(native=[SERVER_USE, SERVER_RESULT], stop="pause")
    history = [
        wires.Msg("user", text="hi"),
        wires.Msg("assistant", turn=paused),
        wires.Msg("assistant", turn=only_server),
    ]
    post = _Post((400, {}, b"{}"), _ok_anthropic())
    m = _model(post)
    m.server_tools_resolver = ai_catalog.server_tools
    m.complete(
        system="S",
        tools=[SPEC],
        history=history,
        max_output_tokens=100,
        cancel=threading.Event(),
        deadline=time.monotonic() + 30,
    )
    first, second = post.bodies
    assert "server_tool_use" in json.dumps(first)
    text = json.dumps(second)
    for needle in (
        "server_tool_use",
        "web_search_tool_result",
        "citations",
        "encrypted",
        "web_search",
    ):
        assert needle not in text, needle
    assert second["messages"][-1]["content"] == [{"type": "text", "text": "answer"}]
    assert len(second["messages"]) == 2  # 变空的那一轮整条删掉
