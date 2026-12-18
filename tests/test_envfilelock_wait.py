"""桌面遇到别处握着环境锁：排队等，不直接拒（维护者 Desk 卡 c-9a8370a467 `lock=wait`）。

判据的主语：

* **对方放手之后调用方自己继续**（拿到锁、进入受保护段），并且界面回调先收到「在等」、结束时收到空串；
* **等满时限**：一句话 + 带 `timed_out` 的 `EnvironmentBusy`，不卡死、不静默；pip 一次没被调；
* **取消**：会话取消事件一置位就停，回 `cancelled`，不是 `env_busy`；
* **宿主不等**：`wait=False` 立刻拒（宿主那边由 `fixhost` 回 `next: ask_user`）。

另一个「进程」用本进程的另一个线程 + 另一个文件描述符扮演（flock 按打开文件描述，同进程两次 open 同样互斥）。界面文案是占位。
"""

from __future__ import annotations

import threading
import time

import pytest

from tavotto.engine import deprepair, envfilelock, envlease
from tavotto.engine.fixtools import FixContext, executors


@pytest.fixture(autouse=True)
def _tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(envfilelock, "WAIT_INTERVAL", 0.03)
    monkeypatch.setattr(envfilelock, "DEFAULT_WAIT", True)
    yield


class Holder:
    """在另一个线程里握着某个环境的锁，直到 `release()`。"""

    def __init__(self, python: str) -> None:
        self.go = threading.Event()
        self.up = threading.Event()
        self.t = threading.Thread(target=self._run, args=(python,), daemon=True)
        self.t.start()
        assert self.up.wait(5)

    def _run(self, python: str) -> None:
        with envfilelock.hold("k", python):
            self.up.set()
            self.go.wait(10)

    def release(self) -> None:
        self.go.set()
        self.t.join(5)


def test_waits_until_the_other_side_lets_go_then_carries_on_and_reports_progress(tmp_path):
    py = str(tmp_path / "py")
    h = Holder(py)
    seen: list[str] = []
    threading.Timer(0.25, h.release).start()
    t0 = time.monotonic()
    with envfilelock.wait_policy(notify=seen.append):
        with envfilelock.hold("k", py):
            got_after = time.monotonic() - t0
    assert got_after >= 0.1  # 真的等了，没有立刻拒
    assert seen[0] == envfilelock.NOTIFY_WAITING and seen[-1] == "" and len(seen) >= 3


def test_gives_up_after_the_time_limit_with_one_sentence_and_a_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(envfilelock, "WAIT_TIMEOUT", 0.2)
    py = str(tmp_path / "py")
    h = Holder(py)
    try:
        with pytest.raises(envlease.EnvironmentBusy) as e, envfilelock.hold("k", py):
            raise AssertionError("不该进到这里")
        # 「没卡死」由「这里抛出来了」本身证明（等不满时限的实现会一直挂在 hold 里，不会走到下一行）
        assert (
            e.value.extra.get("timed_out") is True and str(e.value) == envfilelock.TIMEOUT_MESSAGE
        )
    finally:
        h.release()


def test_timeout_tells_the_ui_with_a_timeout_state_that_is_not_cleared_afterwards(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(envfilelock, "WAIT_TIMEOUT", 0.15)
    py = str(tmp_path / "py")
    h = Holder(py)
    seen: list[str] = []
    try:
        with pytest.raises(envlease.EnvironmentBusy), envfilelock.wait_policy(notify=seen.append):
            with envfilelock.hold("k", py):
                pass
    finally:
        h.release()
    assert (
        seen[-1] == envfilelock.NOTIFY_TIMEOUT and "" not in seen
    )  # 界面停在「没等到」那一句，不被「不再等」冲掉


def test_cancel_stops_the_wait_with_a_cancelled_code(tmp_path):
    py = str(tmp_path / "py")
    h = Holder(py)
    cancel = threading.Event()
    threading.Timer(0.15, cancel.set).start()
    try:
        with pytest.raises(envlease.EnvironmentBusy) as e, envfilelock.wait_policy(cancel=cancel):
            with envfilelock.hold("k", py):
                raise AssertionError("不该进到这里")
        assert e.value.code == envfilelock.CANCELLED_CODE
    finally:
        h.release()


def _no_sleep_and_count_tries(monkeypatch) -> list[int]:
    """不靠墙钟断言「立刻拒」：睡一下就算失败（`time.sleep` / `Event.wait` 都不许被调到），并数拿锁的尝试次数。"""
    tries: list[int] = []
    real = envfilelock._try_lock

    def counted(fd):
        tries.append(1)
        return real(fd)

    def no_sleep(*a, **k):
        raise AssertionError("不等的调用不该睡")

    monkeypatch.setattr(envfilelock, "_try_lock", counted)
    monkeypatch.setattr(envfilelock.time, "sleep", no_sleep)
    return tries


def test_wait_false_refuses_immediately(tmp_path, monkeypatch):
    py = str(tmp_path / "py")
    h = Holder(py)
    tries = _no_sleep_and_count_tries(monkeypatch)
    try:
        with pytest.raises(envlease.EnvironmentBusy), envfilelock.wait_policy(wait=False):
            with envfilelock.hold("k", py):
                pass
        assert tries == [1]  # 试了一次、没排队
    finally:
        h.release()


# --------------------------------------------------------------------------- 桌面的修复执行器
def _ctx(tmp_path, **kw) -> FixContext:
    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True)
    return FixContext(session_id="s1", project_root=proj, home=home, **kw)


