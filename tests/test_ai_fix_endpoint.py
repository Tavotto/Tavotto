"""`POST /api/ai/fix` 与卡片回答 / 取消端点（智能修复 D2b，ADR 0148 / 0149）。

判据的主语：**HTTP 响应体与 SSE 提示**（不是 `fixsession` 内部状态）；会话认证由 `tests/test_browser_auth.py` 统一看护。
假模型、假主目录、假配置目录；不联网。
"""

# ruff: noqa: F811 — 夹具（client / fake_pool / sessions）从别的测试文件导入复用，参数名与导入名相同
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from tavotto.engine import ai_bridge, ai_providers, fixsession, prepsession
from tavotto.engine.agent_runner.loop import HttpModel
from tavotto.engine.agent_runner.redact import Redactor
from tavotto.engine.agent_runner.wires import OpenAIResponsesWire, ToolCall, Turn
from test_preparation_api import client, fake_pool  # noqa: F401 — 夹具复用
from test_preparation_session import _create_ready, sessions  # noqa: F401

KEY = "sk-" + "test-" + "CANARYkey1234567890"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    (cfg / "config.json").write_bytes(b'{"ai": {"providers": []}}')
    monkeypatch.setattr(prepsession.SESSIONS, "ai_connected", lambda: False)
    # 默认：这台机器上没有可用的 Codex / Claude Code（装没装都不该影响判据）；CLI 用例自己放开
    monkeypatch.setattr(ai_bridge, "agent_caps", lambda _agent_id: None)
    fixsession.SESSIONS.reset_for_tests()
    yield
    fixsession.SESSIONS.reset_for_tests()


class Scripted:
    def __init__(self, *steps):
        self.steps, self.calls = list(steps), 0

    def complete(self, **_kw) -> Turn:
        self.calls += 1
        if not self.steps:
            return Turn(text="done", stop="end")
        return Turn(
            tool_calls=[
                ToolCall(f"c{self.calls}_{i}", n, a) for i, (n, a) in enumerate(self.steps.pop(0))
            ],
            stop="tool_use",
        )


def connect(monkeypatch, model):
    ai_providers.save(
        {
            "id": "x",
            "label": "x",
            "agent": "claude",
            "base_url": "https://api.example.com",
            "api_key": KEY,
            "default_model": "m1",
        }
    )
    ai_providers.set_active("claude", "x")
    monkeypatch.setattr(fixsession, "build_model", lambda conn: (model, Redactor(conn["api_key"])))


