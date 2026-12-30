# ruff: noqa: F811 - `bridge` / `db` / `adapter` 是从别的用例导入的 fixture，用例参数同名
"""收尾写历史库遇到 `database is locked`：结局照实、会话照样走到终态。

判据的主语：真实 `ai_bridge.run` 起的那个会话线程写下的内存会话与历史库那一行；锁忙用注入的 `OperationalError` 模拟
（与 SQLite 等满 `BUSY_TIMEOUT_S` 之后抛的是同一个异常），重试间隔清零。
"""

from __future__ import annotations

import sqlite3
import threading
import time

import pytest

from tavotto.engine import ai_bridge, ai_history, ai_tasks
from tests.test_ai_tasks import FakeExecutor, _env, adapter, db  # noqa: F401 —— fixture
from tests.test_changeplan_script import EDIT, bridge  # noqa: F401 —— fixture


@pytest.fixture(autouse=True)
def _ledger(monkeypatch):
    monkeypatch.setattr(ai_history, "BUSY_RETRY_DELAYS_S", (0, 0))
    ai_bridge.stop_owner_loop()  # 补记由用例自己触发，心跳线程不插队
    monkeypatch.setattr(ai_bridge, "ensure_owner_loop", lambda: None)
    ai_history.UNRECORDED_ENDS.clear()
    yield
    ai_history.UNRECORDED_ENDS.clear()


def _locked(monkeypatch, name: str, times: int | None):
    """让 `ai_history.<name>` 抛锁忙 `times` 次（None = 一直抛），回调用次数与解锁开关。"""
    real = getattr(ai_history, name)
    state = {"calls": 0, "left": times}

    def fake(*a, **k):
        state["calls"] += 1
        if state["left"] is None or state["left"] > 0:
            if state["left"] is not None:
                state["left"] -= 1
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)

    monkeypatch.setattr(ai_history, name, fake)
    return state


def lock_end_writes(monkeypatch) -> dict:
    """只让终态那次写库撞锁：`record_end` 本身照跑（待补记的列由它留下），读不受影响。回解锁开关。"""
    real = ai_history._write_end
    state = {"locked": True}

    def fake(*a, **k):
        if state["locked"]:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)

    monkeypatch.setattr(ai_history, "_write_end", fake)
    return state


def _run(state, code=EDIT):
    """直写路径跑一轮，等会话线程结束，回 `(sid, 内存会话, ai.done 载荷)`。"""
    state["code"] = code
    events: list = []
    sid = ai_bridge.run(
        "codex",
        "fig1.py",
        "把标题改成 new",
        str(state["figs"]),
        on_event=lambda name, data: events.append((name, data)),
    )
    for t in threading.enumerate():
        if t.name == f"ai-{sid}":
            t.join(120)
            assert not t.is_alive(), "会话线程没结束"
    (done,) = [d for n, d in events if n == "ai.done"]
    return sid, ai_bridge.SESSIONS[sid], done


def _assert_succeeded(sess, done):
    assert (done["status"], done["changed"]) == ("done", True), done
    assert done["diff"] and not done.get("error")
    assert sess["status"] == "done" and sess["final"] and sess["ended_ms"]


def test_one_busy_write_keeps_the_success_and_records_it(bridge, monkeypatch):
    calls = _locked(monkeypatch, "record_end", 1)
    sid, sess, done = _run(bridge)
    _assert_succeeded(sess, done)
    assert calls["calls"] == 2 and done["rev"] == sess["rev"] is not None
    row = ai_history.get(sid)
    assert (row["status"], bool(row["changed"])) == ("done", True)


