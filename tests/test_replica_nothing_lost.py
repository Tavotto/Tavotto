"""放回与崩溃恢复：覆盖、删除前一刻都重核；没保住的结果不删；每个失败都说得出来（ADR 0255 合车评审）。"""

# ruff: noqa: F811 — 共用 test_replica_putback 的夹具，参数名就是夹具名

from __future__ import annotations

import json
import os

import pytest

from tavotto.engine import pool, projectreplica as pr, replicaputback as rp, writejournal
from test_replica_putback import (  # noqa: F401 — proj / live 是夹具
    SCRIPT,
    _session,
    got,
    live,
    needs_worker,
    proj,
    put,
    run,
)


@pytest.fixture
def dead(monkeypatch):
    """把一份副本变成「上次崩溃留下的」，再启动一次。"""
    monkeypatch.setattr(pr.procalive, "pid_alive", lambda pid: False)

    def restart(replica):
        rp._ours.clear()
        rp._late.clear()
        rp._kept.clear()
        holder = replica.root.parent
        if holder.exists() and not holder.name.startswith("999999999"):
            left = holder.with_name("999999999-" + holder.name.partition("-")[2])
            holder.rename(left)
            replica.root = left / replica.root.name
        pr.sweep(rp.recover)
        return replica.root.parent

    return restart


def crashed(root, script, rows=(), *, native=False):
    """脚本写到一半 Tavotto 没了：没有放回过。"""
    replica = pr.create(root)
    rp.start(replica, relative_lands=True, native=native)
    script(replica.root)
    (replica.root.parent / writejournal.JOURNAL_FILE).write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    return replica


def refuse(monkeypatch, name, code=28):
    """往项目里放 `name` 一律失败（28 = 磁盘满）。回一个开关。"""
    real, on = rp._stage, [True]

    def stage(src, dst):
        if on[0] and dst.name == name:
            raise OSError(code, "refused")
        return real(src, dst)

    monkeypatch.setattr(rp, "_stage", stage)
    return on


# ---------------------------------------------------------------- 覆盖、删除前一刻重核


def test_an_edit_saved_while_the_replace_is_retried_is_kept(proj, monkeypatch):
    """Windows 上目标正被占用：等着重试的那一会儿，用户又存了一版。"""
    real, tries = os.replace, []

    def busy(src, dst):
        if os.path.basename(dst) == "old.csv":
            tries.append(1)
            if len(tries) == 1:
                put(proj, "old.csv", "USER, during the retry")
                exc = PermissionError(13, "in use")
                exc.winerror = 32
                raise exc
        return real(src, dst)

    monkeypatch.setattr(rp.os, "replace", busy)
    _, report = run(proj, lambda c: put(c, "old.csv", "S"))
    assert got(proj, "old.csv") == "USER, during the retry"
    assert got(proj, "old_script.csv") == "S"
    assert report.kept_aside == [("old.csv", "old_script.csv")]


def test_an_edit_saved_while_the_backup_is_made_is_not_deleted(proj, monkeypatch):
    real = rp._Backups.keep

    def keep(self, project, rel):
        real(self, project, rel)
        put(proj, rel, "USER, just now")

    monkeypatch.setattr(rp._Backups, "keep", keep)
    _, report = run(proj, lambda c: (c / "old.csv").unlink(), native=True)
    assert got(proj, "old.csv") == "USER, just now" and not report.removed


# ---------------------------------------------------------------- 一个失败不拖累其余，而且说得出来


@pytest.mark.parametrize("native", [False, True])
def test_a_check_that_fails_only_costs_that_file(proj, monkeypatch, native):
    real = rp._contained

    def contained(project, dst):
        if dst.parent.name == "locked":
            raise PermissionError(13, "no access")
        return real(project, dst)

    monkeypatch.setattr(rp, "_contained", contained)
    put(proj, "locked/gone.csv", "O")

    def script(c):
        put(c, "locked/file.csv", "S")
        put(c, "z.csv", "S")
        (c / "locked" / "gone.csv").unlink()

    _, report = run(proj, script, native=native)
    assert got(proj, "z.csv") == "S" and got(proj, "locked/gone.csv") == "O"
    assert report.locked == ["locked/file.csv"]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="要靠权限造出进不去的文件夹")
