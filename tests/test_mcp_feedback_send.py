"""`tavotto_feedback`（ADR 0248 第 11 期）：确认只认服务端弹的框，拿不到就一次也不发。

整条链路走 stdio server（`_PromptHost`）；两个真正联网的入口换成记账的假函数，全程零请求。
"""

from __future__ import annotations

import hashlib
import json
import queue
import zipfile
from pathlib import Path

import pytest

from tavotto.engine import agentsend, contactsend, diagnostics, diagsend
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
    for name in ("版本：", "系统：", "架构：", "安装方式：", "语言：zh-CN"):
        assert name in shown[0]
    assert "回复邮箱" not in shown[0]


@pytest.mark.parametrize(
    ("email", "tail"),
    [
        ("me@example.org", "回信将发到您的邮箱。"),
        ("", "这台电脑存不下回信；想收到回复，请留邮箱再发一次。"),
    ],
)
def test_delivered_but_reply_record_not_saved(sent, person, monkeypatch, email, tail):
    """送达了但回信令牌没存进本机：结果如实说，不再承诺「我的来信」里能看到回复。"""
    monkeypatch.setattr(
        contactsend,
        "start",
        lambda meta, files: {
            "state": "done",
            "message_id": "TVM-TEST",
            "gen": 1,
            "inbox_saved": False,
        },
    )
    reply = _call(_host(_accept), NAME, {"body": BODY, "reply_email": email})
    out = _body(reply)["feedback"]
    assert out["sent"] is True and out["inbox_saved"] is False
    text = reply["content"][0]["text"]
    assert tail in text and "我的来信" not in text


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
    assert out == {"kind": "message", "sent": False, "reason": reason, "subject": "", "body": BODY}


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


# ------------------------------- 诊断包 -------------------------------------
CANARY = "CANARY_7f3a_cell_value"


@pytest.fixture
def bundle_send(sent, monkeypatch, tmp_path):
    """诊断包那条链路：`prepare` 是真的（零网络），`start` 记下将上传的字节。"""
    monkeypatch.delenv("TAVOTTO_NO_DIAG_UPLOAD", raising=False)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    diagsend.reset_for_tests()
    started: list = []

    def fake_start(pid, **kw):
        data = diagsend.bundle_bytes(pid, scope=kw["scope"])
        started.append({**kw, "bytes": data})
        return {"state": "done", "report_id": "TVD-TEST"}

    monkeypatch.setattr(diagsend, "start", fake_start)
    monkeypatch.setattr(diagsend, "status", lambda *a, **kw: {"state": "done"})
    yield started
    diagsend.reset_for_tests()


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "fig_secret.py").write_text(f"print('{CANARY}')\n", encoding="utf-8")
    (root / "raw.csv").write_text(f"a\n{CANARY}\n", encoding="utf-8")
    return root


def _diag_args(root: Path, **extra) -> dict:
    return {"kind": "diagnostics", "project_path": str(root), **extra}


def test_bundle_sent_is_the_bytes_the_box_described(bundle_send, person, tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))
    shown: list[str] = []

    def answer(params):
        shown.append(params["message"])
        return _accept(params)

    out = _body(_call(_host(answer), NAME, _diag_args(root, body="导出失败了")))["feedback"]
    assert out["sent"] is True and out["id"] == "TVD-TEST"
    (call,) = bundle_send
    (saved,) = (tmp_path / "data" / "diagnostics").iterdir()
    assert call["bytes"] == saved.read_bytes()
    assert hashlib.sha256(call["bytes"]).hexdigest() == out["sha256"]
    assert call["confirmed"] is True and call["reply"] is False and call["summary"] is False
    assert call["note"] == "导出失败了" and shown[0].endswith("导出失败了")
    for fact in (out["sha256"], str(out["size"]), "report.json", "版本：", "类别：其他"):
        assert fact in shown[0]
    import io

    with zipfile.ZipFile(io.BytesIO(call["bytes"])) as z:
        assert set(z.namelist()) <= set(agentsend.STRICT_ENTRIES)
        assert all(f"- {name}（" in shown[0] for name in z.namelist())
        assert all(CANARY.encode() not in z.read(name) for name in z.namelist())


@pytest.mark.parametrize("damage", ["rewrite", "delete"])
def test_a_changed_local_file_is_not_sent(bundle_send, person, tmp_path, damage):
    def answer(params):
        for f in (tmp_path / "data" / "diagnostics").iterdir():
            f.write_bytes(b"tampered") if damage == "rewrite" else f.unlink()
        return _accept(params)

    out = _body(_call(_host(answer), NAME, {"kind": "diagnostics"}))["feedback"]
    assert bundle_send == []
    assert out["sent"] is False and out["code"] == "bundle_changed"


def test_rebuilt_bundle_asks_again(bundle_send, person, tmp_path, monkeypatch):
    root = _project(tmp_path)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))
    shown: list[str] = []

    def answer(params):
        shown.append(params["message"])
        return _accept(params) if len(shown) == 1 else {"action": "decline"}

    host = _host(answer)
    _call(host, NAME, _diag_args(root))
    second = _body(_call(host, NAME, _diag_args(root)))["feedback"]
    assert len(shown) == 2 and second["sent"] is False and len(bundle_send) == 1


