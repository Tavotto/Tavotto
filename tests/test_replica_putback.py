"""把副本里的结果放回原项目（ADR 0255 第三期）：用户的改动从不覆盖，今天不落盘的也不落。"""

from __future__ import annotations

import json
import os
import shutil
import time

import pytest

from tavotto.engine import (
    atomicio,
    pool,
    projectreplica as pr,
    replicaputback as rp,
    workerd_client,
    writejournal,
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
        (replica.root.parent / writejournal.JOURNAL_FILE).write_text(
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
    (replica.root.parent / writejournal.JOURNAL_FILE).write_text(
        "".join(json.dumps(["w", n.replace("/", os.sep), True]) + "\n" for n in names),
        encoding="utf-8",
    )
    if half_way:
        real = rp._place
        monkeypatch.setattr(rp, "_place", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            rp.put_back(replica, completed=True, allowed=allowed)
        monkeypatch.setattr(rp, "_place", real)
    rp.recover(replica.root.parent)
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
    assert rp.recover(replica.root.parent) is None
    assert not (proj / "a.csv").exists()


def test_killed_mid_run_recovers_only_new_files(proj):
    replica = pr.create(proj)
    rp.start(replica, relative_lands=True, native=False)
    put(replica.root, "a.csv", "S")
    put(replica.root, "old.csv", "half")
    put(replica.root, "fig.png", "S")
    rows = [["w", "a.csv", True], ["w", "old.csv", True], ["w", "fig.png", False]]
    (replica.root.parent / writejournal.JOURNAL_FILE).write_text(
        "".join(json.dumps(r) + "\n" for r in rows) + '["w", "tru', encoding="utf-8"
    )
    assert rp.recover(replica.root.parent).written == ["a.csv"]
    assert got(proj, "old.csv") == "O" and not (proj / "fig.png").exists()


def test_a_deleted_project_is_not_recreated(proj):
    _, report = run(proj, lambda c: put(c, "a.csv", "S"), shutil.rmtree)
    assert report == rp.Report() and not proj.exists()


def test_old_backups_are_pruned(proj, tmp_path, monkeypatch):
    monkeypatch.setattr(rp, "KEEP_BACKUPS", 2)
    for text in ("1", "22", "333", "4444"):
        run(proj, lambda c, t=text: put(c, "old.csv", t))
    (root,) = (tmp_path / "data" / rp.BACKUP_DIRNAME).iterdir()
    assert sorted(got(d, "old.csv") for d in root.iterdir()) == ["22", "333"]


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
    (replica.root.parent / writejournal.JOURNAL_FILE).write_text(
        json.dumps(["w", rel, True]) + "\n", encoding="utf-8"
    )
    rp.recover(replica.root.parent)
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
        journal = (w.replica.root.parent / writejournal.JOURNAL_FILE).read_text(encoding="utf-8")
    finally:
        w.shutdown()
    assert got(proj, "fit.csv") == "second"
    assert not (proj / "only_first.csv").exists() and "only_first" not in journal