def poll(client, fix_id, pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        body = client.get(f"/api/ai/fix/{fix_id}").get_json()
        if pred(body):
            return body
        time.sleep(0.02)
    raise AssertionError(f"timed out; last={body}")


def test_without_an_api_connection_the_endpoint_says_unavailable_and_capabilities_agree(client):
    resp = client.post("/api/ai/fix", json={"session_id": "s1", "script": "fig.py"})
    assert resp.status_code == 200 and resp.get_json() == {
        "ok": False,
        "reason": "ai_fix_unavailable",
    }
    assert client.get("/api/ai/capabilities").get_json()["ai_fix_available"] is False


def test_capabilities_say_available_once_an_api_connection_is_selected(client, monkeypatch):
    connect(monkeypatch, Scripted())
    body = client.get("/api/ai/capabilities?refresh=1").get_json()
    assert body["ai_fix_available"] is True
    assert KEY not in client.get("/api/ai/capabilities").get_data(as_text=True)


@pytest.mark.parametrize("body", [None, {}, {"session_id": "s"}, {"session_id": 1, "script": "x"}])
def test_endpoint_refuses_malformed_bodies(client, body):
    assert client.post("/api/ai/fix", json=body).status_code == 400


def test_unknown_preparation_session_is_a_session_error_not_a_fix(client, monkeypatch):
    connect(monkeypatch, Scripted())
    resp = client.post("/api/ai/fix", json={"session_id": "nope", "script": "fig.py"})
    assert resp.status_code in (404, 409) and resp.get_json().get("ok") is not True


def test_full_flow_start_card_answer_finish(client, tmp_path, fake_pool, sessions, monkeypatch):
    _root, _pj, report = _create_ready(client, tmp_path)
    model = Scripted(
        [("read_run_report", {})],
        [("ask_user", {"question": "数据在哪？", "options": [{"id": "a", "label": "A"}]})],
        [("finish", {"outcome": "not_fixed", "summary": "还没修好"})],
    )
    connect(monkeypatch, model)
    pokes: list[dict] = []
    from tavotto import app as m

    q = __import__("queue").Queue()
    m._sse_subs.append(q)
    try:
        resp = client.post(
            "/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"}
        )
        body = resp.get_json()
        assert resp.status_code == 200 and body["ok"] is True and body["fix_id"].startswith("fx_")
        fid = body["fix_id"]
        card = poll(client, fid, lambda b: b["state"] == "waiting")["card"]
        assert card["kind"] == "choice" and card["options"] == [{"id": "a", "label": "A"}]
        # 同一张准备会话再点 = 复用同一个修复会话；另一个并发请求 = 忙
        again = client.post(
            "/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"}
        )
        assert again.get_json() == {"ok": True, "fix_id": fid}
        # 坏回答 400；错 card id 409；对的才放行
        assert (
            client.post(
                f"/api/ai/fix/{fid}/answer", json={"card_id": card["id"], "answer": "zzz"}
            ).status_code
            == 400
        )
        assert (
            client.post(
                f"/api/ai/fix/{fid}/answer", json={"card_id": "bad", "answer": "a"}
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/ai/fix/{fid}/answer", json={"card_id": card["id"], "answer": "a"}
            ).status_code
            == 200
        )
        done = poll(client, fid, lambda b: b["state"] == "finished")
        assert done["outcome"] == "not_fixed" and done["summary"] == "还没修好"
        # SSE 只有「重读」提示：事件名 + 项目 + 会话 id，没有卡片内容
        while not q.empty():
            pokes.append(q.get_nowait())
    finally:
        m._sse_subs.remove(q)
    fix_events = [d for e, d in pokes if e == "ai.fix"]
    assert fix_events and all(set(d) == {"pj", "fix_id"} for d in fix_events)
    assert "数据在哪" not in repr(fix_events)


@pytest.mark.parametrize("cancel", [False, True])
def test_fix_recovery_preserves_model_state_and_waits_for_the_card(
    client, tmp_path, fake_pool, sessions, monkeypatch, cancel
):
    _root, _pj, report = _create_ready(client, tmp_path)
    requests = []
    reasoning = {"type": "reasoning", "id": "rs_1", "encrypted_content": "PRIVATE_PROGRESS"}

    def post(url, headers, body, **kw):
        requests.append(body)
        if len(requests) == 1:
            reply = {
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [reasoning],
            }
        else:
            if (reasoning in body["input"]) != (len(requests) == 2):
                return (
                    400,
                    {},
                    b"{}",
                )  # Recovery state is needed once, then actual tool results suffice.
            name = "ask_user" if len(requests) == 2 else "finish"
            args = (
                {"question": "数据在哪？", "options": [{"id": "a", "label": "A"}]}
                if name == "ask_user"
                else {"outcome": "not_fixed", "summary": "仍需提供数据"}
            )
            reply = {
                "status": "completed",
                "output": [
                    {
                        "type": "function_call",
                        "name": name,
                        "call_id": f"call_{len(requests)}",
                        "arguments": json.dumps(args),
                    }
                ],
            }
        reply["usage"] = {"input_tokens": 10, "output_tokens": 10}
        return 200, {}, json.dumps(reply).encode()

    model = HttpModel(
        OpenAIResponsesWire(),
        base_url="https://example.test",
        api_key=KEY,
        model="test",
        post=post,
        max_attempts=1,
    )
    connect(monkeypatch, model)
    fid = client.post(
        "/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"}
    ).get_json()["fix_id"]
    state = poll(client, fid, lambda b: b["state"] in ("waiting", "finished"))
    assert state["state"] == "waiting", state
    card = state["card"]
    assert card["kind"] == "choice" and len(requests) == 2
    assert "PRIVATE_PROGRESS" not in json.dumps(state)
    if cancel:
        assert client.post(f"/api/ai/fix/{fid}/cancel").status_code == 200
    else:
        assert (
            client.post(
                f"/api/ai/fix/{fid}/answer", json={"card_id": card["id"], "answer": "a"}
            ).status_code
            == 200
        )
    done = poll(client, fid, lambda b: b["state"] == "finished")
    assert done["outcome"] == ("cancelled" if cancel else "not_fixed")
    assert len(requests) == (2 if cancel else 3)
    assert "PRIVATE_PROGRESS" not in json.dumps(done)


