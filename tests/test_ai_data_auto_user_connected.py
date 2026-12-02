# ruff: noqa: F811, F401 - 夹具从别的测试文件导入，用例参数同名
"""「读懂数据」的 `auto` 只用用户自己在 Tavotto 里连接的 AI（维护者 2026-12-02 的决定，原话「B2」）。

1.0 起数据出图默认打开、`auto` 是缺省值。判据的主语：**数据发给谁**——
* 只有本机识别到的订阅命令行（Claude Code / Codex）、没有 Key 连接：`auto` 下一个请求都不发，状态是 `none`；
* 订阅仍在可选清单里，用户在菜单里**指定**它之后才用它；
* 有 Key 连接时 `auto` 用 Key，并且整个过程不去找订阅命令行（后台线程里也不会顺延过去）。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_aichoice as C, ai_data_roles as R, ai_structured
from tests.test_ai_data_roles import D, isolate, project
from tests.test_ai_data_understanding_choice import (
    go,
    hosts,
    no_cached_capabilities,
    real_settings,
    two_keys,
    with_sub,
)

CLI_CONN = {"kind": "cli", "agent": "codex", "model": "gpt-x", "conn_id": "sub:codex"}


def test_with_only_a_detected_subscription_auto_sends_nothing(
    tmp_path, real_settings, with_sub, monkeypatch
):
    # 本机确实有一个能做无工具单轮的订阅命令行（改动前 `auto` 会顺延到它）
    monkeypatch.setattr(ai_structured, "find_cli_connection", lambda **_k: (dict(CLI_CONN), "", ""))
    assert C.read_choice() == ("auto", None)
    st = R.understanding_state()
    assert st["state"] == "none" and st["connection"] is None and st["mode"] == "auto"
    assert "sub:codex" in [o["id"] for o in st["options"]], "订阅仍列在可选清单里，等用户自己选"
    assert R.available() is False
    fake = D.FakeTransport([])
    assert go(tmp_path, post=fake) is None, "没有可用连接：不起任务，响应里不会有 understanding"
    assert fake.calls == []


def test_the_subscription_is_used_only_after_the_user_picks_it(real_settings, with_sub):
    assert R._available_connection() is None
    C.write_choice("connection", "sub:codex")
    conn = R._available_connection()
    assert conn is not None and C.conn_id(conn) == "sub:codex"
    assert R.understanding_state()["state"] == "on"
    C.write_choice("auto")
    assert R._available_connection() is None, "改回 auto 就又不用它了"


def test_with_a_key_auto_uses_the_key_and_never_looks_for_a_cli(
    tmp_path, real_settings, two_keys, with_sub, monkeypatch
):
    def no_cli(*_a, **_k):
        raise AssertionError("auto 不该去找订阅命令行")

    monkeypatch.setattr(ai_structured, "find_cli_connection", no_cli)
    assert C.conn_id(R._available_connection()) == "a"
    fake = D.FakeTransport([])
    go(tmp_path, post=fake)
    assert hosts(fake) and set(hosts(fake)) == {"gw-a.invalid"}


def test_auto_passes_the_chosen_key_without_refreshing_it_and_a_pinned_one_is_refreshed(
    tmp_path, real_settings, two_keys, monkeypatch
):
    """`auto` 把 `start` 挑中的 Key 显式传给 `call_structured`，但**不**先刷新令牌（与改动前等价：读懂数据的预算不到刷新的门槛，
    原先也从不刷新）——否则缓慢的刷新端点会排在计时区间之前，把整件事拖过界面的轮询上限。用户指定的连接照旧先刷新那一条。"""
    refreshed: list[str] = []
    real = C.refresh_key

    def spy(conn):
        refreshed.append(conn.get("provider_id"))
        return real(conn)

    monkeypatch.setattr(C, "refresh_key", spy)
    seen: list[dict] = []
    orig = ai_structured.call_structured

    def call(**kw):
        seen.append(kw)
        return orig(**kw)

    monkeypatch.setattr(ai_structured, "call_structured", call)
    go(tmp_path, post=D.FakeTransport([]))
    assert seen and seen[0]["conn"]["provider_id"] == "a", "auto：显式传挑中的那条"
    assert refreshed == [], "auto：不先刷新"
    C.write_choice("connection", "b")
    R.reset_for_tests()
    go(tmp_path / "again", post=D.FakeTransport([]))
    assert seen[-1]["conn"]["provider_id"] == "b" and refreshed == ["b"], "指定的连接：只刷新那一条"