def test_a_folder_the_user_closed_off_does_not_stop_the_rest(proj):
    put(proj, "a/x.csv", "O")

    def script(c):
        put(c, "a/b/file.csv", "S")
        put(c, "z.csv", "S")

    try:
        _, report = run(proj, script, lambda p: os.chmod(p / "a", 0))
    finally:
        os.chmod(proj / "a", 0o700)
    assert got(proj, "z.csv") == "S"
    assert "a/b/file.csv" in [*report.locked, *report.failed]


def test_a_failure_before_anything_is_placed_still_names_the_files(proj, monkeypatch):
    def broken(project):
        raise OSError(5, "I/O error")

    monkeypatch.setattr(rp, "_project_lock", broken)
    replica, report = run(proj, lambda c: put(c, "new.csv", "S"))
    assert report.failed == ["new.csv"] and replica.unsaved


def test_failed_placements_reach_the_response(proj, monkeypatch):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    refuse(monkeypatch, "new.csv")
    w = _session(proj)
    pool._open_replica(w)
    put(w.replica.root, "new.csv", "S")
    pool.settle_replica(w, completed=True)
    assert pool.failed_writes_of_build(w) == ["new.csv"]


def test_a_failure_nobody_saw_is_told_with_the_next_figure(proj, monkeypatch):
    """停下脚本时没存进去的，当时没有回包可带：下一次出图时说。"""
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    refuse(monkeypatch, "new.csv")
    stopped = _session(proj)
    pool._open_replica(stopped)
    put(stopped.replica.root, "new.csv", "S")
    pool.release_replica(stopped)
    after = _session(proj)
    pool._open_replica(after)
    pool.settle_replica(after, completed=True)
    assert pool.failed_writes_of_build(after) == ["new.csv"]
    pool._begin_settling(after)
    pool.settle_replica(after, completed=True)
    assert pool.failed_writes_of_build(after) is None  # 只说一次


def test_a_second_attempt_that_succeeds_is_no_longer_reported(proj, monkeypatch):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    on = refuse(monkeypatch, "new.csv")
    w = _session(proj)
    pool._open_replica(w)
    put(w.replica.root, "new.csv", "S")
    pool.settle_replica(w, completed=True, final=False)
    assert pool.failed_writes_of_build(w) == ["new.csv"]
    on[0] = False
    pool.settle_replica(w, completed=True)
    assert pool.failed_writes_of_build(w) is None and got(proj, "new.csv") == "S"


# ---------------------------------------------------------------- 没保住就不删


def test_results_that_cannot_be_recovered_are_kept_for_next_time(proj, monkeypatch, dead):
    on = refuse(monkeypatch, "expensive.csv")

    def script(c):
        put(c, "expensive.csv", "S")
        put(c, "fine.csv", "S")

    rows = [["w", "expensive.csv", True], ["w", "fine.csv", True]]
    replica = crashed(proj, script, rows)
    holder = dead(replica)
    assert got(proj, "fine.csv") == "S" and not (proj / "expensive.csv").exists()
    assert got(replica.root, "expensive.csv") == "S"
    # 只留没保住的，不占一整份项目的地方
    assert [p.name for p in replica.root.rglob("*") if p.is_file()] == ["expensive.csv"]
    (proj / "fine.csv").unlink()  # 已经放回的，用户后来删了，不许又冒出来
    on[0] = False
    dead(replica)
    assert got(proj, "expensive.csv") == "S" and not holder.exists()
    assert not (proj / "fine.csv").exists()


