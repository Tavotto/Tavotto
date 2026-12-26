"""放不成的每一种原因 × 清单写没写成 × 什么时候断掉：脚本的结果要么在项目里，要么另存在旁边，要么副本还在（ADR 0255）。

这张表按**结果**断言，不管代码走了哪条分支：以后新增一种失败，只要丢了文件这里就红。新的原因加进 `REASONS`。"""
# ruff: noqa: F811 — 共用 test_replica_putback 的夹具，参数名就是夹具名

from __future__ import annotations

import json
import shutil

import pytest

from tavotto.engine import projectreplica as pr, replicaputback as rp, writejournal
from test_replica_putback import proj, put  # noqa: F401 — 夹具

NEW, OLD = "S: a brand new result", "S: a rewritten result"


class PowerCut(BaseException):
    """进程当场没了：什么收尾都不会跑。"""


def _raise(exc):
    def boom(*_a, **_k):
        raise exc

    return boom


def _full(m, _proj):
    m.setattr(rp, "_stage", _raise(OSError(28, "disk full")))


def _busy(m, _proj):
    m.setattr(rp.os, "replace", _raise(PermissionError(13, "in use")))
    m.setattr(rp.atomicio, "publish_file_if_absent", _raise(PermissionError(13, "in use")))


def _no_backup(m, _proj):
    m.setattr(rp._Backups, "keep", _raise(OSError(28, "disk full")))


def _outside(m, _proj):
    m.setattr(rp, "_contained", lambda *_a: False)


def _check_fails(m, _proj):
    m.setattr(rp, "_contained", _raise(PermissionError(13, "no access")))


def _look_fails(m, _proj):
    m.setattr(rp, "_now", _raise(OSError(5, "I/O error")))


def _user_edited_and_full(m, root):
    put(root, "old.csv", "USER")
    _full(m, root)


def _user_file_in_the_way(m, root):
    """该放文件夹的地方有用户的同名文件，旁边也放不进去。"""
    if not (root / "out").is_file():
        shutil.rmtree(root / "out", ignore_errors=True)
        put(root, "out", "USER")
    _full(m, root)


def _walk_fails(m, _proj):
    m.setattr(rp, "_walk", _raise(OSError(5, "I/O error")))


def _journal_fails(m, _proj):
    m.setattr(rp, "_lands", _raise(OSError(5, "I/O error")))


def _lock_fails(m, _proj):
    m.setattr(rp, "_project_lock", _raise(OSError(5, "I/O error")))


def _breaks_half_way(m, _proj):
    m.setattr(rp, "_place", _raise(OSError(5, "I/O error")))


def _unplugged(m, root):
    real = type(root).is_dir
    m.setattr(type(root), "is_dir", lambda self, **k: self != root and real(self, **k))


#: 名字 → 怎么造出来
REASONS = {
    "磁盘满": _full,
    "目标被占用": _busy,
    "备份写不成": _no_backup,
    "目标在项目外（外链）": _outside,
    "查范围时出错": _check_fails,
    "查目标时出错": _look_fails,
    "用户改过，另存也写不成": _user_edited_and_full,
    "文件夹位置被占，另存也写不成": _user_file_in_the_way,
    "副本列不出": _walk_fails,
    "记账读不出": _journal_fails,
    "取不到项目锁": _lock_fails,
    "放到一半出错": _breaks_half_way,
    "项目不在": _unplugged,
}
#: 什么时候断掉
WHENS = ("运行中", "关闭后重启", "放到一半崩溃")


def _texts(root):
    return {p.read_text(encoding="utf-8") for p in root.rglob("*") if p.is_file()}


def where(project, text) -> str:
    """`text` 现在在哪；哪都没有就是丢了。"""
    if project.exists():
        for path in project.rglob("*"):
            if path.is_file() and path.read_text(encoding="utf-8") == text:
                return "另存" if "_script" in str(path.relative_to(project)) else "项目"
    copies = [h for h in pr.base_dir().iterdir() if (h / writejournal.RUN_FILE).exists()]
    return "副本" if any(text in _texts(h) for h in copies) else "丢了"


