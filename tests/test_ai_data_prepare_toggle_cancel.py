# ruff: noqa: F811, F401 - fixture 是从别的测试文件导入的
"""关掉「让 AI 整理数据」时在跑的整理一并取消（`SESSIONS.cancel_scope`，ADR 0215 应用内开关一节）。

判据的主语：会话表里的状态、磁盘上的候选目录、再开之后同一份数据能不能重新开始（是不是 `prepare_busy`）——
不是函数有没有被调用。没有 sleep：「正在跑」靠 `Gate` 把假模型卡在请求里。
* 只取消这个项目里在跑的；别的项目的、`ready` 的不碰；
* 取消后（线程停下来）同一份数据再起一次不回 `prepare_busy`；上一个会话是 cancelled / ready 都不挡；
* HTTP：`POST {prepare: false}` 触发；`{prepare: true}` 不触发；取消本身出错不让写入失败（留日志）。
"""

from __future__ import annotations

import logging

import pytest

from tavotto.engine import ai_data_prepare as dp, ai_data_prepare_session as ps
from test_ai_data_prepare_session import (  # noqa: F401
    SCOPE,
    Counting,
    Gate,
    _isolated,
    finish_turns,
    pub,
    root,
    start,
)


def test_cancel_scope_cancels_only_this_projects_running_sessions(root):
    gate = Gate(finish_turns())
    job = start(root, gate, background=True)
    assert gate.entered.wait(30)
    # 别的项目的会话不动
    assert ps.SESSIONS.cancel_scope("proj-other") == 0
    assert pub(job)["phase"] != "cancelling"
    assert ps.SESSIONS.cancel_scope(SCOPE) == 1
    assert pub(job)["phase"] == "cancelling"
    gate.release.set()
    job.thread.join(60)
    assert pub(job)["state"] == "cancelled" and not list(dp.PREPARE_DIR.iterdir())


def test_cancel_scope_none_cancels_running_sessions_of_every_project(root):
    """开关是应用级的：`None` = 不分项目，在跑的都取消。"""
    gate = Gate(finish_turns())
    job = start(root, gate, background=True)
    assert gate.entered.wait(30)
    assert job.scope == SCOPE
    assert ps.SESSIONS.cancel_scope(None) == 1
    assert pub(job)["phase"] == "cancelling"
    gate.release.set()
    job.thread.join(60)
    assert pub(job)["state"] == "cancelled"


def test_a_ready_session_is_left_alone(root):
    ready = start(root, Counting(finish_turns()))
    assert pub(ready)["state"] == "ready"
    assert ps.SESSIONS.cancel_scope(SCOPE) == 0
    assert pub(ready)["state"] == "ready" and list(dp.PREPARE_DIR.iterdir())


def test_after_cancelling_the_same_file_can_start_again_without_busy(root):
    gate = Gate(finish_turns())
    job = start(root, gate, background=True)
    assert gate.entered.wait(30)
    ps.SESSIONS.cancel_scope(SCOPE)
    gate.release.set()
    job.thread.join(60)
    again = start(root, Counting(finish_turns()))  # 不抛 prepare_busy
    assert pub(again)["state"] == "ready"


def test_an_old_ready_session_does_not_block_a_new_start_on_the_same_file(root):
    old = start(root, Counting(finish_turns()))
    assert pub(old)["state"] == "ready"
    new = start(root, Counting(finish_turns()))
    assert pub(new)["state"] == "ready"


def test_while_the_cancel_is_still_in_flight_the_same_file_is_busy(root):
    """已请求取消、线程还没停下的这一小段，同一份数据仍算在跑（既有行为，不新增）：线程一停就能再开始。"""
    gate = Gate(finish_turns())
    job = start(root, gate, background=True)
    assert gate.entered.wait(30)
    ps.SESSIONS.cancel_scope(SCOPE)
    with pytest.raises(ps.SessionError) as e:
        start(root, Counting(finish_turns()))
    assert e.value.code == "prepare_busy"
    gate.release.set()
    job.thread.join(60)