def test_persistently_busy_still_ends_and_is_recorded_later(bridge, monkeypatch, caplog):
    calls = _locked(monkeypatch, "record_end", None)
    closed: list[str] = []
    removed: list[str] = []
    monkeypatch.setattr(ai_bridge.convertwrite, "close", closed.append)
    monkeypatch.setattr(ai_bridge.ai_attachments, "remove_session", removed.append)
    sid, sess, done = _run(bridge)
    _assert_succeeded(sess, done)
    assert calls["calls"] == 3, "重试有界"
    assert closed == [sid] and removed == [sid], "令牌与参考图照样收掉"
    assert done["rev"] is None and sess["rev"] is None, "没记上就没有版本号"
    assert ai_history.get(sid)["ended_ms"] is None, "历史库如实停在未结束"
    assert "没能写进历史库" in caplog.text

    seen = ai_history.head_rev()
    ai_bridge._owner_tick()  # 还锁着：留着下次
    assert sid in ai_history.UNRECORDED_ENDS
    calls["left"] = 0
    time.sleep(0.02)
    ai_bridge._owner_tick()
    assert not ai_history.UNRECORDED_ENDS
    row = ai_history.get(sid)
    assert row["status"] == "done" and sess["rev"] > seen
    assert row["ended_ms"] == sess["ended_ms"], "补记的是真实结束时刻，不是补记时刻"
    changed = ai_bridge.changes(sess["project"], seen)["sessions"]
    assert [(c["id"], c["status"], c["final"]) for c in changed] == [(sid, "done", True)]


def test_a_real_failure_stays_failed_when_the_ledger_is_busy(bridge, monkeypatch):
    _locked(monkeypatch, "record_end", None)
    _sid, sess, done = _run(bridge, "raise SystemExit(3)")
    assert done["status"] == "failed" == sess["status"] and sess["final"]


def test_busy_cancel_result_does_not_change_the_outcome(bridge, monkeypatch):
    calls = _locked(monkeypatch, "record_cancel_result", None)
    _sid, sess, done = _run(bridge)
    _assert_succeeded(sess, done)
    assert calls["calls"] == 3


def test_busy_task_phase_does_not_degrade_the_task(bridge, monkeypatch):
    calls = _locked(monkeypatch, "record_task_phase", None)
    bridge["code"] = EDIT
    sid = ai_bridge.run("codex", "fig1.py", "把标题改成 new", str(bridge["figs"]), plan_only=True)
    for t in threading.enumerate():
        if t.name == f"ai-{sid}":
            t.join(120)
    out = ai_bridge.plan_outcome(sid, str(bridge["figs"]))
    assert calls["calls"], "这条路径得真的写过阶段"
    assert out["status"] == "done" and out["new_bytes"], out


SLOW = "import time; time.sleep(60)"


def _start(state):
    state["code"] = SLOW
    return ai_bridge.run("codex", "fig1.py", "把标题改成 new", str(state["figs"]))


def _join(sid):
    for t in threading.enumerate():
        if t.name == f"ai-{sid}":
            t.join(120)
            assert not t.is_alive(), "会话线程没结束"


@pytest.mark.parametrize("end_also_busy", [False, True])
def test_stop_tries_once_and_the_row_still_ends_cancelled(bridge, monkeypatch, end_also_busy):
    status = _locked(monkeypatch, "update_status", None)
    end = _locked(monkeypatch, "record_end", None if end_also_busy else 0)
    sid = _start(bridge)
    assert ai_bridge.cancel(sid) is True
    assert status["calls"] == 1, "用户在等：只试一次"
    _join(sid)
    assert ai_bridge.SESSIONS[sid]["status"] == "cancelled"
    if end_also_busy:
        end["left"] = 0
        ai_bridge._owner_tick()
    row = ai_history.get(sid)
    assert row["status"] == "cancelled" and row["ended_ms"], "不许一直开着"


def test_shutdown_waits_for_a_busy_ledger_only_once(bridge, monkeypatch):
    """`interrupt_all` 逐会话串行：锁着时只写一次，其余会话照样终止。"""
    monkeypatch.setattr(ai_bridge, "SESSIONS", {})
    status = _locked(monkeypatch, "update_status", None)
    sids = []
    for name in ("fig1.py", "fig2.py"):
        (bridge["figs"] / name).write_text("x = 1\n", encoding="utf-8")
        bridge["code"] = SLOW
        sids.append(ai_bridge.run("codex", name, "改", str(bridge["figs"])))
    assert ai_bridge.interrupt_all() == 2
    assert status["calls"] == 1
    for sid in sids:
        _join(sid)
        assert ai_history.get(sid)["status"] == "interrupted"


