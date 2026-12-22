"""`tavotto_feedback`（ADR 0248 第 11 期）：确认只认服务端弹的框，拿不到就一次也不发。

整条链路走 stdio server（`_PromptHost`）；两个真正联网的入口换成记账的假函数，全程零请求。
"""

from __future__ import annotations

import queue

import pytest

from tavotto.engine import agentsend, contactsend, diagsend
from test_mcp_server import _body, _clean_sessions, server  # noqa: F401

NAME = "tavotto_feedback"
BODY = "导出的图例位置和画布上不一致。"


@pytest.fixture
def sent(monkeypatch):
    """发送记录。conftest 默认关掉联系作者；这里打开判定，发送本身换成假的。"""
    monkeypatch.delenv("TAVOTTO_NO_CONTACT", raising=False)
    monkeypatch.setattr(agentsend, "_sleep", lambda s: None)
    calls: list = []

    def fake_start(meta, files):
        calls.append(("contact", dict(meta), list(files)))
        return {"state": "done", "message_id": "TVM-TEST", "gen": 1}

    def forbidden(*a, **kw):
        raise AssertionError("测试里不许联网")

    monkeypatch.setattr(contactsend, "start", fake_start)
    monkeypatch.setattr(diagsend, "start", lambda *a, **kw: calls.append(("diag", a, kw)))
    monkeypatch.setattr(diagsend, "_send", forbidden)
    return calls


@pytest.fixture
def person(monkeypatch):
    """模拟真人的作答耗时。"""
    import tavotto_mcp.server as server

    ticks = iter(range(0, 100000, 10))
    monkeypatch.setattr(server, "_confirmation_clock", lambda: float(next(ticks)))


class _Host:
    """宿主：收到 `elicitation/create` 就按 `answer(params)` 回；回 None = 一直不回。"""

    def __init__(self, answer, *, elicitation: bool = True):
        self.answer, self.replies, self.ids = answer, {}, 0
        self.server = server.Server(self)
        self.server._inbox = queue.Queue()  # noqa: SLF001
        self.server.dispatch(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {"elicitation": {}} if elicitation else {},
            },
        )

    def request(self, request_id, method, params):
        assert method == "elicitation/create"
        reply = self.answer(params)
        if reply is not None:
            self.server._inbox.put({"jsonrpc": "2.0", "id": request_id, "result": reply})  # noqa: SLF001

    def result(self, rid, result):
        self.replies[rid] = result

    def error(self, rid, exc):
        raise AssertionError(f"{rid}: {exc}")


def _host(answer, *, elicitation: bool = True):
    return _Host(answer, elicitation=elicitation)


def _call(host: _Host, name: str, args: dict) -> dict:
    host.ids += 1
    params = {"name": name, "arguments": args}
    host.server.handle({"jsonrpc": "2.0", "id": host.ids, "method": "tools/call", "params": params})
    return host.replies[host.ids]


def _accept(params):
    return {"action": "accept", "content": {"send": True}}


def test_confirmed_message_is_sent_exactly_as_shown(sent, person):
    shown: list[str] = []

    def answer(params):
        shown.append(params["message"])
        return _accept(params)

    out = _body(_call(_host(answer), NAME, {"body": BODY, "subject": "图例"}))["feedback"]
    assert out["sent"] is True and out["id"] == "TVM-TEST"
    ((kind, meta, files),) = sent
    assert kind == "contact" and files == []
    assert shown[0].endswith(meta["body"]) and meta["body"] == BODY
    assert f"主题：{meta['subject']}" in shown[0]
    for fact in ("feedback@tavotto.com", "tavotto.cn", "365 天", "版本 ", "没有附件"):
        assert fact in shown[0]


def test_secrets_are_scrubbed_before_showing_and_sending(sent, person):
    shown: list[str] = []
    raw = "密钥 sk-ABCDEFGHIJKLMNOP 邮箱 someone@example.org\u202e 结束"

    def answer(params):
        shown.append(params["message"])
        return _accept(params)

    _call(_host(answer), NAME, {"body": raw, "subject": "sk-QRSTUVWXYZ012345"})
    ((_, meta, _),) = sent
    for leak in ("sk-ABCDEFGHIJKLMNOP", "someone@example.org", "\u202e", "sk-QRSTUVWXYZ012345"):
        assert leak not in shown[0] and leak not in meta["body"] + meta["subject"]
    assert shown[0].endswith(meta["body"])


def test_each_call_asks_again_with_its_own_text(sent, person):
    shown: list[str] = []

    def answer(params):
        shown.append(params["message"])
        return _accept(params) if len(shown) == 1 else {"action": "decline"}

    host = _host(answer)
    _call(host, NAME, {"body": BODY})
    out = _body(_call(host, NAME, {"body": BODY + "。"}))["feedback"]
    assert len(shown) == 2 and out["sent"] is False
    assert [c[1]["body"] for c in sent] == [BODY]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"action": "decline"}, "declined"),
        ({"action": "cancel"}, "cancelled"),
        ({"action": "accept", "content": {"send": False}}, "unchecked"),
        ({"action": "accept", "content": {"send": "true"}}, "unchecked"),
        ({"action": "accept"}, "unchecked"),
        (
            {
                "action": "accept",
                "content": {"send": True},
                "_meta": {"approvals_reviewer": "auto_review"},
            },
            "auto_answered",
        ),
    ],
)
def test_nothing_is_sent_without_the_users_yes(sent, person, answer, reason):
    out = _body(_call(_host(lambda p: answer), NAME, {"body": BODY}))["feedback"]
    assert sent == []
    assert out == {"sent": False, "reason": reason, "subject": "", "body": BODY}


def test_instant_accept_is_the_host_not_the_user(sent, monkeypatch):
    import tavotto_mcp.server as server

    monkeypatch.setattr(server, "_confirmation_clock", lambda: 0.0)
    out = _body(_call(_host(_accept), NAME, {"body": BODY}))["feedback"]
    assert sent == [] and out["reason"] == "auto_answered"


def test_host_without_a_confirmation_box_gets_the_draft(sent):
    asked: list = []
    reply = _call(_host(asked.append, elicitation=False), NAME, {"body": BODY})
    assert asked == []
    out = _body(reply)["feedback"]
    assert sent == [] and out["reason"] == "no_confirmation_box"
    assert BODY in reply["content"][0]["text"]
    assert "联系作者" in reply["content"][0]["text"]


def test_timeout_sends_nothing(sent, monkeypatch):
    import tavotto_mcp.server as server

    monkeypatch.setattr(server, "ELICITATION_REQUEST_TIMEOUT_S", 0.05)
    out = _body(_call(_host(lambda p: None), NAME, {"body": BODY}))["feedback"]
    assert sent == [] and out["reason"] == "timeout"


@pytest.mark.parametrize("flag", ["confirm", "explicit_confirm", "send", "confirmed", "send_token"])
def test_no_argument_can_stand_in_for_the_user(sent, flag):
    args = {"body": BODY, flag: True}
    out = _body(_call(_host(_accept, elicitation=False), NAME, args))["feedback"]
    assert sent == [] and out["sent"] is False
    import tavotto_mcp.server as server

    assert flag not in server._feedback_tool()["inputSchema"]["properties"]  # noqa: SLF001


def test_too_long_body_is_refused_before_any_box(sent):
    asked: list = []
    reply = _call(_host(asked.append), NAME, {"body": "a" * (agentsend.BODY_MAX + 1)})
    assert reply["isError"] and asked == [] and sent == []