def restart(m, replica):
    """新进程：内存里的都没了，再清理一次。"""
    for table in (rp._ours, rp._kept, rp._late, pr._idle):
        table.clear()
    holder = replica.root.parent
    if holder.exists() and not holder.name.startswith("999999999"):
        left = holder.with_name("999999999-" + holder.name.partition("-")[2])
        holder.rename(left)
        replica.root = left / replica.root.name
    m.setattr(pr.procalive, "pid_alive", lambda pid: False)
    pr.sweep(rp.recover)


def cell(monkeypatch, project, reason, when, manifest, native):
    """走一格，回 `[(哪一步, 新文件在哪, 改写过的在哪)]`。"""
    seen = []

    def look(step):
        seen.append((step, where(project, NEW), where(project, OLD)))

    replica = pr.create(project)
    rp.start(replica, relative_lands=True, native=native)
    put(replica.root, "out/new.csv", NEW)
    put(replica.root, "old.csv", OLD)
    # 改写已有的那个有记账；新的那个是子进程写的，没有
    (replica.root.parent / writejournal.JOURNAL_FILE).write_text(
        json.dumps(["w", "old.csv", True]) + "\n", encoding="utf-8"
    )
    if when == "放到一半崩溃":
        with monkeypatch.context() as m:
            if not manifest:
                m.setattr(rp, "_remember", _raise(OSError(28, "disk full")))
            m.setattr(rp, "_place", _raise(PowerCut()))
            with pytest.raises(PowerCut):
                rp.put_back(replica, completed=True)
    with monkeypatch.context() as m:
        REASONS[reason](m, project)
        if when != "放到一半崩溃":
            with monkeypatch.context() as writing:
                if not manifest:
                    writing.setattr(rp, "_remember", _raise(OSError(28, "disk full")))
                report = rp.put_back(replica, completed=True)
                # 原生运行没有记账可读
                said = report.failed or report.locked
                assert said or (reason == "记账读不出" and native), "没放成要说得出来"
                look("放回")
                rp.keep_unsaved(replica)
                pr.release(replica)
                look("交还")
        if when == "运行中":
            run_next(project)
            look("又跑了一次别的")
        else:
            for step in ("重启", "再重启"):  # 原因还在：试多少次都不能丢
                restart(m, replica)
                look(step)
    restart(monkeypatch, replica)
    look("原因没了")
    return seen


def run_next(project):
    """同一个项目接着跑别的脚本：不许拿还有结果的副本当底子。"""
    other = pr.create(project)
    put(other.root, "other.csv", "unrelated")
    pr.release(other)


@pytest.fixture
def ready(proj):
    put(proj, "out/kept.csv", "K")
    return proj


@pytest.mark.parametrize("native", [False, True], ids=["safe", "native"])
@pytest.mark.parametrize("manifest", [True, False], ids=["list", "nolist"])
@pytest.mark.parametrize("when", range(len(WHENS)))
@pytest.mark.parametrize("reason", range(len(REASONS)))
def test_a_result_is_always_somewhere(ready, monkeypatch, reason, when, manifest, native):
    seen = cell(monkeypatch, ready, list(REASONS)[reason], WHENS[when], manifest, native)
    assert not [row for row in seen if "丢了" in row], seen
    # 原因没了就要真的放回去，不能只是一直留着
    assert "副本" not in seen[-1], seen


def test_a_target_that_is_never_allowed_is_told_once_and_counted(ready, monkeypatch):
    """目标一直不许放（外链）：副本留着，受上限约束，只提醒一次。"""
    monkeypatch.setattr(pr, "KEEP_UNSAVED", 2)
    _outside(monkeypatch, ready)
    copies = []
    for _ in range(4):
        replica = pr.create(ready)
        rp.start(replica, relative_lands=True, native=False)
        put(replica.root, "new.csv", NEW)
        copies.append(replica)
    restart(monkeypatch, copies[0])  # 崩溃后第一次启动：四份都救，说一次
    assert rp.take_late(ready) == ["new.csv"]
    assert len(list(pr.base_dir().iterdir())) == 2
    restart(monkeypatch, copies[0])
    assert rp.take_late(ready) == []


