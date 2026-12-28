"""把副本里的结果放回原项目（ADR 0255 第三期）：用户的改动从不覆盖，今天不落盘的也不落。"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    atomicio,
    execspec,
    figcapture,
    pool,
    projectreplica as pr,
    replicaputback as rp,
    workerd_client,
    writejournal,
    writetripwire,
)
from test_worker_overlay import WORKER_PY, needs_worker


def put(root, rel, text):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, encoding="utf-8")


def got(root, rel):
    return (root / rel).read_text(encoding="utf-8") if (root / rel).exists() else None


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(pr, "_idle", [])
    monkeypatch.setattr(pr, "_swept", True)
    monkeypatch.setattr(rp, "_ours", {})
    monkeypatch.setattr(rp, "_kept", {})
    monkeypatch.setattr(rp, "_late", {})
    root = tmp_path / "proj"
    root.mkdir()
    put(root, "old.csv", "O")
    put(root, "data.csv", "D")
    put(root, "run.py", "# script")
    return root


def run(root, script, user=lambda p: None, *, native=False, completed=True, allowed=None, rows=()):
    """备副本 → 「脚本」改副本 → 「用户」改原项目 → 放回。"""
    replica = pr.create(root)
    rp.start(replica, relative_lands=True, native=native, allowed=allowed)
    script(replica.root)
    if rows:
        (replica.holder / writejournal.JOURNAL_FILE).write_text(
            "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
        )
    user(root)
    return replica, rp.put_back(replica, completed=completed, allowed=allowed)


def test_new_and_rewritten_files_go_back_with_a_backup(proj, tmp_path):
    def script(c):
        put(c, "out/new.csv", "S")
        put(c, "old.csv", "S")
        (c / "empty").mkdir()

    _, report = run(proj, script)
    assert sorted(report.written) == ["old.csv", "out/new.csv"]
    assert got(proj, "out/new.csv") == got(proj, "old.csv") == "S"
    assert (proj / "empty").is_dir()
    kept = list((tmp_path / "data" / rp.BACKUP_DIRNAME).rglob("old.csv"))
    assert [k.read_text(encoding="utf-8") for k in kept] == ["O"]
    assert not list(proj.rglob("*.tmp"))


@pytest.mark.parametrize(
    "user, mine",
    [
        (lambda p: put(p, "old.csv", "USER"), "USER"),
        (lambda p: (p / "old.csv").unlink(), None),
    ],
    ids=["edited", "deleted"],
)
def test_what_the_user_changed_meanwhile_is_never_overwritten(proj, user, mine):
    _, report = run(proj, lambda c: put(c, "old.csv", "SCRIPT"), user)
    assert got(proj, "old.csv") == mine
    assert got(proj, "old_script.csv") == "SCRIPT"
    assert report.kept_aside == [("old.csv", "old_script.csv")]


def test_both_created_the_same_new_name(proj):
    put(proj, "n_script.csv", "someone else's")
    _, report = run(proj, lambda c: put(c, "n.csv", "S"), lambda p: put(p, "n.csv", "USER"))
    assert got(proj, "n.csv") == "USER"
    assert got(proj, "n_script.csv") == "someone else's"
    assert got(proj, "n_script2.csv") == "S"
    assert report.kept_aside == [("n.csv", "n_script2.csv")]


def test_same_content_on_both_sides_is_not_a_conflict(proj):
    _, report = run(proj, lambda c: put(c, "old.csv", "XX"), lambda p: put(p, "old.csv", "XX"))
    assert report.kept_aside == []
    assert not (proj / "old_script.csv").exists()


@pytest.mark.parametrize("fresh", [True, False], ids=["just_saved", "older"])
def test_a_same_size_edit_with_the_old_timestamp_is_still_the_users(proj, monkeypatch, fresh):
    """保留时间的复制、同步工具：大小与修改时间都和原来一样，内容却是用户的。"""
    if not fresh:
        monkeypatch.setattr(pr, "FRESH_NS", 0)
    before = (proj / "old.csv").stat()

    def user(p):
        time.sleep(0.05)
        put(p, "old.csv", "U")
        os.utime(p / "old.csv", ns=(before.st_atime_ns, before.st_mtime_ns))

    _, report = run(proj, lambda c: put(c, "old.csv", "S"), user)
    assert got(proj, "old.csv") == "U" and got(proj, "old_script.csv") == "S"
    assert report.kept_aside == [("old.csv", "old_script.csv")]


def test_user_edits_to_untouched_files_and_scripts_stay(proj):
    def user(p):
        put(p, "data.csv", "USER")
        put(p, "run.py", "# mine")

    _, report = run(proj, lambda c: put(c, "run.py", "# rewritten by itself"), user)
    assert (got(proj, "data.csv"), got(proj, "run.py")) == ("USER", "# mine")
    assert report == rp.Report()


def test_an_unfinished_run_only_adds_new_files(proj):
    def script(c):
        put(c, "old.csv", "half")
        put(c, "part1.csv", "S")

    _, report = run(proj, script, completed=False)
    assert (got(proj, "old.csv"), got(proj, "part1.csv")) == ("O", "S")
    assert report.written == ["part1.csv"]


def test_what_would_not_land_today_stays_in_the_copy(proj):
    def script(c):
        put(c, "fig.png", "picture")
        put(c, "caption.txt", "write_text")
        put(c, "final.csv", "tmp then rename")
        (c / "data.csv").rename(c / "moved.csv")

    rows = [
        ["w", "fig.png", False],
        ["w", "caption.txt", False],
        ["w", "final.tmp", True],
        ["r", "final.tmp", "final.csv"],
        ["r", "data.csv", "moved.csv"],
    ]
    _, report = run(proj, script, rows=rows)
    assert report.written == ["final.csv"]
    assert got(proj, "data.csv") == "D"  # 删除与改名也不落
    assert not (proj / "moved.csv").exists()


def test_a_file_first_caught_then_reopened_for_writing_still_does_not_land(proj):
    """今天 `Path.write_text` 进覆盖层，同一路径后来的 `open('w')` 也接着进覆盖层；改名带着走。"""
    rows = [["w", "old.csv", False, True], ["w", "old.csv", True, False]]
    rows += [["w", "a", False, True], ["r", "a", "b"], ["w", "b", True, False]]

    def script(c):
        put(c, "old.csv", "S")
        put(c, "b", "S")

    _, report = run(proj, script, rows=rows)
    assert report.written == [] and got(proj, "old.csv") == "O" and got(proj, "b") is None


def test_native_runs_delete_and_rename_but_keep_a_backup(proj, tmp_path):
    def script(c):
        put(c, "fig.png", "picture")
        (c / "old.csv").unlink()
        (c / "data.csv").rename(c / "moved.csv")

    _, report = run(proj, script, native=True)
    assert not (proj / "old.csv").exists() and not (proj / "data.csv").exists()
    assert (got(proj, "fig.png"), got(proj, "moved.csv")) == ("picture", "D")
    assert sorted(report.removed) == ["data.csv", "old.csv"]
    names = {p.name for p in (tmp_path / "data" / rp.BACKUP_DIRNAME).rglob("*.csv")}
    assert names == {"old.csv", "data.csv"}


def test_native_never_deletes_what_the_user_edited(proj):
    run(
        proj,
        lambda c: (c / "old.csv").unlink(),
        lambda p: put(p, "old.csv", "USER"),
        native=True,
    )
    assert got(proj, "old.csv") == "USER"


def test_only_authorised_folders_are_written(proj):
    def script(c):
        put(c, "ok/a.csv", "S")
        put(c, "no/b.csv", "S")

    _, report = run(proj, script, allowed=[str(proj / "ok")])
    assert report.written == ["ok/a.csv"]
    _, report = run(proj, lambda c: put(c, "c.csv", "S"), allowed=())
    assert report.written == [] and not (proj / "c.csv").exists()


@pytest.mark.parametrize("half_way", [True, False], ids=["pending_list", "journal_only"])
@pytest.mark.parametrize("folders", [["ok"], []], ids=["one_folder", "nothing"])
def test_recovery_after_a_crash_keeps_the_same_write_scope(proj, monkeypatch, half_way, folders):
    """崩溃后恢复守的是那次运行自己的授权范围；一个都没授权 = 一个都不放。"""
    allowed = [str(proj / f) for f in folders]
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False, allowed=allowed)
    names = ["ok/a.csv", "no/b.csv"]
    for name in names:
        put(replica.root, name, "S")
    (replica.holder / writejournal.JOURNAL_FILE).write_text(
        "".join(json.dumps(["w", n.replace("/", os.sep), True]) + "\n" for n in names),
        encoding="utf-8",
    )
    if half_way:
        real = rp._place
        monkeypatch.setattr(rp, "_place", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            rp.put_back(replica, completed=True, allowed=allowed)
        monkeypatch.setattr(rp, "_place", real)
    rp.recover(replica.holder)
    assert (got(proj, "ok/a.csv") == "S") is bool(folders)
    assert got(proj, "no/b.csv") is None


def test_two_runs_in_a_row_are_not_the_users_edits(proj):
    first, second = pr.create(proj), pr.create(proj)
    for replica, text in ((first, "1"), (second, "22")):
        rp.start(replica, relative_lands=True, native=False)
        put(replica.root, "old.csv", text)
        put(replica.root, "new.csv", text)
    assert rp.put_back(first, completed=True).kept_aside == []
    assert rp.put_back(second, completed=True).kept_aside == []
    assert got(proj, "old.csv") == got(proj, "new.csv") == "22"


def test_running_again_in_the_same_process_puts_back_again(proj):
    replica, _ = run(proj, lambda c: put(c, "new.csv", "1"))
    assert rp.put_back(replica, completed=True).written == []
    put(replica.root, "new.csv", "22")
    assert rp.put_back(replica, completed=True).written == ["new.csv"]
    assert replica.is_current()


def test_an_edit_during_the_last_check_wins(proj, monkeypatch):
    real = rp._stage

    def stage(src, dst):
        tmp = real(src, dst)
        if dst.name == "old.csv":
            put(proj, "old.csv", "USER, just now")
        return tmp

    monkeypatch.setattr(rp, "_stage", stage)
    _, report = run(proj, lambda c: put(c, "old.csv", "S"))
    assert got(proj, "old.csv") == "USER, just now"
    assert report.kept_aside == [("old.csv", "old_script.csv")]


def test_a_file_in_use_is_reported_and_the_rest_still_goes_back(proj, monkeypatch):
    real = os.replace

    def busy(src, dst):
        if os.path.basename(dst) == "old.csv":
            raise PermissionError(13, "in use")
        real(src, dst)

    monkeypatch.setattr(rp.os, "replace", busy)

    def script(c):
        put(c, "old.csv", "S")
        put(c, "z.csv", "S")

    _, report = run(proj, script)
    assert report.locked == ["old.csv"] and got(proj, "old.csv") == "O"
    assert got(proj, "z.csv") == "S"
    assert not list(proj.rglob("*.tmp"))


@pytest.mark.parametrize("stop_after", [0, 1, 2])
def test_a_crash_half_way_is_finished_next_time(proj, monkeypatch, stop_after):
    """放到第几个断电都一样：下次启动接着放完，途中用户改过的仍不动。"""
    real, calls = rp._place, []

    class PowerCut(BaseException):
        pass

    def place(*a):
        if len(calls) == stop_after:
            raise PowerCut
        calls.append(a[2])
        return real(*a)

    def script(c):
        for name in ("a.csv", "b.csv", "old.csv"):
            put(c, name, "SCRIPT")

    monkeypatch.setattr(rp, "_place", place)
    with pytest.raises(PowerCut):
        run(proj, script)
    monkeypatch.setattr(rp, "_place", real)
    monkeypatch.setattr(rp, "_ours", {})  # 新进程
    put(proj, "b.csv", "USER")
    holder = next(pr.base_dir().iterdir())
    dead = holder.with_name("999999999-dead")
    holder.rename(dead)
    monkeypatch.setattr(pr.procalive, "pid_alive", lambda pid: False)
    assert pr.sweep(rp.recover) == 1
    assert (got(proj, "a.csv"), got(proj, "old.csv")) == ("SCRIPT", "SCRIPT")
    assert got(proj, "b.csv") == "USER"
    assert not dead.exists()


def test_a_finished_run_does_not_bring_back_what_the_user_deleted_later(proj):
    replica, _ = run(proj, lambda c: put(c, "a.csv", "S"), rows=[["w", "a.csv", True]])
    (proj / "a.csv").unlink()
    assert rp.recover(replica.holder) is None
    assert not (proj / "a.csv").exists()


def test_killed_mid_run_recovers_only_new_files(proj):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    put(replica.root, "a.csv", "S")
    put(replica.root, "old.csv", "half")
    put(replica.root, "fig.png", "S")
    rows = [["w", "a.csv", True], ["w", "old.csv", True], ["w", "fig.png", False]]
    (replica.holder / writejournal.JOURNAL_FILE).write_text(
        "".join(json.dumps(r) + "\n" for r in rows) + '["w", "tru', encoding="utf-8"
    )
    assert rp.recover(replica.holder).written == ["a.csv"]
    assert got(proj, "old.csv") == "O" and not (proj / "fig.png").exists()


def test_a_deleted_project_is_not_recreated(proj):
    _, report = run(proj, lambda c: put(c, "a.csv", "S"), shutil.rmtree)
    assert report == rp.Report(failed=["a.csv"]) and not proj.exists()


def test_old_backups_are_pruned(proj, tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "KEEP_BACKUPS", 2)
    for text in ("1", "22", "333", "4444"):
        run(proj, lambda c, t=text: put(c, "old.csv", t))
    (root,) = (tmp_path / "data" / rp.BACKUP_DIRNAME).iterdir()
    assert sorted(got(d, "old.csv") for d in root.iterdir()) == ["22", "333"]


def _beside(replica, name, text):
    """脚本经 `__file__` 的上一级写文件：在副本里写到了副本旁边。"""
    path = replica.root.parent / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_files_written_beside_the_copy_land_beside_the_project(proj):
    """没认出来的写法也不丢结果：搬到项目旁边；那里已有的不动，另存一份并说一声。"""
    (proj.parent / "log.txt").write_text("user", encoding="utf-8")
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    _beside(replica, "figs2/r.csv", "S")
    _beside(replica, "log.txt", "S")
    report = rp.put_back(replica, completed=True)
    assert got(proj.parent, "figs2/r.csv") == "S" and got(proj.parent, "log.txt") == "user"
    assert got(proj.parent, "log_script.txt") == "S"
    assert report.kept_aside == [("../log.txt", "../log_script.txt")]
    assert not report.failed and not replica.unsure
    assert [p.name for p in replica.root.parent.iterdir()] == [replica.root.name]


def test_what_cannot_be_brought_out_is_reported_and_kept(proj):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False, allowed=[str(proj)])
    _beside(replica, "figs2/r.csv", "S")
    report = rp.put_back(replica, completed=True, allowed=[str(proj)])
    assert report.locked == ["../figs2/r.csv"] and not (proj.parent / "figs2").exists()
    assert replica.unsure and got(replica.root.parent, "figs2/r.csv") == "S"


def test_recovery_finds_the_copy_among_folders_the_script_made(proj):
    """崩溃后恢复：副本按名字认，不能把脚本在旁边建的文件夹当成副本。"""
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    for name in ("aaa/r.csv", "zzz/r.csv"):
        _beside(replica, name, "S")
    put(replica.root, "new.csv", "N")
    report = rp.recover(replica.holder)
    assert not report.keep and got(proj, "new.csv") == "N"
    assert got(proj.parent, "aaa/r.csv") == got(proj.parent, "zzz/r.csv") == "S"
    assert not (proj / "r.csv").exists()


def _link_folder(link, target):
    """目录联接（Windows）/ 目录链接（别的系统）。"""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def theirs(tmp_path):
    """用户自己的文件夹，与项目无关。"""
    put(tmp_path / "theirs", "keep.csv", "U")
    put(tmp_path / "theirs", "sub/deep.csv", "U")
    return tmp_path / "theirs"


@pytest.mark.parametrize("where", ["top", "nested", "level-two"])
def test_a_linked_folder_beside_the_copy_is_never_entered_or_emptied(proj, theirs, where):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    up = replica.root.parent
    place = {"top": up / "ln", "nested": up / "figs" / "ln", "level-two": up.parent / "ln"}[where]
    place.parent.mkdir(exist_ok=True)
    _link_folder(place, theirs)
    report = rp.put_back(replica, completed=True)
    assert got(theirs, "keep.csv") == got(theirs, "sub/deep.csv") == "U"
    assert report.failed and replica.unsure
    assert not (proj.parent / "ln").exists() and not (proj.parent / "figs" / "ln").exists()
    pr.erase(replica.holder)
    assert got(theirs, "keep.csv") == got(theirs, "sub/deep.csv") == "U"


def test_trimming_a_kept_copy_does_not_reach_through_a_linked_folder(proj, theirs):
    replica = pr.create(proj)
    _link_folder(replica.root / "ln", theirs)
    put(replica.root, "sub/x.csv", "x")
    rp._trim(replica.root, {"old.csv"})
    assert got(theirs, "keep.csv") == got(theirs, "sub/deep.csv") == "U"
    assert got(replica.root, "old.csv") == "O" and not (replica.root / "sub").exists()


@pytest.mark.parametrize("crashed", [True, False])
def test_results_beside_the_copy_survive_a_project_that_is_not_there(proj, crashed):
    """项目在外置盘上、盘拔了：只写在副本旁边的结果留着、点名，接回来以后照样搬过去。"""
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    holder = replica.holder
    _beside(replica, "result.csv", "S")
    away = proj.with_name("unplugged")
    proj.rename(away)
    if crashed:
        assert rp.recover(holder).keep
    else:
        assert "../result.csv" in rp.put_back(replica, completed=True).failed
        rp.keep_unsaved(replica)
    assert not proj.exists() and got(replica.root.parent, "result.csv") == "S"
    away.rename(proj)
    assert not rp.recover(holder).keep
    assert got(proj.parent, "result.csv") == "S"


def test_results_survive_when_the_script_removed_its_own_project_folder(proj):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    _beside(replica, "result.csv", "S")
    shutil.rmtree(replica.root)
    assert rp.recover(replica.holder).keep
    assert got(proj.parent, "result.csv") == "S"


def test_every_level_above_the_project_has_its_own_place(tmp_path, proj):
    """往上走几级都落在这次运行自己的目录里，并放到真正的那一级；两次同时运行互不覆盖。"""
    deep = tmp_path / "a" / "b" / "deep"
    put(deep, "run.py", "")
    first, second = pr.create(deep), pr.create(deep)
    for replica, text in ((first, "1"), (second, "2")):
        rp.start(replica, relative_lands=True, native=False)
        for n in (1, 2, 3):
            put(replica.root.parents[n - 1], f"results/up{n}.csv", text)
    a, b = rp.put_back(first, completed=True), rp.put_back(second, completed=True)
    for up, folder in enumerate((tmp_path / "a" / "b", tmp_path / "a", tmp_path), 1):
        assert got(folder, f"results/up{up}.csv") == "1"
        assert got(folder, f"results/up{up}_script.csv") == "2"
    assert "../../../results/up3.csv" in a.written
    assert ("../../results/up2.csv", "../../results/up2_script.csv") in b.kept_aside
    assert not first.unsure and not second.unsure
    assert len(first.root.parents) - len(pr.base_dir().parents) > len(deep.parents)


def test_a_copy_left_by_the_flat_layout_is_still_recovered(proj):
    """旧版没有垫那几层：副本直接在这次运行的目录里，旁边就是记账文件。"""
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    put(replica.root, "new.csv", "N")
    holder = replica.holder
    replica.root.rename(holder / proj.name)
    shutil.rmtree(holder / figcapture.COPY_NEST)
    info = json.loads((holder / writejournal.RUN_FILE).read_text(encoding="utf-8"))
    del info["nest"]
    (holder / writejournal.RUN_FILE).write_text(json.dumps(info), encoding="utf-8")
    put(holder, "above.csv", "S")
    assert not rp.recover(holder).keep
    assert got(proj, "new.csv") == "N" and got(proj.parent, "above.csv") == "S"
    assert not (proj.parent / writejournal.RUN_FILE).exists()


def test_a_late_write_that_cannot_leave_does_not_bring_deleted_results_back(proj):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False, allowed=[str(proj)])
    put(replica.root, "new.csv", "N")
    rp.put_back(replica, completed=True, allowed=[str(proj)])
    _beside(replica, "late.csv", "S")
    rp.keep_unsaved(replica)
    pr.release(replica)
    (proj / "new.csv").unlink()  # 用户看过、不要了
    assert replica.unsure and rp.take_late(proj) == ["../late.csv"]
    assert rp.recover(replica.holder).keep and not (proj / "new.csv").exists()
    assert got(replica.root.parent, "late.csv") == "S"


def test_messages_show_the_real_folders_above_the_project(proj):
    replica = pr.create(proj)
    for n, folder in enumerate(proj.parents):
        shown = replica.to_project(f"at {replica.root.parents[n] / 'x.csv'} ok")
        assert shown == f"at {folder / 'x.csv'} ok"


def test_a_late_write_beside_the_copy_is_brought_out_when_the_process_is_gone(proj):
    """放回之后、进程退出之前（`atexit`）又写的，交还副本时补搬。"""
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    rp.put_back(replica, completed=True)
    _beside(replica, "late.csv", "S")
    rp.keep_unsaved(replica)
    pr.release(replica)
    assert got(proj.parent, "late.csv") == "S" and pr._idle == [replica]


def test_what_an_isolated_replay_wrote_beside_the_copy_never_leaves(proj):
    replica = pr.create(proj)
    rp.forget(replica)
    _beside(replica, "replay.csv", "S")
    rp.keep_unsaved(replica)
    assert not (proj.parent / "replay.csv").exists()
    assert not (replica.root.parent / "replay.csv").exists()


class _Clock:
    """`time` 的替身：每读一次 `time_ns` 走到下一个时刻；`strftime` 不带参数时读上一个时刻（跨秒时系统给的就可能还是旧的那秒）。"""

    def __init__(self, *moments):
        self.moments, self.last = list(moments), moments[0]

    def time_ns(self):
        self.last = self.moments.pop(0) if self.moments else self.last
        return self.last

    def strftime(self, fmt, when=None):
        return time.strftime(fmt, when or time.localtime(self.last // 10**9))

    def __getattr__(self, name):
        return getattr(time, name)


S = 10**9
NOON = 1_800_000_000 * S


@pytest.mark.parametrize(
    "moments",
    [
        # 秒还是旧的、纳秒已经归零：拼出来比上一份还早
        [NOON + S - 100, NOON + S + 5, NOON + S + 900],
        # 时钟往回拨了一小时
        [NOON, NOON - 3600 * S, NOON - 3599 * S],
        # 同一时刻
        [NOON, NOON, NOON],
    ],
    ids=["across-a-second", "clock-set-back", "same-instant"],
)
def test_the_newest_backups_survive_whatever_the_clock_does(proj, tmp_path, monkeypatch, moments):
    monkeypatch.setattr(rp, "KEEP_BACKUPS", 2)
    kept = []
    monkeypatch.setattr(rp, "time", _Clock(*moments))
    for text in ("1", "22", "333"):
        (proj / "old.csv").write_text(text, encoding="utf-8")
        backups = rp._Backups(proj)
        backups.keep(proj, "old.csv")
        backups.prune()
        kept.append(backups.dir)
    assert len(set(kept)) == 3
    assert sorted(got(d, "old.csv") for d in backups.root.iterdir()) == ["22", "333"]


def test_backups_named_in_local_time_do_not_outrank_new_ones(proj, monkeypatch):
    """旧版按本地时间起名，东边的时区比 UTC 靠前；别人放进来的目录也不删。"""
    monkeypatch.setattr(rp, "KEEP_BACKUPS", 1)
    backups = rp._Backups(proj)
    ahead = time.strftime("%Y%m%d_%H%M%S", time.gmtime(time.time() + 8 * 3600)) + "_000000001"
    (backups.root / ahead).mkdir(parents=True)
    (backups.root / "mine").mkdir()
    backups.keep(proj, "old.csv")
    backups.prune()
    assert {d.name for d in backups.root.iterdir()} == {"mine", backups.dir.name}


def test_leftover_names_are_the_ones_the_reaper_knows(proj):
    assert atomicio.tmp_target(rp._stage(proj / "old.csv", proj / "x.csv").name) == "x.csv"


# --------------------------------------------------------------------------- 真运行进程

SCRIPT = """\
import os
from pathlib import Path
import matplotlib.pyplot as plt
import numpy as np
HERE = Path(__file__).resolve().parent
fig, ax = plt.subplots()
ax.plot([1, 3, 2])
fig.savefig(HERE / "fig.png")
(HERE / "caption.txt").write_text("c")
np.savetxt(HERE / "fit.csv", [1, 2])
with open(HERE / "result.csv", "w") as f:
    f.write("new")