@pytest.mark.parametrize("native", [False, True])
def test_a_recovery_that_breaks_keeps_everything(proj, monkeypatch, dead, native):
    def broken(root):
        raise OSError(5, "I/O error")

    replica = crashed(proj, lambda c: put(c, "a.csv", "S"), [["w", "a.csv", True]], native=native)
    with monkeypatch.context() as m:
        m.setattr(rp, "_walk", broken)
        dead(replica)
    assert got(replica.root, "a.csv") == "S"
    assert not dead(replica).exists() and got(proj, "a.csv") == "S"


def test_a_project_on_an_unplugged_drive_keeps_its_results(proj, dead):
    replica = crashed(proj, lambda c: put(c, "a.csv", "S"), [["w", "a.csv", True]])
    away = proj.with_name("unplugged")
    proj.rename(away)
    dead(replica)
    assert not proj.exists() and got(replica.root, "a.csv") == "S"
    away.rename(proj)
    dead(replica)
    assert got(proj, "a.csv") == "S"


def test_a_file_the_user_made_meanwhile_does_not_cost_the_scripts(proj, dead):
    """崩溃后用户自己也建了同名的文件：两份都要在。"""
    replica = crashed(proj, lambda c: put(c, "a.csv", "S"), [["w", "a.csv", True]])
    put(proj, "a.csv", "USER")
    dead(replica)
    assert got(proj, "a.csv") == "USER" and got(proj, "a_script.csv") == "S"


def test_a_failed_result_survives_the_session_and_is_placed_next_time(proj, monkeypatch, dead):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    on = refuse(monkeypatch, "new.csv")
    w = _session(proj)
    pool._open_replica(w)
    put(w.replica.root, "new.csv", "S")
    pool.settle_replica(w, completed=True)
    pool.release_replica(w)
    other = pr.create(proj)  # 下一次运行不许拿它当底子：同步会把没保住的清掉
    assert other.root != w.replica.root and got(w.replica.root, "new.csv") == "S"
    on[0] = False
    dead(w.replica)
    assert got(proj, "new.csv") == "S"


def test_a_later_run_replaces_the_unsaved_result(proj, monkeypatch, dead):
    """没存进去的那次之后又跑成了：旧的那份不许再冒出来。"""
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    on = refuse(monkeypatch, "new.csv")
    w = _session(proj)
    pool._open_replica(w)
    put(w.replica.root, "new.csv", "OLD")
    pool.settle_replica(w, completed=True)
    pool.release_replica(w)
    on[0] = False
    run(proj, lambda c: put(c, "new.csv", "NEW"))
    dead(w.replica)
    assert got(proj, "new.csv") == "NEW" and not (proj / "new_script.csv").exists()


def test_kept_copies_have_a_limit(proj, monkeypatch, dead):
    monkeypatch.setattr(pr, "KEEP_UNSAVED", 2)
    refuse(monkeypatch, "a.csv")
    copies = [
        crashed(proj, lambda c, i=i: put(c, "a.csv", str(i)), [["w", "a.csv", True]])
        for i in range(4)
    ]
    for replica in copies:
        dead(replica)
    assert [got(r.root, "a.csv") for r in copies] == [None, None, "2", "3"]


# ---------------------------------------------------------------- 不知道有没有人在用，就当有


def test_a_copy_whose_process_was_never_noted_is_not_removed(proj, dead):
    """进程刚起、还没记下号 Tavotto 就没了：不知道有没有人在用，不删。"""
    replica = crashed(proj, lambda c: put(c, "a.csv", "S"), [["w", "a.csv", True]])
    replica.expect_child()
    assert dead(replica).exists()
    child = replica.root.parent / pr.CHILD_FILE
    os.utime(child, (1, 1))  # 过了很久
    assert not dead(replica).exists() and got(proj, "a.csv") == "S"


