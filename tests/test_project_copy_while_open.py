"""刚打开项目、后台还在备副本时用户就动手（ADR 0255）：写回、改脚本、导出、关闭、切换都照常，不留残缺副本。

别的用例里「打开项目」会等副本备完（`conftest._project_copy_is_ready_when_open_returns`），并行只在这里和
`test_project_replica.py` 里考。先后顺序全用闸门定死，不靠睡多久。
"""

from __future__ import annotations

import errno
import os
import shutil
import threading
from pathlib import Path

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import pool, projectreplica as pr, workdir
from test_script_edit import _committed, needs_worker
from test_write_back import _figs, _pair, _use, client  # noqa: F401 — client 是夹具

pytestmark = pytest.mark.background_project_copy


class _Held:
    """后台复制到 `name` 时停在 `at`（before 还没拷 / half 拷了一半 / after 刚拷完），`finish()` 才往下走。"""

    def __init__(self, monkeypatch, name: str, at: str):
        self.reached, self.go, self.threads = threading.Event(), threading.Event(), []
        real_copy, real_prepare = pr._copy_file, pr.prepare

        def copy(src, dst):
            if os.path.basename(src) != name or self.reached.is_set():
                return real_copy(src, dst)
            if at == "before":
                self._stop()
                return real_copy(src, dst)
            real_copy(src, dst)
            old = Path(dst).read_bytes()
            if at == "half":
                Path(dst).write_bytes(old[: len(old) // 2])
            self._stop()
            Path(dst).write_bytes(old)

        def prepare(*args, **kwargs):
            thread = real_prepare(*args, **kwargs)
            if thread is not None:
                self.threads.append(thread)
            return thread

        monkeypatch.setattr(pr, "_copy_file", copy)
        monkeypatch.setattr(pr, "prepare", prepare)

    def _stop(self):
        self.reached.set()
        assert self.go.wait(60), "用例没有放行"

    def wait_reached(self):
        assert self.reached.wait(30), "后台没有开始复制，这条用例就没考到并行"
        assert self.threads[0].is_alive()

    def finish(self):
        self.go.set()
        for thread in self.threads:
            thread.join(30)
            assert not thread.is_alive()


@pytest.fixture
def held(monkeypatch, tmp_path):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    monkeypatch.setattr(pr, "_idle", [])
    made = []

    def hold(name, at):
        made.append(_Held(monkeypatch, name, at))
        return made[-1]

    yield hold
    for one in made:
        one.finish()


def _holders():
    return list(pr.base_dir().iterdir()) if pr.base_dir().exists() else []


def _assert_only_whole_copies():
    """留在磁盘上的都是备完、可再用的那几份；没有拷了一半的目录。"""
    assert sorted(_holders()) == sorted(r.holder for r in pr._idle)
    for replica in pr._idle:
        for rel, (source, _mine) in replica.synced.items():
            assert (replica.root / rel).stat().st_size == source[0]


def _write_back(http, figs, tmp_path, monkeypatch):
    originals = {n: (figs / n).read_bytes() for n in ("Fig1.pdf", "Fig1.png")}
    _use(monkeypatch, *_pair(figs, tmp_path))
    resp = http.post("/api/engine/update_source", json={"id": "Fig1.pdf", "patches": []})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert (figs / "Fig1.pdf").read_bytes() == b"NEW-pdf"
    assert (figs / "Fig1.png").read_bytes() == b"NEW-png"
    saved = {p.name: p.read_bytes() for p in Path(body["backup_dir"]).iterdir()}
    assert originals.items() <= saved.items(), "备份要与写回前逐字节一致"


@pytest.mark.parametrize("at", ["before", "half", "after"])
def test_writing_figures_back_while_the_copy_is_being_made(
    client,  # noqa: F811
    tmp_path,
    monkeypatch,
    held,
    at,
):
    copying = held("Fig1.pdf", at)
    figs = _figs(tmp_path)
    copying.wait_reached()
    _write_back(client, figs, tmp_path, monkeypatch)
    copying.finish()
    _assert_only_whole_copies()
    replica = pr.create(figs)  # 之后的运行
    assert (replica.root / "Fig1.pdf").read_bytes() == b"NEW-pdf"
    assert (replica.root / "Fig1.png").read_bytes() == b"NEW-png"
    pr.release(replica)


@needs_worker
@pytest.mark.parametrize("at", ["before", "half", "after"])
def test_a_script_saved_while_the_copy_is_being_made_is_the_one_that_runs(
    client,  # noqa: F811
    tmp_path,
    held,
    at,
):
    """改脚本、存脚本时后台正拷着旧脚本：之后跑的是新脚本，不是写回前拷的，也不是拷了一半的。"""
    copying = held("fig.py", at)
    root = tmp_path / "figs"
    root.mkdir()
    (root / "fig.py").write_text("raise SystemExit('写回前的旧脚本')\n", encoding="utf-8")
    m.open_project(str(root))
    copying.wait_reached()
    original, listed = _committed(client, root, tmp_path)
    store = m._script_store(m.current_ctx())
    for base in (store.project_dir, store.mirror_dir):
        assert original in [p.read_bytes() for p in (base / listed["id"]).iterdir() if p.is_file()]
    edited = (root / "fig.py").read_bytes()
    assert edited != original
    copying.finish()
    _assert_only_whole_copies()
    workdir.set_mode(root, workdir.MODE_SANDBOX)
    worker, resp = pool.build("fig.py", str(root), "__main__")
    try:
        assert "fig" in (resp.get("stems") or {})
        assert worker.replica is not None, "这次运行用的确实是副本"
        assert (worker.replica.root / "fig.py").read_bytes() == edited
        assert "[value] v=3" in worker._log_tail()
    finally:
        pool.shutdown_all(str(root), wait=True)


@pytest.mark.parametrize("at", ["before", "half", "after"])
def test_exporting_while_the_copy_is_being_made(client, tmp_path, held, at):  # noqa: F811
    copying = held("Fig1.pdf", at)
    figs = _figs(tmp_path)
    copying.wait_reached()
    resp = client.post(
        "/api/export",
        json={
            "scope": "original",
            "formats": ["pdf"],
            "filename": "out",
            "original": {"figure_id": "Fig1.pdf", "overrides": []},
        },
    )
    body = resp.get_json()
    assert resp.status_code == 200, body
    with (
        pymupdf.open(Path(body["export_dir"]) / body["files"][0]["name"]) as out,
        pymupdf.open(figs / "Fig1.pdf") as source,
    ):
        assert [p.rect for p in out] == [p.rect for p in source]
    copying.finish()
    _assert_only_whole_copies()
    replica = pr.create(figs)
    assert (replica.root / "Fig1.pdf").read_bytes() == (figs / "Fig1.pdf").read_bytes()
    pr.release(replica)


@pytest.mark.parametrize("at", ["before", "half", "after"])
def test_closing_the_project_while_the_copy_is_being_made(client, tmp_path, held, at):  # noqa: F811
    copying = held("Fig1.pdf", at)
    figs = _figs(tmp_path)
    copying.wait_reached()
    resp = client.post("/api/projects/close", json={"id": m._project_id(figs.resolve())})
    assert resp.status_code == 200 and resp.get_json()["ok"] is True
    copying.finish()
    assert _holders() == [] and pr._idle == []
    assert (figs / "Fig1.pdf").exists()


@pytest.mark.parametrize("at", ["before", "half", "after"])
def test_switching_projects_while_the_copy_is_being_made(client, tmp_path, held, at):  # noqa: F811
    """A 还在备就切到 B、再切回来：两边都打得开，最后各留一份完整的。"""
    copying = held("Fig1.pdf", at)
    figs = _figs(tmp_path)
    copying.wait_reached()
    other = tmp_path / "other"
    other.mkdir()
    (other / "b.py").write_text("print(2)", encoding="utf-8")
    for path in (other, figs):
        resp = client.post("/api/projects/open", json={"path": str(path)})
        assert resp.status_code == 200, resp.get_json()
    copying.finish()
    _assert_only_whole_copies()
    assert sorted(r.project.name for r in pr._idle) == ["figs", "other"]


FAILURES = {
    "disk-full": OSError(errno.ENOSPC, "No space left on device"),
    "no-permission": PermissionError(errno.EACCES, "Permission denied"),
}


@needs_worker
@pytest.mark.parametrize("why", FAILURES)
def test_a_copy_that_fails_halfway_disturbs_nothing(client, tmp_path, monkeypatch, held, why):  # noqa: F811
    """复制到一半磁盘满 / 没有权限：打开与写回都不受影响，运行改为直接读原项目，不留残缺目录。"""
    failed = []

    def broken(src, dst):
        Path(dst).write_bytes(Path(src).read_bytes()[:3])
        failed.append(src)
        raise FAILURES[why]

    monkeypatch.setattr(pr, "_copy_file", broken)
    copying = held("没有这个文件", "before")  # 只借它收线程：每次复制都直接失败
    figs = _figs(tmp_path)
    assert len(copying.threads) == 1
    copying.finish()
    assert failed, "复制没有真的失败过，这条用例就没考到"
    assert _holders() == [] and pr._idle == []
    with monkeypatch.context() as patched:
        _write_back(client, figs, tmp_path, patched)
    (figs / "plain.py").write_text(
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nfig.savefig('plain.png')\n",
        encoding="utf-8",
    )
    workdir.set_mode(figs, workdir.MODE_SANDBOX)
    worker, resp = pool.build("plain.py", str(figs), "__main__")
    try:
        assert "plain" in (resp.get("stems") or {})
        assert worker.replica is None
    finally:
        pool.shutdown_all(str(figs), wait=True)
    assert _holders() == []


def test_a_full_disk_noticed_beforehand_makes_no_copy(client, tmp_path, monkeypatch, held):  # noqa: F811
    """先看装不装得下：装不下就一个文件都不拷，写回照常。"""
    usage = shutil.disk_usage(tmp_path)
    copying = held("没有这个文件", "before")
    monkeypatch.setattr(pr, "shutil", _TinyDisk(usage))
    figs = _figs(tmp_path)
    copying.finish()
    assert len(copying.threads) == 1 and _holders() == [] and pr._idle == []
    _write_back(client, figs, tmp_path, monkeypatch)


class _TinyDisk:
    def __init__(self, usage):
        self._usage = usage

    def disk_usage(self, _path):
        return self._usage._replace(free=0)

    def __getattr__(self, name):
        return getattr(shutil, name)