with open("relative.csv", "w") as f:
    f.write("sandbox")
os.remove(HERE / "stale.txt")
"""


@pytest.fixture(params=["python", "workerd"])
def live(proj, monkeypatch, request):
    if request.param == "workerd":
        if not workerd_client.find_workerd():
            pytest.skip("没有 workerd 可执行文件")
        plane = pool.WorkerdWorker
    else:
        monkeypatch.setenv("TAVOTTO_WORKERD", "0")
        plane = pool.EngineWorker
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", str(WORKER_PY))
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    put(proj, "result.csv", "old")
    put(proj, "stale.txt", "still here")
    put(proj, "fig.png", "old picture")
    yield lambda name="w": plane("run.py", str(proj), "__main__", base_dir=proj.parent / name)
    pool.shutdown_all(wait=True)


@needs_worker
def test_a_real_run_lands_what_lands_today(proj, live):
    put(proj, "run.py", SCRIPT)
    w = live()
    try:
        w.ensure_built()
        assert got(proj, "fit.csv") and got(proj, "result.csv") == "new"
        assert got(proj, "fig.png") == "old picture"
        assert got(proj, "stale.txt") == "still here"
        assert not (proj / "caption.txt").exists()
        assert not (proj / "relative.csv").exists()
        assert pool.kept_aside_of_build(w) is None
    finally:
        w.shutdown()


@needs_worker
def test_a_real_conflict_is_reported(proj, live):
    put(
        proj,
        "run.py",
        "import matplotlib.pyplot as plt, os\n"
        "plt.plot([1, 2])\n"
        f"open(r'{proj}/result.csv', 'w').write('user')\n"
        "here = os.path.dirname(os.path.abspath(__file__))\n"
        "open(os.path.join(here, 'result.csv'), 'w').write('script')\n"
        "plt.savefig('a.png')\n",
    )
    w = live()
    try:
        w.ensure_built()
        assert got(proj, "result.csv") == "user"
        assert got(proj, "result_script.csv") == "script"
        assert pool.kept_aside_of_build(w) == [
            {"file": "result.csv", "saved_as": "result_script.csv"}
        ]
    finally:
        w.shutdown()


@needs_worker
def test_a_real_failed_run_keeps_new_results_only(proj, live):
    put(proj, "run.py", SCRIPT + "raise RuntimeError('late')\n")
    w = live()
    try:
        with pytest.raises(pool.WorkerError):
            w.ensure_built()
        assert got(proj, "fit.csv")
        assert got(proj, "result.csv") == "old"
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("move", ["os.replace", "shutil.move"])
def test_moving_out_of_the_project_never_overwrites_a_real_file(proj, live, move):
    """今天「从项目里移出去」是拦下的；副本里真做改名，也不能盖掉项目外的文件。"""
    outside = proj.parent / "outside.csv"
    outside.write_text("precious", encoding="utf-8")
    put(
        proj,
        "run.py",
        "import os, shutil\nimport matplotlib.pyplot as plt\nplt.plot([1, 2])\n"
        "here = os.path.dirname(os.path.abspath(__file__))\n"
        "p = os.path.join(here, 'tmp.csv')\nopen(p, 'w').write('script')\n"
        f"{move}(p, {str(outside)!r})\nplt.savefig('a.png')\n",
    )
    w = live()
    try:
        w.ensure_built()
        assert outside.read_text(encoding="utf-8") == "precious"
        assert got(proj, "tmp.csv") == "script"  # 与今天一样留在原处
    finally:
        w.shutdown()


@needs_worker
def test_a_figure_with_draw_callbacks_is_saved_on_the_spot(proj, live):
    """画图回调是用户代码：推迟存图会让它在脚本里根本不运行。"""
    put(
        proj,
        "run.py",
        "import os\nimport matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([1, 2])\nseen = []\n"
        "fig.canvas.mpl_connect('draw_event', lambda e: seen.append(1))\n"
        "fig.savefig('a.png')\n"
        "here = os.path.dirname(os.path.abspath(__file__))\n"
        "open(os.path.join(here, 'seen.txt'), 'w').write(str(bool(seen)))\n",
    )
    w = live()
    try:
        w.ensure_built()
        assert got(proj, "seen.txt") == "True"
    finally:
        w.shutdown()


@needs_worker
def test_a_file_the_script_rewrote_is_not_reported_as_changed_input(proj, live):
    """先改写再读回：现在的内容是脚本自己写的，不能让准备流程当成「数据在运行期间变了」。"""
    put(
        proj,
        "run.py",
        "import matplotlib.pyplot as plt\nfrom pathlib import Path\nhere = Path(__file__).parent\n"
        "open(here / 'data.csv').read()\n"
        "open(here / 'old.csv', 'w').write('S')\nopen(here / 'old.csv').read()\n"
        "fig, ax = plt.subplots()\nfig.savefig('a.png')\n",
    )
    w = live("run.py")
    w.ensure_built()
    files = {f["path"]: f["sha256"] for f in w.last_build_runtime["inputs"]["files"]}
    assert files["data.csv"] and files["old.csv"] is None


def _swap_root(replica, tmp_path):
    """脚本把副本根换成通往别处的文件夹链接；回那个别处。"""
    outside = tmp_path / "outside"
    outside.mkdir()
    put(outside, "private.txt", "not yours")
    shutil.move(replica.root, tmp_path / "moved")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(replica.root))
    else:
        replica.root.symlink_to(outside, target_is_directory=True)
    return outside


@pytest.mark.parametrize("native", [False, True])
def test_a_replaced_copy_folder_puts_nothing_back_and_deletes_nothing(proj, tmp_path, native):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=native)
    _swap_root(replica, tmp_path)
    before = {p: p.read_bytes() for p in proj.rglob("*") if p.is_file()}
    report = rp.put_back(replica, completed=True)
    assert not (report.written or report.removed or report.kept_aside)
    assert {p: p.read_bytes() for p in proj.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("where", ["root", "folder"])
def test_recovery_never_copies_through_a_folder_link(proj, tmp_path, where):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    if where == "root":
        _swap_root(replica, tmp_path)
        rel = "private.txt"
    else:
        outside = tmp_path / "elsewhere"
        outside.mkdir()
        put(outside, "private.txt", "not yours")
        inner = replica.root / "out"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(inner))
        else:
            inner.symlink_to(outside, target_is_directory=True)
        rel = os.path.join("out", "private.txt")
    (replica.holder / writejournal.JOURNAL_FILE).write_text(
        json.dumps(["w", rel, True]) + "\n", encoding="utf-8"
    )
    rp.recover(replica.holder)
    assert not list(proj.rglob("private.txt"))


@needs_worker
def test_a_rerun_forgets_what_the_first_attempt_wrote(proj, live, tmp_path):
    """第一遍因存图失败没跑完、重跑成功：只按第二遍的写入放回。第一遍把结果挪走的记账不能让它留在副本里。"""
    seen = tmp_path / "seen"
    put(
        proj,
        "run.py",
        "import os\nimport matplotlib.pyplot as plt\n"
        "here = os.path.dirname(os.path.abspath(__file__))\n"
        f"first = not os.path.exists({str(seen)!r})\nopen({str(seen)!r}, 'w').close()\n"
        "if first:\n    open(os.path.join(here, 'only_first.csv'), 'w').write('1')\n"
        "open(os.path.join(here, 'fit.csv'), 'w').write('second' if not first else 'first')\n"
        "fig, ax = plt.subplots()\nfig.savefig(os.path.join(here, 'no_such', 'fig.png'))\n",
    )
    w = live()
    try:
        w.ensure_built()
        journal = (w.replica.holder / writejournal.JOURNAL_FILE).read_text(encoding="utf-8")
    finally:
        w.shutdown()
    assert got(proj, "fit.csv") == "second"
    assert not (proj / "only_first.csv").exists() and "only_first" not in journal


def _listing(root):
    """真实的目录项名字与内容：不分大小写的盘上，拿旧名去问 `exists` 也会说有。"""
    return {
        p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
        for p in root.rglob("*")
        if p.is_file() and not p.is_symlink()
    }


NFD, NFC = unicodedata.normalize("NFD", "é.csv"), unicodedata.normalize("NFC", "é.csv")


@pytest.mark.parametrize("rewrite", [False, True])
@pytest.mark.parametrize(
    "old, new", [("old.csv", "Old.csv"), ("Out/a.csv", "out/a.csv"), (NFD, NFC)]
)
def test_a_rename_that_only_changes_case_never_loses_the_file(proj, old, new, rewrite):
    """不分大小写的盘（macOS、Windows 默认）上新旧名是同一个文件：把「旧名没了」当成删除，会删掉刚放好的那份。"""
    put(proj, old, "O")

    def script(root):
        top_old, top_new = Path(old).parts[0], Path(new).parts[0]
        os.rename(root / top_old, root / top_new)
        if rewrite:
            put(root, new, "UPDATED")

    _, report = run(proj, script, native=True)
    names = _listing(proj)
    assert names[new] == ("UPDATED" if rewrite else "O"), names
    assert old not in names and not report.kept_aside
    assert not any("_script" in n for n in names)


def test_an_edit_made_during_a_case_only_rename_is_kept(proj):
    _, report = run(
        proj,
        lambda r: os.rename(r / "old.csv", r / "Old.csv"),
        lambda p: put(p, "old.csv", "USER"),
        native=True,
    )
    assert "USER" in _listing(proj).values(), report


def test_safe_rewrites_after_a_case_only_rename_update_the_same_file(proj):
    if not (proj / "OLD.CSV").exists():
        pytest.skip("这块盘区分大小写")

    def script(root):
        os.rename(root / "old.csv", root / "Old.csv")
        put(root, "Old.csv", "UPDATED")

    rows = [["r", "old.csv", "Old.csv"], ["w", "Old.csv", True]]
    _, report = run(proj, script, rows=rows)
    assert got(proj, "old.csv") == "UPDATED" and not report.kept_aside


@pytest.mark.parametrize("native", [False, True])
def test_a_folder_where_the_user_has_a_file_does_not_hang(proj, native):
    """用户建了个叫 results 的文件，脚本往 results/ 里写：两份都留着，也不能一直重试。"""
    done = []
    worker = threading.Thread(
        target=lambda: done.append(
            run(
                proj,
                lambda r: put(r, "results/x.csv", "S"),
                lambda p: put(p, "results", "USER"),
                native=native,
            )[1]
        ),
        daemon=True,
    )
    worker.start()
    worker.join(20)
    assert done, "放回没有结束"
    assert got(proj, "results") == "USER" and got(proj, "results_script/x.csv") == "S"
    assert done[0].kept_aside == [("results/x.csv", "results_script/x.csv")]


def test_native_swaps_between_a_file_and_a_folder(proj, tmp_path):
    put(proj, "was_file", "O")
    put(proj, "was_dir/a.csv", "O")

    def script(root):
        (root / "was_file").unlink()
        put(root, "was_file/x.csv", "S")
        shutil.rmtree(root / "was_dir")
        put(root, "was_dir", "S")

    _, report = run(proj, script, native=True)
    assert got(proj, "was_file/x.csv") == "S" and got(proj, "was_dir") == "S"
    assert not report.kept_aside and not report.failed


def test_one_folder_that_cannot_be_made_does_not_stop_the_rest(proj, monkeypatch):
    real = Path.mkdir

    def refuse(self, *a, **kw):
        if self.name == "no" and self.parent == proj:
            raise OSError(28, "disk full")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "mkdir", refuse)

    def script(root):
        put(root, "a_first.csv", "S")
        os.makedirs(root / "no")
        put(root, "z_last.csv", "S")

    _, report = run(proj, script, native=True)
    assert got(proj, "a_first.csv") == "S" and got(proj, "z_last.csv") == "S"
    assert report.failed == ["no"]


@pytest.mark.skipif(os.name == "nt", reason="Windows 建符号链接要额外权限")
def test_replacing_with_a_link_never_deletes_the_original(proj, tmp_path):
    put(proj, "folder/a.csv", "O")
    elsewhere = tmp_path / "elsewhere"
    put(elsewhere, "x.csv", "far")

    def script(root):
        (root / "old.csv").unlink()
        (root / "old.csv").symlink_to(elsewhere / "x.csv")
        shutil.rmtree(root / "folder")
        (root / "folder").symlink_to(elsewhere, target_is_directory=True)

    _, report = run(proj, script, native=True)
    assert got(proj, "old.csv") == "O" and got(proj, "folder/a.csv") == "O"
    assert not report.removed and report.failed == ["folder", "old.csv"]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="要靠权限造出读不了的文件夹")
def test_a_folder_the_copy_cannot_list_is_not_a_deletion(proj):
    put(proj, "locked/a.csv", "O")
    copies = []

    def script(root):
        copies.append(root / "locked")
        os.chmod(root / "locked", 0)
        put(root, "new.csv", "S")

    try:
        _, report = run(proj, script, native=True)
    finally:
        os.chmod(copies[0], 0o700)
    assert got(proj, "locked/a.csv") == "O" and got(proj, "new.csv") == "S"
    assert not report.removed


def _session(proj, roots=None):
    return SimpleNamespace(
        figures_dir=str(proj),
        task_kind=None,
        script_name="fig.py",
        spec=SimpleNamespace(script_source=None, cwd_mode=execspec.CWD_PROJECT),
        write_roots=roots,
        replica=None,
    )


def test_a_verification_replay_never_reaches_the_project_after_a_restart(
    proj, tmp_path, monkeypatch
):
    """写回校验的重放复用了正常运行留下的副本：旧的说明还在，下次启动会把重放的输出当成没放完的结果。"""
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    put(proj, "plot.py", "x = 1")
    first = _session(proj)
    pool._open_replica(first)
    writejournal.begin(first.replica.root, first.replica.holder)
    writejournal.stop()
    pool.settle_replica(first, completed=True)
    pool.release_replica(first)

    entries = writetripwire.isolate_entries(str(tmp_path / "iso"), [str(proj / "plot.py")])
    replay = _session(proj, entries)
    pool._open_replica(replay)
    assert replay.replica.root == first.replica.root
    writejournal.begin(replay.replica.root, replay.replica.holder)
    try:
        with open(replay.replica.root / "replay.csv", "w", encoding="utf-8") as fh:
            fh.write("replay")
    finally:
        writejournal.stop()
    pool.release_replica(replay)
    assert rp.recover(replay.replica.holder) is None
    assert not (proj / "replay.csv").exists()


@needs_worker
def test_a_safe_run_notes_its_process_so_cleanup_waits_for_it(proj, live):
    """Tavotto 崩溃后脚本可能还在跑：没记下它，下次启动会删掉它正在用的副本。"""
    put(proj, "run.py", SCRIPT)
    w = live()
    try:
        w.ensure_built()
        noted = (w.replica.holder / pr.CHILD_FILE).read_text(encoding="ascii")
        assert int(noted) == w.child_pid
    finally:
        w.shutdown()


def test_a_case_only_rename_that_fails_still_deletes_nothing(proj, monkeypatch):
    real = os.rename

    def refuse(src, dst, **kw):
        if str(proj) in str(src):
            raise PermissionError(13, "in use")
        return real(src, dst, **kw)

    def script(root):
        real(root / "old.csv", root / "Old.csv")
        put(root, "Old.csv", "UPDATED")

    monkeypatch.setattr(rp.os, "rename", refuse)
    replica, _ = run(proj, script, native=True)
    rp.put_back(replica, completed=True)
    assert "UPDATED" in _listing(proj).values()


def test_a_read_only_original_is_never_replaced(proj):
    os.chmod(proj / "old.csv", 0o444)
    try:
        _, report = run(proj, lambda r: put(r, "old.csv", "S"))
        assert got(proj, "old.csv") == "O" and report.locked == ["old.csv"]
    finally:
        os.chmod(proj / "old.csv", 0o644)


def test_a_folder_the_user_turned_into_a_link_is_not_written_through(proj, tmp_path):
    put(proj, "res/a.csv", "O")
    outside = tmp_path / "outside"
    outside.mkdir()

    def user(p):
        shutil.rmtree(p / "res")
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(outside), str(p / "res"))
        else:
            (p / "res").symlink_to(outside, target_is_directory=True)

    _, report = run(proj, lambda r: put(r, "res/n.csv", "S"), user)
    assert not list(outside.iterdir()) and report.failed == ["res/n.csv"]


def test_results_that_did_not_reach_the_project_are_reported_once(proj, monkeypatch):
    """直接运行的会话放回两次：第二次又没放成的不重复计数，第二次放成了的不再提醒。"""
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    put(proj, "plot.py", "x = 1")
    w = _session(proj)
    pool._open_replica(w)
    reports = iter(
        [rp.Report(failed=["a.csv", "b.csv"]), rp.Report(failed=["a.csv"], written=["b.csv"])]
    )
    monkeypatch.setattr(pool.replicaputback, "put_back", lambda *a, **kw: next(reports))
    pool.settle_replica(w, completed=True, final=False)
    assert pool.failed_writes_of_build(w) == ["a.csv", "b.csv"]
    pool.settle_replica(w, completed=True)
    assert pool.failed_writes_of_build(w) == ["a.csv"] and pool.locked_writes_of_build(w) is None
    pool._begin_settling(w)
    assert pool.failed_writes_of_build(w) is None


def test_folder_and_file_renamed_by_case_together(proj):
    put(proj, "Res/A.csv", "1")
    put(proj, "Res/B.csv", "2")

    def script(root):
        os.rename(root / "Res", root / "res")
        os.rename(root / "res" / "A.csv", root / "res" / "a.csv")

    run(proj, script, native=True)
    names = _listing(proj)
    assert names["res/a.csv"] == "1" and names["res/B.csv"] == "2"
    assert "Res/A.csv" not in names and "Res/B.csv" not in names


@pytest.mark.parametrize("same_tick", [False, True])
def test_two_files_swapping_names_and_case_both_survive(proj, same_tick):
    """`same_tick`：同大小、同一个时钟刻度里写成的（Windows 的刻度粗，真会撞上）。"""
    put(proj, "a.csv", "AA")
    put(proj, "b.csv", "BB")
    if same_tick:
        for name in ("a.csv", "b.csv"):
            os.utime(proj / name, ns=(10**18, 10**18))

    def script(root):
        os.rename(root / "a.csv", root / "t")
        os.rename(root / "b.csv", root / "A.csv")
        os.rename(root / "t", root / "B.csv")

    run(proj, script, native=True)
    names = {n.casefold(): text for n, text in _listing(proj).items()}
    assert names["a.csv"] == "BB" and names["b.csv"] == "AA"


def test_a_folder_replaced_by_a_file_keeps_what_the_user_added(proj):
    put(proj, "out/a.csv", "1")

    def script(root):
        shutil.rmtree(root / "out")
        put(root, "out", "S")

    _, report = run(proj, script, lambda p: put(p, "out/user.csv", "U"), native=True)
    assert got(proj, "out/user.csv") == "U"
    assert "S" in _listing(proj).values() or report.failed == ["out"]