@pytest.mark.parametrize(
    "stop, expected",
    [(ai_bridge.cancel, "cancelled"), (lambda sid: ai_bridge.interrupt_all(), "interrupted")],
    ids=["cancel", "interrupt"],
)
def test_the_stop_intent_is_visible_before_the_process_dies(bridge, monkeypatch, stop, expected):
    """收尾线程可能在 `_terminate` 返回之前就跑完（Windows 上进程退得快）：那时就得看得到停止意图。"""
    monkeypatch.setattr(ai_bridge, "SESSIONS", {})
    _locked(monkeypatch, "update_status", None)  # 随后那一次补写锁忙：库里只有收尾写的那份
    real = ai_bridge._terminate

    def terminate_then_let_the_pump_finish(sess):
        real(sess)
        if threading.current_thread().name != f"ai-{sess['id']}":
            _join(sess["id"])

    monkeypatch.setattr(ai_bridge, "_terminate", terminate_then_let_the_pump_finish)
    sid = _start(bridge)
    assert stop(sid)
    assert ai_bridge.SESSIONS[sid]["final"]
    assert ai_bridge.SESSIONS[sid]["status"] == expected
    assert ai_history.get(sid)["status"] == expected


def test_every_history_reader_sees_the_outcome_before_it_is_recorded(bridge, monkeypatch):
    lock = lock_end_writes(monkeypatch)
    sid, sess, done = _run(bridge)
    project = sess["project"]

    def check(status):
        row = ai_history.get(sid)
        assert (row["status"], row["changed"]) == (status, True)
        assert row["diff"] == sess["diff"] and row["ended_ms"] == sess["ended_ms"]
        for wanted in ("", status):
            page = ai_history.list_sessions(project, status=wanted)
            assert page["total"] == 1 and page["sessions"][0]["status"] == status, wanted
            assert page["sessions"][0]["changed"] is True
        assert ai_history.list_sessions(project, status="running")["total"] == 0
        (change,) = ai_bridge.changes(project, 0)["sessions"]
        assert (change["status"], change["final"], change["changed"]) == (status, True, True)
        assert ai_history.latest_change_to(project, "fig1.py")["status"] == status

    assert sid in ai_history.UNRECORDED_ENDS
    check("done")
    assert ai_bridge.revertible_edit(project, "fig1.py")["session"] == sid
    # 断线恢复的索引仍然列它：页面要靠它建占位、再读详情收尾
    (still_open,) = ai_history.list_sessions(project, status="open")["sessions"]
    assert still_open["status"] == "running", "页面只对这个状态建占位"

    ai_bridge.revert(sid)
    check("reverted")
    lock["locked"] = False
    ai_history.flush_unrecorded_ends()
    assert not ai_history.UNRECORDED_ENDS
    check("reverted")
    assert ai_history.list_sessions(project, status="open")["total"] == 0


def test_a_resent_data_task_sees_the_finished_task_before_it_is_recorded(adapter, db, monkeypatch):
    """数据出图任务不在内存会话表里：同一请求 id 重发（去重分支）与任务详情只能读历史库。"""
    lock_end_writes(monkeypatch)
    res = ai_tasks.run_task(ai_tasks.TaskEnvelope.from_dict(_env()), FakeExecutor(), db_path=db)
    row = ai_tasks.load(res["task_id"], db_path=db)
    assert (row["status"], row["outcome"], row["final"]) == ("done", "completed", True)
    assert row["verification"] == res["verification"] and row["phase"] is None
    (recent,) = ai_history.recent_task_rows(
        ai_history.get(res["task_id"], db_path=db)["project"], row["task_type"], 0, db_path=db
    )
    assert (recent["status"], recent["outcome"]) == ("done", "completed")


@pytest.mark.parametrize("times", [1, None])
def test_run_task_reports_the_real_outcome_when_the_ledger_is_busy(adapter, db, monkeypatch, times):
    calls = _locked(monkeypatch, "record_end", times)
    woken: list = []
    monkeypatch.setattr(ai_bridge, "ensure_owner_loop", lambda: woken.append(1))
    res = ai_tasks.run_task(ai_tasks.TaskEnvelope.from_dict(_env()), FakeExecutor(), db_path=db)
    assert (res["status"], res["outcome"], res["final"]) == ("done", "completed", True), res
    assert res["verification"]
    if times is None:
        assert calls["calls"] == 3
        assert woken, "不经 `run()` 的任务也得有人补记"
        calls["left"] = 0
        ai_history.flush_unrecorded_ends()
    row = ai_tasks.load(res["task_id"], db_path=db)
    assert (row["status"], row["outcome"]) == ("done", "completed")