def test_fix_installer_waits_then_installs_once_the_other_side_is_done(tmp_path, monkeypatch):
    py = str(tmp_path / "py")
    calls = []
    monkeypatch.setattr(deprepair, "_pip_install", lambda *a, **k: calls.append(a[1]) or (0, ""))
    h = Holder(py)
    shown: list[str] = []
    ctx = _ctx(tmp_path, cancel=threading.Event(), on_wait=shown.append)
    threading.Timer(0.2, h.release).start()
    res = executors.run_installer(ctx, py, ["colorcet"])
    assert res["ok"] is True and calls == ["colorcet"]
    assert envfilelock.NOTIFY_WAITING in shown and shown[-1] == ""


def test_fix_installer_times_out_without_running_pip(tmp_path, monkeypatch):
    monkeypatch.setattr(envfilelock, "WAIT_TIMEOUT", 0.15)
    py = str(tmp_path / "py")
    calls = []
    monkeypatch.setattr(deprepair, "_pip_install", lambda *a, **k: calls.append(a) or (0, ""))
    h = Holder(py)
    try:
        res = executors.run_installer(_ctx(tmp_path, cancel=threading.Event()), py, ["colorcet"])
    finally:
        h.release()
    assert (
        res["ok"] is False
        and res["code"] == "env_busy"
        and res["detail"] == envfilelock.TIMEOUT_MESSAGE
    )
    assert calls == []


def test_fix_installer_cancelled_while_waiting_reports_cancelled(tmp_path, monkeypatch):
    py = str(tmp_path / "py")
    calls = []
    monkeypatch.setattr(deprepair, "_pip_install", lambda *a, **k: calls.append(a) or (0, ""))
    h = Holder(py)
    cancel = threading.Event()
    threading.Timer(0.12, cancel.set).start()
    try:
        res = executors.run_installer(_ctx(tmp_path, cancel=cancel), py, ["colorcet"])
    finally:
        h.release()
    assert res["code"] == "cancelled" and calls == []


def test_fix_session_wires_the_wait_notice_into_session_activity(tmp_path):
    from tavotto.engine import fixsession

    fixsession.SESSIONS.reset_for_tests()
    s = fixsession.SESSIONS.start(
        scope="p",
        prep_session_id="x",
        script="a.py",
        project_root=tmp_path,
        host=True,
        ask=lambda s, card: {"answer": "no"},
        audit=fixsession.AuditLog(),
        ctx_kwargs={"home": tmp_path / "h"},
    )
    try:
        s.ctx.on_wait(envfilelock.NOTIFY_WAITING)
        assert s.activity["phase"] == "waiting"
        s.ctx.on_wait(envfilelock.NOTIFY_TIMEOUT)
        assert s.activity["phase"] == "wait_timeout"
        s.ctx.on_wait("")
        assert s.activity["phase"] == "running"
    finally:
        fixsession.SESSIONS.reset_for_tests()


def test_inner_policy_keeps_the_outer_wait_false(tmp_path, monkeypatch):
    """宿主外层说「不等」，里层执行器只补 cancel / notify，不能把「不等」冲回缺省的「等」。"""
    py = str(tmp_path / "py")
    h = Holder(py)
    tries = _no_sleep_and_count_tries(monkeypatch)
    seen: list[str] = []
    try:
        with pytest.raises(envlease.EnvironmentBusy), envfilelock.wait_policy(wait=False):
            with envfilelock.wait_policy(cancel=threading.Event(), notify=seen.append):
                with envfilelock.hold("k", py):
                    pass
        assert tries == [1] and seen == []  # 没排队、也没告诉界面「在等」
    finally:
        h.release()
