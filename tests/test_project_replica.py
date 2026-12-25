"""运行用的项目副本（ADR 0255 第一期）：完整、独立、够不着就不用。"""

from __future__ import annotations

import dataclasses
import os
import shutil
import stat
from types import SimpleNamespace

import pytest

from tavotto.engine import projectcopy, projectreplica as pr


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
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
    assert set(a.baseline) == {"fig.py", os.path.join("sub", "data.csv")}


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
    real = pr.shutil.copy2

    def copy_then_edit(src, dst, **kw):
        real(src, dst, **kw)
        # 只在它自己拷完之后改：别的线程还在拷它时，Windows 不让写
        if os.path.basename(src) == "data.csv":
            (project / "sub" / "data.csv").write_text("edited meanwhile", encoding="utf-8")

    monkeypatch.setattr(pr.shutil, "copy2", copy_then_edit)
    _refused(project, pr.REASON_CHANGED)


def test_a_data_folder_inside_the_project_means_no_replica(project, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(project / "data"))
    _refused(project, pr.REASON_FAILED)


def test_paths_in_reports_point_back_to_the_project(project):
    r = pr.create(project)
    assert r.to_project(f'File "{r.root / "fig.py"}"') == f'File "{r.project / "fig.py"}"'


def test_discard_removes_only_its_own_replica(project, tmp_path):
    a, b = pr.create(project), pr.create(project)
    a.discard()
    assert not a.root.exists() and b.root.exists() and project.exists()
    with pytest.raises(ValueError):
        pr.Replica(project, project, {}, pr.base_dir()).discard()
    assert project.exists()


@pytest.mark.parametrize("value,on", [("", False), ("0", False), ("1", True), ("on", True)])
def test_the_switch_is_off_by_default(monkeypatch, value, on):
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