@pytest.mark.parametrize(
    ("answer", "elicitation", "reason"),
    [
        ({"action": "decline"}, True, "declined"),
        ({"action": "cancel"}, True, "cancelled"),
        ({"action": "accept", "content": {"send": False}}, True, "unchecked"),
        (
            {
                "action": "accept",
                "content": {"send": True},
                "_meta": {"approvals_reviewer": "auto_review"},
            },
            True,
            "auto_answered",
        ),
        ({"action": "accept", "content": {"send": True}}, False, "no_confirmation_box"),
        (None, True, "timeout"),
    ],
)
def test_bundle_is_not_sent_without_the_users_yes(
    bundle_send, sent, person, tmp_path, monkeypatch, answer, elicitation, reason
):
    import tavotto_mcp.server as server

    root = _project(tmp_path)
    monkeypatch.setenv("TAVOTTO_MCP_ROOTS", str(tmp_path))
    monkeypatch.setattr(server, "ELICITATION_REQUEST_TIMEOUT_S", 0.05)
    reply = _call(_host(lambda p: answer, elicitation=elicitation), NAME, _diag_args(root))
    out = _body(reply)["feedback"]
    assert bundle_send == [] and sent == []
    assert out["reason"] == reason and Path(out["path"]).is_file()
    assert out["path"] in reply["content"][0]["text"]


def test_category_names_are_the_apps_own():
    dialogs = Path(__file__).parents[1] / "web/src/i18n/locales/zh-CN/dialogs.json"
    app = json.loads(dialogs.read_text(encoding="utf-8"))["settings"]["diagnostics"]["send"]
    assert agentsend.CATEGORY_LABELS == app["category"]
    assert tuple(agentsend.CATEGORY_LABELS) == diagsend.CATEGORIES


#: 维护者定稿（Desk 卡 c-ba29cdef84）：收件方、保存期限、附件情况
OPENINGS = {
    "message": "是否将这条反馈发送给 Tavotto 作者？\n来信与回复保存 365 天，并附上版本和系统信息，没有附件。作者的回复会显示在 Tavotto 应用的「我的来信」。",
    "diagnostics": "是否将这份诊断包发送给 Tavotto 作者？\n内容已脱敏，不含图、脚本和数据文件；存放在腾讯云（中国大陆），30 天后删除。作者无法从这里回复您。",
}


@pytest.mark.parametrize("kind", ["message", "diagnostics"])
def test_the_approved_opening_comes_before_any_text_of_the_call(bundle_send, tmp_path, kind):
    """宿主可能截掉长框的后半段：收件方与保存期限必须在最前、先于任何可变内容。"""
    shown: list[str] = []
    args = {"kind": kind, "body": "正文" * 100, "category": "export_failure"}
    if kind == "message":
        args |= {"subject": "主题甲", "reply_email": "me@example.org"}
    _call(_host(lambda p: shown.append(p["message"]) or {"action": "decline"}), NAME, args)
    box = shown[0]
    assert box.startswith(OPENINGS[kind] + "\n\n")
    assert box.endswith("正文" * 100)
    if kind == "message":
        assert "回复邮箱：me@example.org" in box and "主题：主题甲" in box
    else:
        assert "类别：导出失败" in box and "export_failure" not in box


def test_the_retention_the_copy_states_is_the_real_one():
    from tavotto.engine import contactinbox

    assert f"保存 {contactinbox.RETENTION_DAYS} 天" in agentsend.BOX_MESSAGE
    assert f"{diagsend.RETENTION_DAYS} 天后删除" in agentsend.BOX_DIAGNOSTICS


def test_an_entry_outside_the_strict_list_is_never_sent(bundle_send, person, tmp_path, monkeypatch):
    real = diagnostics.build_bundle

    def with_detail(**kw):
        import io

        buf = io.BytesIO(real(**kw))
        with zipfile.ZipFile(buf, "a") as z:
            z.writestr("detail-worker-log.txt", CANARY)
        return buf.getvalue()

    monkeypatch.setattr(diagnostics, "build_bundle", with_detail)
    asked: list = []
    out = _body(_call(_host(asked.append), NAME, {"kind": "diagnostics"}))["feedback"]
    assert out["reason"] == "not_strict" and asked == [] and bundle_send == []


def test_plugin_categories_match_the_engine():
    from tavotto_mcp import bridge

    assert bridge.DIAGNOSTICS_CATEGORIES == diagsend.CATEGORIES


def test_start_can_be_told_to_attach_no_error_summary(monkeypatch, tmp_path):
    """插件那条路不带确认框里没展示的摘要：`summary=False` 时连构建都不做。"""
    from tavotto.engine import diagsummary

    monkeypatch.delenv("TAVOTTO_NO_DIAG_UPLOAD", raising=False)
    monkeypatch.setattr(diagsend, "_run", lambda *a: None)
    built: list = []
    monkeypatch.setattr(diagsummary, "build", lambda scope: built.append(scope))
    diagsend.reset_for_tests()
    try:
        for summary, expected in ((False, []), (True, ["s"])):
            held = diagsend.prepare(diagnostics.build_bundle(), scope="s")
            diagsend.start(
                held["id"],
                confirmed=True,
                category="other",
                note="",
                scope="s",
                reply=False,
                summary=summary,
            )
            assert built == expected
            diagsend.reset_for_tests()
    finally:
        diagsend.reset_for_tests()