@needs_worker
def test_a_process_that_cannot_be_noted_is_stopped(proj, live, monkeypatch):
    put(proj, "run.py", SCRIPT)
    pids = []

    def full(self, pid):
        pids.append(pid)
        raise OSError(28, "disk full")

    monkeypatch.setattr(pr.Replica, "note_child", full)
    with pytest.raises(pool.WorkerError) as caught:
        live()
    assert caught.value.code == "spawn_failed"
    assert pids and pr.procalive.pid_alive(pids[0]) is False


@needs_worker
def test_the_copy_is_marked_as_used_before_the_process_starts(proj, live, monkeypatch):
    """从起进程到记下进程号之间崩掉：标记已经在了。"""
    put(proj, "run.py", SCRIPT)
    seen, real = [], pr.Replica.note_child

    def note(self, pid):
        seen.append((self.root.parent / pr.CHILD_FILE).read_text(encoding="ascii"))
        real(self, pid)

    monkeypatch.setattr(pr.Replica, "note_child", note)
    w = live()
    assert seen == [pr.CHILD_UNKNOWN]
    child = w.replica.root.parent / pr.CHILD_FILE
    assert child.read_text(encoding="ascii") == str(w.child_pid)
    assert w.shutdown() and not child.exists()  # 这个号以后会被别的程序用到


# ---------------------------------------------------------------- 旧的不盖新的


def test_an_old_run_recovered_late_does_not_replace_a_newer_result(proj, dead):
    """崩溃遗留的脚本最后才结束，期间新的一次运行已经放好了同一个文件。"""
    old = pr.create(proj)
    rp.start(old, relative_lands=True, native=True)
    put(old.root, "a.csv", "OLD")
    put(old.root, "old.csv", "OLD")
    rp._remember(  # 放到一半崩掉的
        old.root.parent,
        True,
        {"a.csv": None, "old.csv": old.synced["old.csv"][0]},
        only=False,
        told=False,
    )

    def script(c):
        put(c, "a.csv", "NEW")
        put(c, "old.csv", "NEW")

    run(proj, script)
    assert not rp.recover(old.root.parent).keep  # 同一个进程里：我们自己放的不算「没动过」
    assert got(proj, "a.csv") == got(proj, "old.csv") == "NEW"
    assert got(proj, "a_script.csv") == got(proj, "old_script.csv") == "OLD"


def test_no_room_to_restore_leaves_the_results_in_the_copy(proj, monkeypatch):
    replica = pr.create(proj)
    put(replica.root, "new.csv", "S")
    monkeypatch.setattr(pr, "FREE_MARGIN", 2**80)
    with pytest.raises(pr.ReplicaUnavailable):
        pr.restore(replica)
    assert got(replica.root, "new.csv") == "S"


@pytest.mark.skipif(os.name == "nt", reason="建链接要权限")
@pytest.mark.parametrize("native", [False, True])
def test_a_link_the_script_made_is_named_and_not_kept(proj, native):
    """链接不会放回：说一声；它不是「下次再试」，不为它留着副本。"""
    replica, report = run(proj, lambda c: (c / "latest.csv").symlink_to("old.csv"), native=native)
    assert report.failed == ["latest.csv"] and not (proj / "latest.csv").exists()
    assert not replica.unsaved and not replica.unsure


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="要靠权限造出列不出的文件夹")
def test_a_folder_that_cannot_be_listed_keeps_the_copy(proj, monkeypatch, dead):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    w = _session(proj)
    pool._open_replica(w)
    put(w.replica.root, "out/deep.csv", "S")
    out = w.replica.root / "out"
    out.chmod(0)
    try:
        pool.settle_replica(w, completed=True)
        assert pool.failed_writes_of_build(w) == ["out"]
        pool.release_replica(w)
    finally:
        out.chmod(0o700)
    (w.replica.root.parent / writejournal.JOURNAL_FILE).write_text(
        json.dumps(["w", os.path.join("out", "deep.csv"), True]) + "\n", encoding="utf-8"
    )
    dead(w.replica)
    assert got(proj, "out/deep.csv") == "S"