def test_cancel_endpoint_ends_the_session(client, tmp_path, fake_pool, sessions, monkeypatch):
    _root, _pj, report = _create_ready(client, tmp_path)
    connect(monkeypatch, Scripted([("propose_fix", {"summary": "x"})]))
    fid = client.post(
        "/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"}
    ).get_json()["fix_id"]
    poll(client, fid, lambda b: b["state"] == "waiting")
    assert client.post(f"/api/ai/fix/{fid}/cancel").status_code == 200
    assert poll(client, fid, lambda b: b["state"] == "finished")["outcome"] == "cancelled"


def test_cancel_from_another_login_ends_the_session_and_a_new_one_is_answerable(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    from tavotto import app as m

    _root, _pj, report = _create_ready(client, tmp_path)
    ask = [("ask_user", {"question": "数据在哪？", "options": [{"id": "a", "label": "A"}]})]
    done = [("finish", {"outcome": "not_fixed", "summary": "没修好"})]
    connect(monkeypatch, Scripted(ask, ask, done))
    login = ["first"]
    monkeypatch.setattr(m, "_card_login", lambda: login[0])

    def start() -> str:
        body = {"session_id": report["session_id"], "script": "fig.py"}
        return client.post("/api/ai/fix", json=body).get_json()["fix_id"]

    def answer(fid: str, card: dict, value: str):
        url = f"/api/ai/fix/{fid}/answer"
        return client.post(url, json={"card_id": card["id"], "answer": value})

    first = start()
    card = poll(client, first, lambda b: b["state"] == "waiting")["card"]
    login[0] = "second"
    assert answer(first, card, "a").status_code == 403
    assert answer(first, card, "skip").status_code == 200
    assert poll(client, first, lambda b: b["state"] == "finished")["outcome"] == "cancelled"
    second = start()
    assert second != first
    card = poll(client, second, lambda b: b["state"] == "waiting")["card"]
    assert answer(second, card, "a").status_code == 200
    poll(client, second, lambda b: b["state"] == "finished")


def test_unknown_fix_id_is_404_on_every_endpoint(client, tmp_path, fake_pool, sessions):
    _create_ready(client, tmp_path)  # 先有打开的项目（端点按项目 scope 找会话）
    assert client.get("/api/ai/fix/fx_nope").status_code == 404
    assert (
        client.post(
            "/api/ai/fix/fx_nope/answer", json={"card_id": "c", "answer": "yes"}
        ).status_code
        == 404
    )
    assert client.post("/api/ai/fix/fx_nope/cancel").status_code == 404
    assert client.post("/api/ai/fix/fx_nope/answer", data="x").status_code == 400


@pytest.mark.parametrize("bad", ["/etc/passwd.py", "../../outside.py", "other.py", ""])
def test_script_must_match_the_preparation_session_and_stay_in_the_project(
    client, tmp_path, fake_pool, sessions, monkeypatch, bad
):
    _root, _pj, report = _create_ready(client, tmp_path)
    connect(monkeypatch, Scripted())
    resp = client.post("/api/ai/fix", json={"session_id": report["session_id"], "script": bad})
    assert resp.status_code == 400 and resp.get_json()["code"] == "fix_script_mismatch"
    assert fixsession.SESSIONS.active() is None


def test_a_symlinked_script_escaping_the_project_is_refused(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    import os

    root, _pj, report = _create_ready(client, tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_bytes(b"print(1)\n")
    target = root / "fig.py"
    target.unlink()
    try:
        os.symlink(outside, target)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    connect(monkeypatch, Scripted())
    resp = client.post("/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"})
    assert resp.status_code == 400 and resp.get_json()["code"] == "fix_script_outside_project"
    assert fixsession.SESSIONS.active() is None


# =========================================================================== CLI 连接（D3）
def test_with_only_a_cli_the_endpoint_starts_a_cli_session_not_the_builtin_loop(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    import sys

    _root, _pj, report = _create_ready(client, tmp_path)
    monkeypatch.setattr(
        ai_bridge, "agent_caps", lambda agent_id: {"id": agent_id, "usable": agent_id == "codex"}
    )
    assert client.get("/api/ai/capabilities").get_json()["ai_fix_available"] is True
    started: dict = {}

    def launcher(agent_id, *, callback_url, project_root):
        started.update(agent=agent_id, url=callback_url)

        def build(fix_id, token, prompt):
            started.update(fix_id=fix_id, prompt=prompt)
            return fixsession.CliLaunch([sys.executable, "-c", "pass"], {}, str(project_root))

        return build

    monkeypatch.setattr(fixsession, "cli_launcher", launcher)
    resp = client.post("/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"})
    body = resp.get_json()
    assert resp.status_code == 200 and body["ok"] is True
    assert started["agent"] == "codex" and started["url"].startswith("http://127.0.0.1:")
    # 同一份提示词：内置循环的系统提示 + CLI 补充
    end = poll(client, body["fix_id"], lambda b: b["state"] == "finished")
    # 假 CLI 从没来取过修复工具清单：工具没接上，单独一个原因码
    assert (end["outcome"], end["reason"]) == ("failed", "cli_no_tools")
    assert started["prompt"].startswith(fixsession.SYSTEM_PROMPT)
    assert "LANGUAGE" not in started["prompt"]  # 没带界面语言：不指定
    # 中文界面：AI 写给用户的话要用中文；语言那一段在准备报告之前（报告被截断也不丢）
    resp = client.post(
        "/api/ai/fix",
        json={"session_id": report["session_id"], "script": "fig.py", "locale": "zh-CN"},
    )
    fix_id = resp.get_json()["fix_id"]
    poll(client, fix_id, lambda b: b["state"] == "finished")
    head = started["prompt"].split("Current preparation report")[0]
    assert fixsession.language_rule("zh-CN") in head and "Simplified Chinese" in head


def test_an_api_connection_still_wins_over_a_cli(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    _root, _pj, report = _create_ready(client, tmp_path)
    connect(monkeypatch, Scripted([("finish", {"outcome": "not_fixed", "summary": "还没修好"})]))
    monkeypatch.setattr(ai_bridge, "agent_caps", lambda agent_id: {"id": agent_id, "usable": True})
    monkeypatch.setattr(
        fixsession, "cli_launcher", lambda *a, **k: pytest.fail("the builtin loop must be used")
    )
    body = client.post(
        "/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"}
    ).get_json()
    assert body["ok"] is True
    assert (
        poll(client, body["fix_id"], lambda b: b["state"] == "finished")["outcome"] == "not_fixed"
    )


def test_desktop_fix_reads_outside_home_but_credentials_stay_denied(
    client, tmp_path, tmp_path_factory, fake_pool, sessions, monkeypatch
):
    """维护者 Desk 卡 c-f13704c3c3（scope=c）：桌面修复会话的读取范围与宿主一致——不限可读根，只留凭据硬拦。"""
    from tavotto.engine import fixtools

    _root, _pj, report = _create_ready(client, tmp_path)
    connect(monkeypatch, Scripted([("finish", {"outcome": "not_fixed", "summary": "x"})]))
    made: list[fixtools.FixContext] = []
    real = fixtools.FixContext.for_fix_session.__func__

    def spy(cls, *a, **kw):
        ctx = real(cls, *a, **kw)
        made.append(ctx)
        return ctx

    monkeypatch.setattr(fixtools.FixContext, "for_fix_session", classmethod(spy))
    resp = client.post("/api/ai/fix", json={"session_id": report["session_id"], "script": "fig.py"})
    assert resp.status_code == 200 and resp.get_json()["ok"] is True
    assert len(made) == 1
    scope = made[0].scope
    elsewhere = (
        tmp_path_factory.mktemp("elsewhere") / "d.csv"
    )  # 既不在项目、也不在主目录、也不在解释器前缀里
    elsewhere.write_text("x\n", encoding="utf-8")
    assert scope.check(str(elsewhere)).ok is True
    secret = Path(made[0].home) / ".ssh" / "id_rsa"
    assert scope.check(str(secret)).ok is False