def test_what_is_deliberately_not_placed_is_not_an_unsaved_result(ready):
    """决定不放的：改写已有的脚本、没跑完时改写已有文件。不提醒，也不为它们留副本。"""
    for completed in (True, False):
        replica = pr.create(ready)
        rp.start(replica, relative_lands=True, native=False)
        put(replica.root, "run.py", "# rewritten")
        if not completed:
            put(replica.root, "old.csv", "half")
        assert rp.put_back(replica, completed=completed) == rp.Report()
        assert not replica.unsaved and not replica.unsure


def test_a_finished_result_still_owed_survives_a_failing_exit(ready, monkeypatch):
    """脚本跑完时没放成的改写，进程随后以非零退出：它仍是跑完的结果，不是半截。"""
    replica = pr.create(ready)
    rp.start(replica, relative_lands=True, native=True)
    put(replica.root, "old.csv", OLD)
    with monkeypatch.context() as m:
        _full(m, ready)
        rp.put_back(replica, completed=True, final=False)
    assert rp.put_back(replica, completed=False).written == ["old.csv"]
    assert where(ready, OLD) == "项目"


def test_a_second_run_in_the_same_copy_is_recovered_too(ready, monkeypatch):
    """上一遍放完的标记不许挡住这一遍；上一遍放过、用户删掉的也不许又冒出来。"""
    replica = pr.create(ready)
    rp.start(replica, relative_lands=True, native=False)
    put(replica.root, "first.csv", "1")
    rp.put_back(replica, completed=True)
    (ready / "first.csv").unlink()
    rp.run_again(replica)
    put(replica.root, "second.csv", "2")
    restart(monkeypatch, replica)
    assert (ready / "second.csv").exists() and not (ready / "first.csv").exists()


@pytest.mark.parametrize("native", [False, True])
def test_a_lost_list_never_overwrites_the_original(ready, monkeypatch, native):
    """跑完了，没放成，清单也没写成：改写过的已有文件另存在旁边，不盖原件；没动过的、脚本源码不管。"""
    replica = pr.create(ready)
    rp.start(replica, relative_lands=True, native=native)
    put(replica.root, "old.csv", OLD)
    put(replica.root, "run.py", "# rewritten")
    with monkeypatch.context() as m:
        _full(m, ready)
        m.setattr(rp, "_remember", _raise(OSError(28, "disk full")))
        rp.put_back(replica, completed=True)
    restart(monkeypatch, replica)
    texts = {p.name: p.read_text(encoding="utf-8") for p in ready.iterdir() if p.is_file()}
    assert texts == {"old.csv": "O", "old_script.csv": OLD, "data.csv": "D", "run.py": "# script"}
    assert not replica.root.exists()


def test_a_leftover_script_that_ends_later_is_kept_too(ready, monkeypatch):
    """强杀后脚本还在写，等它结束再找回：那时放不成的一样不删，并进同一个上限；能放了就放好。"""
    monkeypatch.setattr(pr, "ORPHAN_POLL_S", 0)
    monkeypatch.setattr(pr, "KEEP_UNSAVED", 1)
    holders = []
    for _ in range(2):
        replica = pr.create(ready)
        rp.start(replica, relative_lands=True, native=False)
        put(replica.root, "out/new.csv", NEW)
        holders.append(replica.root.parent)
    with monkeypatch.context() as m:
        _full(m, ready)
        pr._clear_when_done([*holders], rp.recover, [])
        assert where(ready, NEW) == "副本"
        assert sum(h.exists() for h in holders) == 1
        assert rp.take_late(ready) == ["out/new.csv"]
    pr._clear_when_done([h for h in holders if h.exists()], rp.recover, [])
    assert where(ready, NEW) == "项目"
    assert not any(h.exists() for h in holders)
