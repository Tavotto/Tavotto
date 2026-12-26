"""用户自己的 Python 直接运行时也在项目副本里跑（ADR 0255 第三期之二）：结果照旧作用到项目，用户的改动不丢。"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

from support import desktopkit, nativekit
from tavotto.engine import (
    declaredinputs,
    desktopproc,
    execspec,
    nativesession,
    pool,
    projectreplica as pr,
    replicaputback as rp,
    runenv,
)

pytestmark = nativekit.needs_user_python

BODY = """\
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
fig, ax = plt.subplots()
ax.plot([1, 2])
fig.savefig(os.path.join(HERE, "fig.png"))
"""


@pytest.fixture(autouse=True)
def _on(monkeypatch, tmp_path):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(pr, "_idle", [])
    monkeypatch.setattr(pr, "_swept", True)
    monkeypatch.setattr(rp, "_ours", {})
    monkeypatch.setattr(rp, "_kept", {})
    monkeypatch.setattr(rp, "_late", {})


def start(tmp_path, extra, **kw):
    launch = desktopkit.launch_for(tmp_path, desktopkit.FIGURE_HEADER + BODY + extra, **kw)
    return Path(launch.spec.project_root), lambda: desktopproc.start(launch)


def test_results_reach_the_project_before_editing_starts(tmp_path):
    root, go = start(
        tmp_path,
        "open(os.path.join(HERE, 'r.csv'), 'w').write('new')\n"
        "os.remove(os.path.join(HERE, 'stale.txt'))\n"
        "print('ran in', HERE)\n",
    )
    (root / "r.csv").write_text("old", encoding="utf-8")
    (root / "stale.txt").write_text("x", encoding="utf-8")
    session = go()
    try:
        nativekit.wait_state(session, [nativesession.BARRIER])
        copy = session.replica.root
        assert copy != root and copy.exists()
        assert (root / "fig.png").read_bytes()[:4] == b"\x89PNG"
        assert (root / "r.csv").read_text(encoding="utf-8") == "new"
        assert not (root / "stale.txt").exists()
        assert pool.kept_aside_of_build(session) is None
        resp = session.ensure_built()
        assert "fig" in resp["stems"]
        # 副本路径一处都不外露
        shown = json.dumps([resp, session.public_state(), session.figure_facts], default=str)
        assert session.replica.token not in shown
        assert session.spec.project_root == str(root)
        desktopkit.finish(session)
        assert session.replica.token not in desktopkit.tail(session)
        assert str(root) in desktopkit.tail(session)
        assert session.replica.done
    finally:
        if not session.owned.finished:
            session.cancel_owned()


@pytest.mark.parametrize("seen", [True, False], ids=["seen-in-the-source", "not-seen"])
def test_results_written_above_the_project_reach_the_user(tmp_path, seen):
    up = "os.path.dirname(HERE)" if seen else "getattr(os.path, 'dir' + 'name')(HERE)"
    root, go = start(tmp_path, f"open(os.path.join({up}, 'above.csv'), 'w').write('S')\n")
    session = go()
    try:
        nativekit.wait_state(session, [nativesession.BARRIER])
        assert (session.replica is None) is seen
        desktopkit.finish(session)
        assert (root.parent / "above.csv").read_text(encoding="utf-8") == "S"
    finally:
        if not session.owned.finished:
            session.cancel_owned()


def test_the_users_own_edit_is_kept(tmp_path):
    root, go = start(
        tmp_path,
        "import time\n"
        "open(os.path.join(HERE, 'r.csv'), 'w').write('script')\n"
        "open(sys.argv[1], 'w').write('ready')\n"
        "while os.path.exists(sys.argv[1]): time.sleep(0.05)\n",
        argv=(str(tmp_path / "outside-flag"),),
    )
    (root / "r.csv").write_text("old", encoding="utf-8")
    session = go()
    try:
        flag = tmp_path / "outside-flag"
        desktopkit.wait_until(flag.exists)
        (root / "r.csv").write_text("the user", encoding="utf-8")
        flag.unlink()
        nativekit.wait_state(session, [nativesession.BARRIER])
        want = [{"file": "r.csv", "saved_as": "r_script.csv"}]
        assert pool.kept_aside_of_build(session) == want
        assert (root / "r.csv").read_text(encoding="utf-8") == "the user"
        assert (root / "r_script.csv").read_text(encoding="utf-8") == "script"
        desktopkit.finish(session)
        assert pool.kept_aside_of_build(session) == want  # 进程退出时不重复提醒
    finally:
        if not session.owned.finished:
            session.cancel_owned()


def test_cancelling_keeps_new_results_and_old_files(tmp_path):
    flag = tmp_path / "flag"
    root, go = start(
        tmp_path,
        "import time\n"
        "open(os.path.join(HERE, 'part.csv'), 'w').write('new')\n"
        "open(os.path.join(HERE, 'r.csv'), 'w').write('half')\n"
        "open(sys.argv[1], 'w').write('ready')\n"
        "time.sleep(600)\n",
        argv=(str(flag),),
    )
    (root / "r.csv").write_text("old", encoding="utf-8")
    session = go()
    desktopkit.wait_until(flag.exists)
    session.cancel_owned()
    assert (root / "part.csv").read_text(encoding="utf-8") == "new"
    assert (root / "r.csv").read_text(encoding="utf-8") == "old"


def test_a_project_path_given_as_an_argument_follows_the_copy(tmp_path):
    """写死的项目绝对路径要是还指向原项目，就绕过副本直接覆盖了用户的文件。"""
    a, b = tmp_path / "proj" / "a.csv", tmp_path / "proj" / "b.csv"
    outside = tmp_path / "elsewhere.csv"
    launch = desktopkit.launch_for(
        tmp_path, "pass\n", argv=(str(a), f"--out={b}", str(outside), "x=1")
    )
    replica = pr.create(launch.spec.project_root)
    run = replica.execution_spec(launch.spec)
    assert run.argv == (
        str(replica.root / "a.csv"),
        f"--out={replica.root / 'b.csv'}",
        str(outside),
        "x=1",
    )
    assert run.cwd == launch.spec.cwd  # 工作目录在项目外：原样
    assert launch.spec.argv[0] == str(a)


def test_a_script_named_relative_to_an_outside_folder_runs_from_the_copy(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "fig.py").write_text("pass\n", encoding="utf-8")
    outside = tmp_path / "cwd"
    outside.mkdir()
    spec = execspec.desktop_native_spec(
        str(root / "fig.py"), interpreter=sys.executable, cwd=str(outside), project_root=str(root)
    )
    spec = dataclasses.replace(spec, raw_target=os.path.join("..", "p", "fig.py"))
    replica = pr.create(root)
    assert replica.execution_spec(spec).raw_target == str(replica.root / "fig.py")


@pytest.mark.parametrize("how", ["written_in", "environment"])
def test_a_project_path_is_recorded_as_it_was_read(tmp_path, monkeypatch, how):
    """复制之后用户又改了数据：环境变量里的路径换到副本；写死的读此刻的原文件。记下的都是读到的那份，证据不冒充。"""
    data, seen = tmp_path / "proj" / "data.csv", tmp_path / "seen.txt"
    where = repr(str(data)) if how == "written_in" else "os.environ['MY_DATA']"
    launch = desktopkit.launch_for(
        tmp_path,
        desktopkit.FIGURE_HEADER + BODY + f"open({str(seen)!r}, 'w').write(open({where}).read())\n",
    )
    root = Path(launch.spec.project_root)
    launch = dataclasses.replace(launch, spec=dataclasses.replace(launch.spec, cwd=str(root)))
    data.write_text("old", encoding="utf-8")
    declaredinputs.declare(
        root,
        script=launch.spec.target,
        cwd_mode=execspec.CWD_PROJECT,
        files=["data.csv"],
        expected_revision=declaredinputs.state(root)["revision"],
    )
    if how == "environment":
        runenv.write(root, {"set": {"MY_DATA": str(data)}, "path_prepend": [], "dll_dirs": []})
    real = pr.create

    def create(*args, **kw):
        copy = real(*args, **kw)
        data.write_text("edited", encoding="utf-8")
        return copy

    monkeypatch.setattr(pr, "create", create)
    session = desktopproc.start(launch)
    try:
        nativekit.wait_state(session, [nativesession.BARRIER])
        read = "edited" if how == "written_in" else "old"
        assert seen.read_text(encoding="utf-8") == read
        rows = {f["path"]: f["sha256"] for f in session.observed_inputs["files"]}
        assert rows["data.csv"] == hashlib.sha256(read.encode()).hexdigest()
        kept = session.captured_inputs_for_receipt(script=launch.spec.target)
        assert (kept is not None) is (how == "environment")
    finally:
        if not session.owned.finished:
            session.cancel_owned()


@pytest.mark.parametrize("change", ["open(P, 'w').write('new')", "os.replace(Q, P)"])
def test_a_hard_coded_file_the_script_just_changed_is_read_as_changed(tmp_path, change):
    data = tmp_path / "proj" / "data.csv"
    root, go = start(
        tmp_path,
        f"P = {str(data)!r}\nQ = {str(tmp_path / 'q')!r}\nopen(Q, 'w').write('new')\n"
        f"{change}\nassert open(P).read() == 'new'\nprint('all good')\n",
    )
    data.write_text("old", encoding="utf-8")
    session = go()
    try:
        nativekit.wait_state(session, [nativesession.BARRIER])
        desktopkit.finish(session)
        assert "all good" in desktopkit.tail(session)
    finally:
        if not session.owned.finished:
            session.cancel_owned()


def test_a_copy_whose_script_still_runs_is_not_swept(tmp_path, monkeypatch):
    """Tavotto 崩了，用户的脚本还在里面跑：等它结束再救结果、再删。"""
    root = tmp_path / "p"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    replica = pr.create(root)
    rp.start(replica, relative_lands=True, native=True)
    replica.note_child(4242)
    (replica.root / "late.csv").write_text("hours of work", encoding="utf-8")
    (root / "a.txt").unlink()  # 之后用户自己删的，不许又冒出来
    dead = replica.root.parent.with_name("999999999-dead")
    replica.root.parent.rename(dead)
    alive = {4242}
    monkeypatch.setattr(pr.procalive, "pid_alive", lambda pid: pid in alive)
    assert pr.sweep(rp.recover) == 0 and dead.exists()
    alive.clear()
    assert pr.sweep(rp.recover) == 1
    assert (root / "late.csv").read_text(encoding="utf-8") == "hours of work"
    assert not (root / "a.txt").exists()


@pytest.mark.parametrize("half_way", [False, True], ids=["settled", "power_cut"])
def test_what_is_written_after_script_end_survives_a_crash(tmp_path, monkeypatch, half_way):
    """脚本主体结束时已放回一次，进程还活着、`atexit` 又写了新结果，这时 Tavotto 崩了。"""
    root = tmp_path / "p"
    root.mkdir()
    replica = pr.create(root)
    rp.start(replica, relative_lands=True, native=True)
    (replica.root / "main.csv").write_text("main", encoding="utf-8")
    if half_way:
        real = rp._place
        monkeypatch.setattr(rp, "_place", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            rp.put_back(replica, completed=True, final=False)
        monkeypatch.setattr(rp, "_place", real)
    else:
        rp.put_back(replica, completed=True, final=False)
        (root / "main.csv").unlink()  # 用户看过后删了，不许又冒出来
    (replica.root / "atexit.csv").write_text("late", encoding="utf-8")
    rp.recover(replica.root.parent)
    assert (root / "atexit.csv").read_text(encoding="utf-8") == "late"
    assert (root / "main.csv").exists() is half_way


def test_a_failed_pid_note_still_reaps_the_child_and_frees_the_environment(tmp_path, monkeypatch):
    """记子进程号时盘满：起来的进程要收掉，解释器的占用与启动占位都要放。"""
    seen = {}

    def full(self, pid):
        seen["pid"] = pid
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(pr.Replica, "note_child", full)
    released = []
    real = desktopproc.envlease.release_native
    monkeypatch.setattr(
        desktopproc.envlease,
        "release_native",
        lambda *a, **k: (released.append(a), real(*a, **k))[1],
    )
    _, go = start(tmp_path, "import time\ntime.sleep(600)\n")
    with pytest.raises(OSError):
        go()
    desktopkit.wait_until(lambda: released)
    desktopkit.wait_until(lambda: pr.procalive.pid_alive(seen["pid"]) is False)


def test_a_script_whose_process_cannot_be_noted_is_stopped(tmp_path, monkeypatch):
    """进程号写不下（盘满）：停掉它，不让一个谁也不知道的进程在副本里写。"""
    pids = []

    def full(self, pid):
        marker = self.root.parent / pr.CHILD_FILE
        pids.append((pid, marker.read_text(encoding="ascii")))
        raise OSError(28, "disk full")

    monkeypatch.setattr(pr.Replica, "note_child", full)
    _, go = start(tmp_path, "import time\ntime.sleep(60)\n")
    with pytest.raises(OSError):
        go()
    ((pid, marker),) = pids
    assert marker == pr.CHILD_UNKNOWN  # 起进程之前就标上了
    deadline = time.monotonic() + 20
    while pr.procalive.pid_alive(pid) is not False and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pr.procalive.pid_alive(pid) is False


def test_results_lost_after_the_last_figure_are_told_with_the_next_one(tmp_path, monkeypatch):
    """`atexit` 里写的没放成：那时已经没有出图回包了。"""
    root, go = start(
        tmp_path,
        "import atexit\n"
        "atexit.register(lambda: open(os.path.join(HERE, 'late.csv'), 'w').write('1'))\n",
    )
    real = rp._stage

    def stage(src, dst):
        if dst.name == "late.csv":
            raise OSError(28, "disk full")
        return real(src, dst)

    monkeypatch.setattr(rp, "_stage", stage)
    session = go()
    nativekit.wait_state(session, [nativesession.BARRIER])
    assert pool.failed_writes_of_build(session) is None
    desktopkit.finish(session)
    deadline = time.monotonic() + 20
    while not session.replica.done and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (session.replica.root / "late.csv").read_text(encoding="utf-8") == "1"
    assert rp.take_late(session.replica.project) == ["late.csv"]
