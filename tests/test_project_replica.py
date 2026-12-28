"""运行用的项目副本（ADR 0255 第一期）：完整、独立、够不着就不用。"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import stat
import threading
import time
from types import SimpleNamespace

import pytest

from tavotto.engine import atomicio, figcapture, projectcopy, projectreplica as pr


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(pr, "_idle", [])
    root = tmp_path / "我的项目"
    (root / "sub" / "empty").mkdir(parents=True)
    (root / "fig.py").write_text("print(1)", encoding="utf-8")
    (root / "sub" / "data.csv").write_text("1,2", encoding="utf-8")
    return root


def _holders():
    return list(pr.base_dir().iterdir()) if pr.base_dir().exists() else []


def _refused(project, reason):
    with pytest.raises(pr.ReplicaUnavailable) as err:
        pr.create(project)
    assert err.value.reason == reason
    assert _holders() == [], "不留残缺目录"


def test_a_replica_is_complete_and_two_runs_never_share_one(project):
    a, b = pr.create(project), pr.create(project)
    assert a.root != b.root and a.root.name == b.root.name == project.name
    assert (a.root / "sub" / "empty").is_dir()
    (a.root / "sub" / "data.csv").write_text("changed", encoding="utf-8")
    assert (b.root / "sub" / "data.csv").read_text(encoding="utf-8") == "1,2"
    assert (project / "sub" / "data.csv").read_text(encoding="utf-8") == "1,2"
    assert set(a.synced) == {"fig.py", os.path.join("sub", "data.csv")}


def test_environments_and_caches_stay_out(project):
    for name in (".git", "__pycache__", "myenv"):
        (project / name).mkdir()
        (project / name / "x").write_text("x", encoding="utf-8")
    (project / "myenv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    assert sorted(p.name for p in pr.create(project).root.iterdir()) == ["fig.py", "sub"]


def test_a_read_only_original_is_writable_in_the_replica(project):
    os.chmod(project / "fig.py", 0o444)
    (pr.create(project).root / "fig.py").write_text("ok", encoding="utf-8")
    assert (project / "fig.py").read_text(encoding="utf-8") == "print(1)"


def test_a_link_means_no_replica(project, tmp_path):
    try:
        (project / "link.csv").symlink_to(tmp_path / "outside.csv")
    except OSError:
        pytest.skip("这台机器不许建链接")
    _refused(project, pr.REASON_LINK)


def test_too_large_means_no_replica(project, monkeypatch):
    monkeypatch.setattr(projectcopy, "MAX_FILES", 1)
    _refused(project, pr.REASON_TOO_LARGE)


def test_a_full_disk_means_no_replica(project, monkeypatch):
    monkeypatch.setattr(pr, "FREE_MARGIN", 1 << 62)
    _refused(project, pr.REASON_NO_SPACE)


def test_a_source_that_changes_while_copying_means_no_replica(project, monkeypatch):
    real = pr.copy_users_file
    monkeypatch.setattr(pr, "_CLONE", None)

    def copy_then_edit(src, dst):
        real(src, dst)
        (project / "sub" / "data.csv").write_text("edited meanwhile", encoding="utf-8")

    monkeypatch.setattr(pr, "copy_users_file", copy_then_edit)
    _refused(project, pr.REASON_CHANGED)


@pytest.mark.parametrize("how", ["rewrite", "replace"])
def test_the_user_can_save_a_file_while_it_is_being_copied(tmp_path, monkeypatch, how):
    """编辑器保存有两种做法：直接改写、写好临时文件再换上去。正在往副本里写时都不许失败（Windows 默认会拒绝）。"""
    src, new, dst = tmp_path / "fig.py", tmp_path / "fig.py.tmp", tmp_path / "copy.py"
    src.write_bytes(b"old")
    new.write_bytes(b"new")
    real, saved = open, []

    def save_before_writing(path, mode="r", *a, **kw):
        if str(path) == str(dst):
            os.replace(new, src) if how == "replace" else src.write_bytes(b"new")
            saved.append(how)
        return real(path, mode, *a, **kw)

    monkeypatch.setattr(pr, "open", save_before_writing, raising=False)
    pr.copy_users_file(str(src), str(dst))
    assert dst.read_bytes() == b"old"
    # 别的平台走系统自带的复制，不经过这里：那里读着的文件本来就能改
    assert src.read_bytes() == (b"new" if saved else b"old") and (saved or os.name != "nt")


def test_a_large_file_can_be_rewritten_while_it_is_being_copied(tmp_path, monkeypatch):
    """大文件边读边写，期间至少直接改写不许失败；内容前后不一由 `_sync` 收尾时的核对认出来。"""
    src, dst = tmp_path / "data.csv", tmp_path / "copy.csv"
    src.write_bytes(b"x" * 100)
    monkeypatch.setattr(pr, "READ_WHOLE", 10)
    real, seen = pr.shutil.copyfileobj, []

    def rewrite_meanwhile(fsrc, fdst, length=0):
        with open(src, "r+b") as f:
            f.write(b"y")
        seen.append(1)
        real(fsrc, fdst, length)

    monkeypatch.setattr(pr.shutil, "copyfileobj", rewrite_meanwhile)
    pr.copy_users_file(str(src), str(dst))
    assert dst.stat().st_size == 100 and (seen or os.name != "nt")


@pytest.mark.parametrize("how", ["write_bytes", "publish_file"])
def test_our_own_replace_waits_for_the_copy_to_let_go(tmp_path, monkeypatch, how):
    """刚打开项目就刷新登记 / 导出：Tavotto 自己要替换的文件正在被拷，就等它读完再换。Windows 上不等会被拒。"""
    src, staged, order = tmp_path / "Fig1.pdf", tmp_path / "staged", []
    src.write_bytes(b"old")
    staged.write_bytes(b"new")
    started, go = threading.Event(), threading.Event()
    real_copy, real_replace = pr._copy_shared, os.replace

    def slow(a, b):
        started.set()
        go.wait(10)
        real_copy(a, b)
        order.append("copied")

    def replace(a, b):
        if str(b) == str(src):
            order.append("replaced")
        real_replace(a, b)

    monkeypatch.setattr(pr, "_copy_shared", slow)
    monkeypatch.setattr(atomicio.os, "replace", replace)
    worker = threading.Thread(target=pr.copy_users_file, args=(str(src), str(tmp_path / "copy")))
    worker.start()
    assert started.wait(10)
    threading.Timer(0.2, go.set).start()
    if how == "write_bytes":
        atomicio.write_bytes(src, b"new")
    else:
        atomicio.publish_file(staged, src)
    worker.join(10)
    assert order == ["copied", "replaced"]
    assert src.read_bytes() == b"new" and (tmp_path / "copy").read_bytes() == b"old"


def test_a_copy_that_never_ends_does_not_block_our_writes_forever(tmp_path, monkeypatch):
    monkeypatch.setattr(atomicio._Gate, "WAIT_S", 0.05)
    with atomicio.reading(tmp_path / "a.json"):
        atomicio.write_bytes(tmp_path / "a.json", b"new")
    assert (tmp_path / "a.json").read_bytes() == b"new"
    assert not atomicio._GATE._readers and not atomicio._GATE._writers


@pytest.mark.background_project_copy
def test_closing_a_project_stops_the_copy_being_made_ahead(project, monkeypatch):
    """关项目时还在提前备：立刻停手，`wait` 等到它真的停下——调用方接着要给项目文件夹改名（重置教程）。"""
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    monkeypatch.setattr(pr, "COPY_THREADS", 1)
    started, go, real, copied = threading.Event(), threading.Event(), pr._copy_file, []

    def slow(src, dst):
        started.set()
        go.wait(10)
        copied.append(src)
        real(src, dst)

    monkeypatch.setattr(pr, "_copy_file", slow)
    worker = pr.prepare(project)
    assert started.wait(10)
    threading.Timer(0.2, go.set).start()
    pr.drop_idle(project, wait=True)
    assert len(copied) == 1 and not pr._preparing  # 手上那个拷完就停，后面的不再碰
    worker.join(10)
    assert not pr._idle and not list(pr.base_dir().iterdir())
    assert (pr.create(project).root / "fig.py").exists()  # 不影响之后真正的运行


def test_a_data_folder_inside_the_project_means_no_replica(project, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(project / "data"))
    _refused(project, pr.REASON_FAILED)


def test_paths_in_reports_point_back_to_the_project(project):
    r = pr.create(project)
    assert r.to_project(f'File "{r.root / "fig.py"}"') == f'File "{r.project / "fig.py"}"'
    # 系统报错与 `repr` 里的写法：Windows 上每个反斜杠都写两遍
    lost = FileNotFoundError(2, "No such file", str(r.root / "sub" / "d.csv"))
    assert r.to_project(str(lost)) == str(
        FileNotFoundError(2, "No such file", str(r.project / "sub" / "d.csv"))
    )


def test_discard_removes_only_its_own_replica(project, tmp_path):
    a, b = pr.create(project), pr.create(project)
    a.discard()
    assert not a.root.exists() and b.root.exists() and project.exists()
    with pytest.raises(ValueError):
        pr.Replica(project, project, {}, pr.base_dir(), frozenset()).discard()
    assert project.exists()


@pytest.mark.parametrize("value,on", [("", True), ("0", False), ("off", False), ("1", True)])
def test_the_switch_is_on_by_default(monkeypatch, value, on):
    monkeypatch.setenv(pr.ENV_SWITCH, value)
    assert pr.enabled() is on


def test_replicas_left_by_a_crash_are_swept_but_live_ones_stay(project, monkeypatch):
    mine = pr.create(project)
    gone, unknown, other = (pr.base_dir() / n for n in ("111-a", "222-b", "notes"))
    for d in (gone, unknown, other):
        d.mkdir()
        (d / "x").write_text("x", encoding="utf-8")
    alive = {111: False, 222: None, os.getpid(): True}
    monkeypatch.setattr(pr.procalive, "pid_alive", lambda pid: alive[pid])
    assert pr.sweep() == 1
    assert not gone.exists()
    assert unknown.exists() and other.exists() and mine.root.exists()


def test_a_copy_is_removed_even_if_the_data_folder_changed_meanwhile(tmp_path, monkeypatch):
    """删除前核对的是建它时的总目录：现算会对不上，旧会话就永远「关不掉」。"""
    project = tmp_path / "p"
    project.mkdir()
    (project / "a.txt").write_text("1", encoding="utf-8")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "one"))
    replica = pr.create(project)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "two"))
    replica.discard()
    assert not replica.root.exists() and project.exists()


def _tree(root):
    return {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in root.rglob("*")
    }


def test_a_returned_copy_is_reused_and_only_differences_are_copied(project, monkeypatch):
    """上一个脚本在副本里改、删、加的东西都要复原，用户在项目里的改动要跟上，没动过的不重拷。"""
    monkeypatch.setattr(pr, "FRESH_NS", 0)  # 这里的文件都是刚建的；「刚动过就重拷」另有用例
    for name in ("same.csv", "edited.csv", "deleted.csv", "user.csv"):
        (project / name).write_text("1234", encoding="utf-8")
    first = pr.create(project)
    (first.root / "edited.csv").write_text("9999", encoding="utf-8")
    (first.root / "deleted.csv").unlink()
    (first.root / "extra").mkdir()
    (first.root / "extra" / "out.png").write_text("x", encoding="utf-8")
    (first.root / "__pycache__").mkdir()
    (first.root / "__pycache__" / "m.pyc").write_text("x", encoding="utf-8")
    pr.release(first)
    (project / "user.csv").write_text("changed by the user", encoding="utf-8")

    copied = []
    real = pr._copy_file
    monkeypatch.setattr(
        pr, "_copy_file", lambda s, d: (copied.append(os.path.basename(s)), real(s, d))
    )
    second = pr.create(project)
    assert second.root == first.root
    assert sorted(copied) == ["deleted.csv", "edited.csv", "user.csv"]
    assert _tree(second.root) == _tree(project)


def test_an_edit_that_restores_the_timestamp_is_still_undone(project):
    first = pr.create(project)
    target = first.root / "sub" / "data.csv"
    st = target.stat()
    time.sleep(0.05)  # Linux 的文件时间只精确到几毫秒；真实脚本启动远不止这么久
    target.write_text("9,9", encoding="utf-8")
    os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
    pr.release(first)
    assert (pr.create(project).root / "sub" / "data.csv").read_text(encoding="utf-8") == "1,2"


def test_a_file_saved_twice_within_one_clock_tick_is_not_missed(project, monkeypatch):
    """用户存完就运行、紧接着又存一份同样大小的：两次的时间戳可能完全相同，只看时间会漏掉第二次。"""
    data, real = project / "sub" / "data.csv", pr._identity
    pr.release(pr.create(project))
    data.write_text("9,9", encoding="utf-8")
    fresh = {data.stat().st_ino: None}

    def coarse(st, *rest):  # 两次保存落在同一刻
        if st.st_ino in fresh:
            fresh[st.st_ino] = fresh[st.st_ino] or real(st, *rest)
            return fresh[st.st_ino]
        return real(st, *rest)

    monkeypatch.setattr(pr, "_identity", coarse)
    pr.release(pr.create(project))
    data.write_text("7,7", encoding="utf-8")
    assert (pr.create(project).root / "sub" / "data.csv").read_text(encoding="utf-8") == "7,7"


def test_returning_a_copy_twice_never_lends_it_to_two_runs(project):
    """关停会被调用不止一次；第二次交还时那份可能已经借给别的运行了。"""
    first = pr.create(project)
    pr.release(first)
    second = pr.create(project)
    assert second.root == first.root
    pr.release(first)
    assert pr.create(project).root != second.root


def test_only_a_few_idle_copies_are_kept(project):
    copies = [pr.create(project) for _ in range(pr.MAX_IDLE + 2)]
    for c in copies:
        pr.release(c)
    assert len(_holders()) == pr.MAX_IDLE
    assert [c.root.exists() for c in copies] == [False, False, True, True]


def test_a_link_left_behind_by_a_script_means_a_fresh_copy(project, tmp_path):
    first = pr.create(project)
    try:
        (first.root / "out").symlink_to(tmp_path)
    except OSError:
        pytest.skip("这台机器不许建链接")
    pr.release(first)
    second = pr.create(project)
    assert second.root != first.root and not first.root.exists() and tmp_path.exists()
    assert _tree(second.root) == _tree(project)


def test_a_full_disk_gives_up_idle_copies_first(project, monkeypatch):
    other = project.parent / "other"
    other.mkdir()
    (other / "a.py").write_text("1", encoding="utf-8")
    idle = pr.create(other)
    pr.release(idle)
    usage = pr.shutil.disk_usage(project)
    monkeypatch.setattr(
        pr.shutil,
        "disk_usage",
        lambda _p: usage._replace(free=0 if idle.root.exists() else 1 << 50),
    )
    assert pr.create(project).root.exists() and not idle.root.exists()


def test_change_times_are_read_from_a_directory_listing():
    """按 Windows 文档的结构拼两条目录项：偏移写错会静默读成别的时间。"""
    import struct

    from tavotto.engine import winchangetime

    def row(name, changed, step):
        raw = name.encode("utf-16-le")
        head = struct.pack("<IIqqqqqqIII", step, 0, 1, 2, 3, changed, 5, 6, 0x20, len(raw), 0)
        return (head.ljust(104, b"\0") + raw).ljust(step or 0, b"\0")

    epoch = 116444736000000000
    raw = row("数据.csv", epoch + 77, 128) + row("b", epoch + 88, 0)
    assert winchangetime.parse(raw + b"\0" * 50) == {"数据.csv": 7700, "b": 8800}


@pytest.mark.background_project_copy
def test_a_run_waits_for_the_copy_being_prepared_instead_of_starting_another(project, monkeypatch):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    go, made, real = threading.Event(), [], pr._create_full

    def slow(*a):
        go.wait(10)
        made.append(1)
        return real(*a)

    monkeypatch.setattr(pr, "_create_full", slow)
    worker = pr.prepare(project)
    assert pr.prepare(project) is None  # 已在备
    threading.Timer(0.2, go.set).start()
    replica = pr.create(project)
    worker.join(10)
    assert made == [1] and (replica.root / "fig.py").exists()


def test_a_failed_preparation_never_blocks_the_run(project, monkeypatch):
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    real = pr._create_full

    def broken(*a):
        raise RuntimeError("disk")

    monkeypatch.setattr(pr, "_create_full", broken)
    pr.prepare(project).join(10)
    monkeypatch.setattr(pr, "_create_full", real)
    assert pr.create(project).root.exists()


def test_nothing_is_prepared_while_the_switch_is_off(project, monkeypatch):
    monkeypatch.setenv(pr.ENV_SWITCH, "0")
    assert pr.prepare(project) is None


def test_closing_a_project_drops_only_its_idle_copy(project, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    mine, theirs = pr.create(project), pr.create(other)
    pr.release(mine)
    pr.release(theirs)
    pr.drop_idle(project)
    assert not mine.root.exists() and theirs.root.exists()


@pytest.mark.background_project_copy
@pytest.mark.parametrize("reopened", [False, True])
def test_closing_while_the_copy_is_still_being_made_leaves_nothing(project, monkeypatch, reopened):
    """副本还没备好、或运行还在收尾时就关了项目：之后交还的也要删，不白占一份项目大小的磁盘；又打开了就照常留。"""
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    running, go, real = pr.create(project), threading.Event(), pr._create_full
    monkeypatch.setattr(pr, "_create_full", lambda *a: (go.wait(10), real(*a))[1])
    worker = pr.prepare(project)
    pr.drop_idle(project)
    if reopened:
        pr.prepare(project)
    go.set()
    worker.join(10)
    pr.release(running)
    assert bool(pr._idle) is reopened and running.root.exists() is reopened
    assert bool(list(pr.base_dir().iterdir())) is reopened


def test_a_reused_copy_never_keeps_the_last_runs_file_list(project):
    """复用的副本要按这一次的原文件重写登记；沿用上次的，会把已经变过的文件当成没变。"""
    first = pr.create(project)
    listed = first.holder / figcapture.COPY_BASELINE_FILE
    before = json.loads(listed.read_text(encoding="utf-8"))
    pr.release(first)
    (project / "added.csv").write_text("x", encoding="utf-8")
    again = pr.create(project)
    assert again.root == first.root
    after = json.loads(listed.read_text(encoding="utf-8"))
    assert "added.csv" not in before and "added.csv" in after
    st = os.stat(project / "added.csv")
    assert after["added.csv"] == [st.st_size, st.st_mtime_ns]


def test_restoring_a_used_copy_brings_back_the_project_and_never_follows_links(project, tmp_path):
    used = pr.create(project)
    (used.root / "extra").mkdir()
    (used.root / "extra" / "left.txt").write_text("x", encoding="utf-8")
    (used.root / "fig.py").write_text("changed", encoding="utf-8")
    fresh = pr.restore(used)
    assert fresh.root == used.root and not (used.root / "extra").exists()
    assert (used.root / "fig.py").read_bytes() == (project / "fig.py").read_bytes()

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine", encoding="utf-8")
    try:
        (used.root / "link").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this machine cannot create links")
    with pytest.raises(pr.ReplicaUnavailable):
        pr.restore(fresh)
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "mine"


def _link_folder(link, target):
    """文件夹链接；Windows 上建目录联接（不要管理员权限，也正是 `is_symlink` 认不出的那种）。"""
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("where", ["inside", "root", "holder"])
def test_restoring_never_deletes_through_a_folder_link(project, tmp_path, where):
    used = pr.create(project)
    outside = tmp_path / "outside"
    (outside / used.root.name).mkdir(parents=True)
    (outside / "keep.txt").write_text("mine", encoding="utf-8")
    (outside / used.root.name / "keep.txt").write_text("mine", encoding="utf-8")
    place = {"inside": used.root / "link", "root": used.root, "holder": used.root.parent}[where]
    if where != "inside":
        shutil.move(place, tmp_path / "moved")
    _link_folder(place, outside)
    with pytest.raises(pr.ReplicaUnavailable):
        pr.restore(used)
    assert (outside / "keep.txt").exists()
    assert (outside / used.root.name / "keep.txt").exists()


def test_restoring_refuses_a_folder_that_is_not_ours(project, tmp_path):
    used = pr.create(project)
    with pytest.raises(ValueError):
        pr.restore(dataclasses.replace(used, home=tmp_path))
    assert (used.root / "fig.py").exists()


def test_a_folder_junction_counts_as_a_link_on_every_python():
    """`DirEntry.is_junction` 3.12 才有，3.10 / 3.11 也得认出来；OneDrive 的普通文件也带重解析点，不能算。"""

    class Entry:
        def __init__(self, tag):
            self.tag = tag

        def stat(self, *, follow_symlinks):
            assert follow_symlinks is False
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_reparse_tag=self.tag)

    assert pr._is_link(Entry(0xA0000003))
    assert not pr._is_link(Entry(0x9000001A)) and not pr._is_link(Entry(0))


def test_reusing_a_copy_never_follows_a_replaced_root(project, tmp_path):
    """脚本把副本根换成了链接：交还后再备，不能跟过去删，也不能把那里当副本用。"""
    first = pr.create(project)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("mine", encoding="utf-8")
    shutil.move(first.root, tmp_path / "moved")
    _link_folder(first.root, outside)
    pr.release(first)
    second = pr.create(project)
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert second.root != first.root and _tree(second.root) == _tree(project)


def test_an_unused_rerun_mark_does_not_reach_the_next_run(project):
    again = pr.restore(pr.create(project))
    mark = again.holder / figcapture.COPY_RESTORED_FILE
    assert mark.exists()
    pr.release(again)
    assert pr.create(project).root == again.root and not mark.exists()


def test_windows_change_time_uses_the_same_clock_as_the_other_times():
    """它从 1601 年起、每格 100 纳秒；不换算就和别的时间比不了，「刚动过就重拷」不起作用。"""
    from tavotto.engine import winchangetime

    assert winchangetime.to_unix_ns(116444736000000000 + 10_000_000) == 1_000_000_000
    assert winchangetime.to_unix_ns(0) == 0


@pytest.mark.skipif(os.name != "nt", reason="只有 Windows 有这个时间")
def test_a_file_just_written_has_a_change_time_near_now(tmp_path):
    from tavotto.engine import winchangetime

    (tmp_path / "a.csv").write_text("1", encoding="utf-8")
    now = time.time_ns()
    for changed in (
        winchangetime.of_file(tmp_path / "a.csv"),
        winchangetime.of_directory(tmp_path)["a.csv"],
    ):
        assert abs(now - changed) < 60 * 10**9
