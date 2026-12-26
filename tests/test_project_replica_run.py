"""真运行进程跑在独立副本上（ADR 0255 第一期）：身份仍是原项目，副本活到进程退出。"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from tavotto.engine import (
    declaredinputs,
    execspec,
    inputbroker,
    inputremap,
    pathignore,
    pool,
    projectreplica as pr,
    runenv,
    scriptinput,
    texdiag,
    workdir,
    workerd_client,
)
from test_worker_overlay import WORKER_PY, needs_worker

SCRIPT = """\
import os
import matplotlib.pyplot as plt
import helper
HERE = os.path.dirname(os.path.abspath(__file__))
v = [float(x) for x in open(os.path.join(HERE, "data.csv"))]
fig, ax = plt.subplots()
ax.plot(v)
ax.set_title(helper.T)
fig.savefig(os.path.join(HERE, "fig.png"))
"""


@pytest.fixture(params=["python", "workerd"])
def project(tmp_path, monkeypatch, request):
    """同一批用例在两条控制面上各跑一遍。"""
    monkeypatch.setattr(pr, "_idle", [])
    if request.param == "workerd":
        if not workerd_client.find_workerd():
            pytest.skip("没有 workerd 可执行文件")
    else:
        monkeypatch.setenv("TAVOTTO_WORKERD", "0")
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", str(WORKER_PY))
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "fig.py").write_text(SCRIPT, encoding="utf-8")
    (root / "helper.py").write_text('T = "hello"\n', encoding="utf-8")
    (root / "data.csv").write_bytes(b"1\n3\n2\n")  # 逐字节：用例要核摘要
    (root / "fig.png").write_bytes(b"old")
    yield root
    pool.shutdown_all(wait=True)


def _plane():
    return pool.WorkerdWorker if workerd_client.find_workerd() else pool.EngineWorker


def _worker(root, tmp_path, name):
    return _plane()("fig.py", str(root), "__main__", base_dir=tmp_path / name)


@needs_worker
def test_the_run_uses_a_copy_but_reports_the_project(project, tmp_path):
    w = _worker(project, tmp_path, "w")
    try:
        resp = w.ensure_built()
        assert w.replica is not None
        assert w.spec.project_root == str(project), "身份仍是原项目"
        text = json.dumps(resp, ensure_ascii=False)
        assert w.replica.token not in text, "副本路径不外露"
        assert "data.csv" in text, "输入照旧认得出"
        assert (project / "fig.png").read_bytes() == b"old"
    finally:
        w.shutdown()
    assert [r.root for r in pr._idle] == [w.replica.root], "进程退出后交还，等下次增量同步"


@needs_worker
def test_two_open_figures_do_not_share_a_copy(project, tmp_path):
    a = _worker(project, tmp_path, "a")
    try:
        a.ensure_built()
        (project / "data.csv").write_text("9\n9\n", encoding="utf-8")
        b = _worker(project, tmp_path, "b")
        try:
            b.ensure_built()
            assert (a.replica.root / "data.csv").read_text(encoding="utf-8") == "1\n3\n2\n"
            assert (b.replica.root / "data.csv").read_text(encoding="utf-8") == "9\n9\n"
        finally:
            b.shutdown()
        assert a.replica.root.exists()
    finally:
        a.shutdown()


@needs_worker
def test_a_script_error_points_at_the_project_file(project, tmp_path):
    (project / "fig.py").write_text("raise ValueError(__file__)\n", encoding="utf-8")
    w = _worker(project, tmp_path, "e")
    try:
        with pytest.raises(pool.WorkerError) as err:
            w.ensure_built()
        shown = f"{err.value} {err.value.traceback_text}"
        assert str(project / "fig.py") in shown and w.replica.token not in shown
    finally:
        w.shutdown()


def _built_for_another_python(folder):
    """`folder` 里放一个包，它的编译扩展是为别的 Python 小版本编的。"""
    (folder / "elsewhere").mkdir(parents=True)
    (folder / "elsewhere" / "__init__.py").write_text("from . import _native\n", encoding="utf-8")
    (folder / "elsewhere" / "_native.cpython-38-x86_64-linux-gnu.so").write_bytes(b"")


@needs_worker
@pytest.mark.parametrize("where, shown", [("libs", "libs"), ("", None)], ids=["folder", "root"])
def test_a_hard_coded_module_folder_is_still_known_as_the_projects_own(project, where, shown):
    """脚本把写死的项目路径加进 `sys.path`：文件夹照旧按项目内的名字说；项目根自己绝不提议「跳过」。"""
    folder = project / where
    _built_for_another_python(folder)
    script = f"import sys\nsys.path.insert(0, {str(folder)!r})\nimport elsewhere\n"
    (project / "fig.py").write_text(script, encoding="utf-8")
    with pytest.raises(pool.WorkerError) as err:
        pool.build("fig.py", str(project), "__main__")
    fact = (err.value.extra or {}).get("foreign_abi_folder") or {}
    assert fact.get("folder") == shown, err.value


@needs_worker
def test_a_helper_loaded_by_its_hard_coded_path_is_not_an_outside_module(
    project, tmp_path, monkeypatch
):
    outside = tmp_path / "shared"
    for folder, name in ((project / "libs", "inner_mod"), (outside, "outer_mod")):
        folder.mkdir()
        (folder / f"{name}.py").write_text("N = 1\n", encoding="utf-8")
    head = f"import sys\nsys.path[:0] = [{str(project / 'libs')!r}, {str(outside)!r}]\n"
    (project / "fig.py").write_text(
        head + "import inner_mod, outer_mod\n" + SCRIPT, encoding="utf-8"
    )
    seen = []
    monkeypatch.setattr(pool.diagexternal, "note", lambda _root, _script, mods: seen.append(mods))
    w = _worker(project, tmp_path, "m")
    try:
        w.ensure_built()
        assert w.replica is not None
    finally:
        w.shutdown()
    assert [os.path.basename(p) for p in seen[-1]] == ["outer_mod.py"]


@needs_worker
def test_a_save_that_fails_in_tex_is_retried_like_any_other(project, tmp_path):
    """存图时 LaTeX 出错有专用的错误码；换了码也照样按「只登记不抛」重跑一次，脚本后面的部分才跑得到。"""
    log = tmp_path / "runs.txt"
    script = (
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\n"
        "ax.set_title(r'\\nosuchcommand', usetex=True)\nfig.savefig('fig.png')\n"
        f"open({str(log)!r}, 'a').write('past the save\\n')\n"
    )
    (project / "fig.py").write_text(script, encoding="utf-8")
    with pytest.raises(pool.WorkerError) as err:  # 图本身要 LaTeX，画不出来：与不用副本时一样
        pool.build("fig.py", str(project), "__main__")
    assert err.value.code in texdiag.ERROR_CODES
    assert log.read_text(encoding="utf-8") == "past the save\n"


@needs_worker
def test_a_result_for_a_read_only_folder_is_named_not_lost_silently(project):
    if os.name == "nt" or os.geteuid() == 0:
        pytest.skip("只读文件夹拦不住写入")
    out = project / "out"
    out.mkdir()
    script = "\nopen(os.path.join(HERE, 'out', 'table.csv'), 'w').write('a')\n"
    (project / "fig.py").write_text(SCRIPT + script, encoding="utf-8")
    out.chmod(0o555)
    try:
        w, resp = pool.build("fig.py", str(project), "__main__")
        assert "fig" in resp["stems"]
        assert pool.locked_writes_of_build(w) == ["out/table.csv"]
        assert (w.replica.root / "out" / "table.csv").read_text(encoding="utf-8") == "a"
    finally:
        out.chmod(0o755)


@needs_worker
def test_switched_off_runs_in_the_project(project, tmp_path, monkeypatch):
    monkeypatch.setenv(pr.ENV_SWITCH, "0")
    w = _worker(project, tmp_path, "off")
    try:
        w.ensure_built()
        assert w.replica is None and not pr.base_dir().exists()
    finally:
        w.shutdown()


#: 今天（不用副本）会被拦下、只能改用原生方式重跑的写法
SHAPES = {
    "tmp_then_rename": """fig.savefig("t.png"); os.replace("t.png", "fig.png")
from PIL import Image; Image.open("fig.png").load()""",
    "only_if_exists": """fig.savefig("fig.png")
if not os.path.exists("fig.png"): raise SystemExit(3)""",
    "outside_program": """import subprocess, sys
fig.savefig("fig.png")
subprocess.run([sys.executable, "-c", "from PIL import Image; Image.open('fig.png').load()"], check=True)""",
    "delete_old": """os.remove("fig.png"); assert not os.path.exists("fig.png"); fig.savefig("fig.png")""",
    "write_text": """from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
Path("note.txt").write_text("x"); assert Path("note.txt").read_text() == "x"; fig.savefig("fig.png")""",
    "absolute": """from pathlib import Path
p = Path(__file__).parent / "fig.png"; p.unlink(); fig.savefig(p); assert p.stat().st_size > 100""",
}


def _tree(root):
    return {p.name: p.read_bytes() for p in root.iterdir()}


@needs_worker
@pytest.mark.parametrize("shape", SHAPES)
def test_shapes_that_used_to_be_blocked_just_run(project, tmp_path, shape):
    (project / "fig.py").write_text(
        "import os\nimport matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([1, 2])\n"
        + SHAPES[shape],
        encoding="utf-8",
    )
    before = _tree(project)
    w = _worker(project, tmp_path, "s")
    try:
        resp = w.ensure_built()
        assert "fig" in resp["stems"] or "t" in resp["stems"]
    finally:
        w.shutdown()
    assert _tree(project) == before, "原项目一个字节不变"


@needs_worker
def test_a_hard_coded_path_to_the_project_is_still_guarded(project, tmp_path):
    (project / "fig.py").write_text(
        "import os\nimport matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([1, 2])\n"
        f"os.remove({str(project / 'data.csv')!r})\nfig.savefig({str(project / 'fig.png')!r})\n",
        encoding="utf-8",
    )
    before = _tree(project)
    w = _worker(project, tmp_path, "h")
    try:
        assert "fig" in w.ensure_built()["stems"]
    finally:
        w.shutdown()
    assert _tree(project) == before


@needs_worker
def test_a_retry_after_a_failure_starts_from_the_project_again(project):
    """第一次改动了副本再失败；用户随后改了数据。重试看到的必须是此刻的项目，不是上一次用剩的副本。"""
    (project / "fig.py").write_text(
        "import os\nimport matplotlib.pyplot as plt\n"
        "v = open('data.csv').read()\nos.remove('data.csv')\n"
        "if 'ok' not in v: raise RuntimeError('try again')\n"
        "fig, ax = plt.subplots()\nax.set_title(v)\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    with pytest.raises(pool.WorkerError, match="try again"):
        pool.build("fig.py", str(project), "__main__")
    (project / "data.csv").write_text("ok", encoding="utf-8")
    _w, resp = pool.build("fig.py", str(project), "__main__")
    assert "fig" in resp["stems"]


REACHES_UP = {
    "read": "ys = np.loadtxt(Path(__file__).resolve().parent.parent / 'data' / 'x.csv')",
    "dots": "ys = np.loadtxt(os.path.join(os.path.dirname(__file__), '..', 'data', 'x.csv'))",
    "import": "sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import up_sib; ys = [up_sib.V]",
    "chdir": "os.chdir(Path(__file__).resolve().parent.parent); ys = np.loadtxt('data/x.csv')",
    "write": "ys = [1]; (Path(__file__).resolve().parent.parent / 'data' / 'w.txt').write_text('S')",
    "append": "ys = [1]; open(Path(__file__).resolve().parent.parent / 'data' / 'log.txt', 'a').write('S')",
    # 看源码认不出来，靠兜底
    "hidden-write": "ys = [1]; up = getattr(Path(__file__).resolve().parent, 'par' + 'ent') / 'data2'; "
    "up.mkdir(); (up / 'w.txt').write_text('S')",
}


@needs_worker
@pytest.mark.parametrize("how", REACHES_UP)
def test_scripts_that_use_the_folder_above_work_and_lose_nothing(project, how):
    above = project.parent
    (above / "data").mkdir()
    (above / "data" / "x.csv").write_text("7\n8\n", encoding="utf-8")
    (above / "data" / "log.txt").write_text("U", encoding="utf-8")
    (above / "up_sib.py").write_text("V = 5\n", encoding="utf-8")
    (project / "fig.py").write_text(
        "import os, sys\nfrom pathlib import Path\nimport numpy as np\nimport matplotlib.pyplot as plt\n"
        f"{REACHES_UP[how]}\nfig, ax = plt.subplots()\nax.plot(ys)\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    _w, resp = pool.build("fig.py", str(project), "__main__")
    assert "fig" in resp["stems"]
    written = {"write": ("data/w.txt", "S"), "append": ("data/log.txt", "US")}
    written["hidden-write"] = ("data2/w.txt", "S")
    if how in written:
        name, text = written[how]
        assert (above / name).read_text(encoding="utf-8") == text


@needs_worker
def test_results_written_three_levels_up_through_a_helper_reach_the_user(project):
    """路径经函数参数传递，看源码认不出来：两个脚本同时跑，结果都到真正的那一级，谁也不盖谁。"""
    top = project.parent / "top"
    deep = top / "mid" / "deep"
    deep.mkdir(parents=True)
    for n in ("1", "2"):
        (deep / f"fig{n}.py").write_text(
            "from pathlib import Path\nimport matplotlib.pyplot as plt\n"
            "def destination(script):\n    return script.resolve().parent.parent.parent / 'results'\n"
            "out = destination(Path(__file__))\nout.mkdir(exist_ok=True)\n"
            f"(out / 'result.csv').write_text({n!r})\n"
            f"fig, ax = plt.subplots()\nax.plot([1, 2])\nfig.savefig('fig{n}.png')\n",
            encoding="utf-8",
        )
    with ThreadPoolExecutor(2) as threads:
        built = list(
            threads.map(
                lambda n: pool.build(f"fig{n}.py", str(deep), "__main__"), ("1", "2"), timeout=120
            )
        )
    assert all(w.replica is not None for w, _ in built), "这种写法认不出来，用的是副本"
    texts = sorted(p.read_text(encoding="utf-8") for p in (top / "results").iterdir())
    assert texts == ["1", "2"]
    assert not (pr.base_dir() / "results").exists()


@needs_worker
def test_a_file_only_reachable_from_the_project_works_the_next_time(project):
    """看源码认不出来、又读不到：第一次失败，再运行就不用副本。"""
    (project.parent / "x.csv").write_text("7\n", encoding="utf-8")
    (project / "fig.py").write_text(
        "from pathlib import Path\nimport matplotlib.pyplot as plt\n"
        "up = getattr(Path(__file__).resolve().parent, 'par' + 'ent')\n"
        "v = open(up / 'x.csv').read()\nfig, ax = plt.subplots()\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    with pytest.raises(pool.WorkerError):
        pool.build("fig.py", str(project), "__main__")
    _w, resp = pool.build("fig.py", str(project), "__main__")
    assert "fig" in resp["stems"]


@needs_worker
def test_the_run_process_refuses_to_reuse_a_spent_copy(project, tmp_path):
    (project / "fig.py").write_text("raise RuntimeError('first')\n", encoding="utf-8")
    w = _worker(project, tmp_path, "r")
    try:
        with pytest.raises(pool.WorkerError, match="first"):
            w.ensure_built()
        with pytest.raises(pool.WorkerError) as err:
            w.ensure_built()
        assert err.value.code == "session_dead"
    finally:
        w.shutdown()


WRITES_OVER_ITS_FIGURE = """\
import os
import matplotlib.pyplot as plt
fig, ax = plt.subplots()
ax.plot([1, 2])
fig.savefig("fig.png")
with open("fig.png", "ab") as f: f.write(b"tail")
with open(ORIGINAL, "ab") as f: f.write(b"tail")
assert os.path.getsize("fig.png") > 100
"""


@needs_worker
def test_a_write_back_replay_leaves_the_original_alone(project):
    (project / "fig.py").write_text(
        f"ORIGINAL = {str(project / 'fig.png')!r}\n" + WRITES_OVER_ITS_FIGURE, encoding="utf-8"
    )
    before = _tree(project)
    w = pool.one_shot("fig.py", str(project), "__main__", isolate_writes=[project / "fig.png"])
    try:
        assert "fig" in w.ensure_built()["stems"]
        assert w.replica is not None
    finally:
        pool.discard(w)
    assert _tree(project) == before
    assert len(list(pr.base_dir().iterdir())) == len(pr._idle) == 1, "退出后交还，等下次增量同步"


@needs_worker
def test_a_restricted_run_may_write_in_its_copy_but_not_elsewhere(project, tmp_path, monkeypatch):
    # 系统临时目录一直允许写，而 `tmp_path` 就在里面：给运行进程另指一个
    (tmp_path / "t").mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(tmp_path / "t"))
    # Windows 还固定放行 %LOCALAPPDATA%\\Temp，CI 的 `tmp_path` 就在那下面：不挪走，「外面」其实是允许写的位置
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    outside = tmp_path / "outside.txt"
    body = "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nfig.savefig('fig.png')\nopen('n.txt','w').write('x')\n"
    (project / "fig.py").write_text(body, encoding="utf-8")
    kw = {"write_roots": [str(tmp_path / "allowed")]}
    w = _plane()("fig.py", str(project), "__main__", base_dir=tmp_path / "m1", **kw)
    try:
        assert "fig" in w.ensure_built()["stems"] and w.replica is not None
    finally:
        w.shutdown()
    assert not (project / "n.txt").exists()
    (project / "fig.py").write_text(body + f"open({str(outside)!r},'w')\n", encoding="utf-8")
    w = _plane()("fig.py", str(project), "__main__", base_dir=tmp_path / "m2", **kw)
    try:
        with pytest.raises(pool.WorkerError) as err:
            w.ensure_built()
        assert err.value.code == "write_outside_roots"
    finally:
        w.shutdown()
    assert not outside.exists()


@needs_worker
def test_reopening_a_lost_session_takes_a_new_copy(project, tmp_path):
    """workerd 丢了会话后透明重开 = 再跑一遍脚本：不能沿用上一个进程用过的副本。"""
    if _plane() is pool.EngineWorker:
        pytest.skip("只有 workerd 会透明重开")
    w = _worker(project, tmp_path, "lost")
    try:
        w.ensure_built()
        first = w.replica.root
        w._client.call(
            "close_session", session_id=w._session_id, payload={"force": True}, timeout=10
        )
        w.built = False
        w.ensure_built()
        assert w.replica.root != first and not first.exists()
    finally:
        w.shutdown()
    assert len(list(pr.base_dir().iterdir())) == len(pr._idle) == 1, "退出后交还，等下次增量同步"


TIGHT = """
import matplotlib.pyplot as plt
fig, (a, b) = plt.subplots(1, 2, figsize=(6, 3), layout="tight")
a.plot([0, 1], [0, 1])
a.set_ylabel("Intensity (a.u.) long label")
b.semilogy([1, 10, 100], [1, 100, 1e4])
fig.savefig("a.pdf")
"""


@needs_worker
def test_really_saving_does_not_move_the_axes_of_the_editable_figure(
    project, tmp_path, monkeypatch
):
    """真存盘会让自动布局算一遍；留下它的结果，画布与导出就比原图多排一遍。"""
    (project / "fig.py").write_text(TIGHT, encoding="utf-8")

    def boxes(name):
        w = _worker(project, tmp_path, name)
        try:
            w.ensure_built()
            m = w.export("a", [], str(tmp_path / f"{name}.pdf"), "pdf", 100, data_points=[])
            return [
                e["bbox"] for e in m["draw_manifest"]["elements"] if e["role"] == "axes"
            ], w.replica
        finally:
            w.shutdown()

    copied, replica = boxes("on")
    monkeypatch.setenv(pr.ENV_SWITCH, "0")
    direct, none = boxes("off")
    assert replica is not None and none is None
    assert len(direct) == 2 and copied == direct


@needs_worker
def test_copying_never_holds_the_pool_lock(project, monkeypatch):
    """复制可能要几秒；占着池锁做，别的图的渲染和关停全都得等。"""
    free = []
    real = pr.create

    def create(root, **kw):
        def probe():
            got = pool._lock.acquire(timeout=5)
            free.append(got)
            if got:
                pool._lock.release()

        t = threading.Thread(target=probe)
        t.start()
        t.join()
        return real(root, **kw)

    monkeypatch.setattr(pr, "create", create)
    w, resp = pool.build("fig.py", str(project), "__main__")
    assert resp["stems"] and w.replica is not None
    assert free == [True]


@needs_worker
@pytest.mark.parametrize("edits", [1, 5])
def test_an_edit_between_copying_and_starting_is_not_lost(project, monkeypatch, edits):
    """那一刻会话还没登记，文件变更的作废通知找不到它。一直在变就直接读原项目，不无限重来。"""
    real, made = pr.create, []

    def create(root, **kw):
        replica = real(root, **kw)
        made.append(replica)
        if len(made) <= edits:
            (project / "data.csv").write_text(f"{len(made)}0\n5\n", encoding="utf-8")
        return replica

    monkeypatch.setattr(pr, "create", create)
    w, resp = pool.build("fig.py", str(project), "__main__")
    assert resp["stems"]
    if edits == 1:
        assert len(made) == 2
        assert (w.replica.root / "data.csv").read_text(encoding="utf-8") == "10\n5\n"
    else:
        assert len(made) == 2 and w.replica is None


DEFERRED = """\
import os, shutil, subprocess, sys
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize=(2, 2))
ax.plot([0, 1], [0, 1])
fig.savefig("a.png", dpi=50)
fig.savefig("a.pdf")
READ
fig2, ax2 = plt.subplots()
assert repr(v) == EXPECTED, v
fig2.savefig("out.png")
"""

LOOKS = {
    "open": "v = open('a.png', 'rb').read(4)",
    "pil": "from PIL import Image\nv = Image.open('a.png').size",
    "exists": "v = os.path.exists('a.png') and os.path.exists('a.pdf')",
    "size": "v = os.stat('a.pdf').st_size > 100",
    "list": "v = sorted(n for n in os.listdir('.') if n.startswith('a.'))",
    "glob": "import glob\nv = sorted(glob.glob('a.*'))",
    "pathlib": "from pathlib import Path\nv = sorted(p.name for p in Path().glob('a.*'))",
    "path_exists": "from pathlib import Path\nv = Path('a.png').exists() and Path('a.pdf').is_file()",
    "path_size": "from pathlib import Path\nv = Path('a.pdf').stat().st_size > 100",
    "path_lstat": "from pathlib import Path\nv = Path('a.pdf').lstat().st_size > 100",
    "copy": "shutil.copy('a.png', 'b.png'); v = os.path.getsize('b.png') > 100",
    "rename": "os.replace('a.png', 'c.png'); v = os.path.isfile('c.png')",
    "child": "v = subprocess.run([sys.executable, '-c', 'import os; print(os.path.getsize(\"a.png\") > 100)'],"
    " capture_output=True, text=True).stdout.strip()",
}


@needs_worker
@pytest.mark.parametrize("look", LOOKS)
def test_whoever_looks_at_a_saved_figure_finds_it(project, tmp_path, look):
    """存图推迟了，但脚本用任何方式去看，看到的都和直接运行一样。"""
    expected = {
        "open": repr(b"\x89PNG"),
        "pil": "(100, 100)",
        "list": "['a.pdf', 'a.png']",
        "glob": "['a.pdf', 'a.png']",
        "pathlib": "['a.pdf', 'a.png']",
        "child": "'True'",
    }.get(look, "True")
    code = DEFERRED.replace("READ", LOOKS[look])
    (project / "fig.py").write_text(f"EXPECTED = {expected!r}\n" + code, encoding="utf-8")
    w = _worker(project, tmp_path, "d")
    try:
        assert "out" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
def test_a_late_look_sees_the_figure_as_it_was_saved(project, tmp_path):
    """存完又改图、再回头读：读到的必须是存的那一刻，不是改过之后的。"""
    (project / "fig.py").write_text(
        "import matplotlib.pyplot as plt\nfrom PIL import Image\n"
        "fig, ax = plt.subplots(figsize=(2, 2), facecolor='red')\n"
        "fig.savefig('a.png', dpi=50)\n"
        "fig.set_facecolor('blue')\n"
        "v = Image.open('a.png').convert('RGB').getpixel((1, 1))\n"
        "assert v == (255, 0, 0), v\n"
        "fig.savefig('a.png', dpi=50)\n"
        "assert Image.open('a.png').convert('RGB').getpixel((1, 1)) == (0, 0, 255)\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "d")
    try:
        assert "a" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("save", ["'a.png', dpi='x'", "'no/such/a.png'", "'a.nope'"])
def test_a_save_that_fails_still_fails_in_the_script(project, tmp_path, save):
    (project / "fig.py").write_text(
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\n"
        f"try: fig.savefig({save}); ok = True\nexcept Exception: ok = False\n"
        "assert not ok\nfig.savefig('b.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "d")
    try:
        assert "b" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
def test_a_figure_nobody_looks_at_is_never_rendered(project, tmp_path):
    """连着存几种格式、再存下一张图，都不算「有人看」。"""
    (project / "fig.py").write_text(
        SCRIPT + "for e in ('pdf', 'svg'): fig.savefig(os.path.join(HERE, 'fig.' + e), dpi=600)\n"
        "fig2, ax2 = plt.subplots()\nfig2.savefig('two.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "d")
    try:
        w.ensure_built()
        assert (w.replica.root / "fig.png").read_bytes() == b"old"
        assert not [n for n in ("fig.pdf", "fig.svg", "two.png") if (w.replica.root / n).exists()]
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("where", ["top", "in_function"])
def test_a_library_that_reads_files_without_python_finds_the_figure(project, tmp_path, where):
    """`lxml` 按路径解析 SVG 时由 C 库自己打开文件，Python 层什么都看不见。"""
    pytest.importorskip("lxml")
    top, inner = (
        ("from lxml import etree\n", "") if where == "top" else ("", "    from lxml import etree\n")
    )
    (project / "fig.py").write_text(
        f"import matplotlib.pyplot as plt\n{top}"
        f"def root():\n{inner}    return etree.parse('a.svg').getroot().tag\n"
        "fig, ax = plt.subplots()\nfig.savefig('a.svg')\nassert root().endswith('svg')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "d")
    try:
        assert "a" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
def test_saving_for_real_does_not_move_an_inset(project, tmp_path):
    """真存一遍会推进自动布局；嵌入图不在 `fig.axes` 里，也要还原。"""
    (project / "fig.py").write_text(
        "import matplotlib.pyplot as plt\n"
        "fig, ax = plt.subplots(layout='constrained')\nax.set_ylabel('long label')\n"
        "inset = ax.inset_axes([0.5, 0.5, 0.4, 0.4])\n"
        "where = lambda: [tuple(a._originalPosition.bounds) for a in (ax, inset)]\n"
        "before = where()\nfig.savefig('a.png')\nopen('a.png', 'rb').close()\n"
        "fig.savefig('b.png', metadata={'k': 'v'})\nassert where() == before\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "d")
    try:
        assert w.ensure_built()["stems"]
    finally:
        w.shutdown()


def _run_script(project, tmp_path, code):
    head = "import os\nimport matplotlib.pyplot as plt\nfig, ax = plt.subplots(figsize=(2, 2))\n"
    (project / "fig.py").write_text(head + code + "fig.savefig('end.png')\n", encoding="utf-8")
    w = _worker(project, tmp_path, "d")
    try:
        assert "end" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("name", ["a.png", "link.png"])
def test_a_handle_opened_before_the_save_reads_the_new_figure(project, tmp_path, name):
    """先打开旧图拿着句柄，再存图覆盖：从旧句柄里读不经过任何路径操作，读到的也得是新图。"""
    _run_script(
        project,
        tmp_path,
        "open('a.png', 'wb').write(b'stale picture')\nos.link('a.png', 'link.png')\n"
        f"fh = open({name!r}, 'rb', buffering=0)\n"
        "fig.savefig('a.png', dpi=50)\n"
        "head = fh.read(4)\nassert head == b'\\x89PNG', head\n",
    )


@needs_worker
@pytest.mark.parametrize(
    "setup, target",
    [
        ("os.mkdir('a.png')", "a.png"),
        ("ax.set_title(r'$\\frac{1$')", "b.png"),
        ("ax.xaxis.set_major_formatter(lambda v, p: 1 / 0)", "c.png"),
        ("ax.text(1e6, 0, 'far away')", "d.png"),
    ],
    ids=["target_is_a_folder", "bad_mathtext", "formatter_raises", "too_large"],
)
def test_a_save_that_cannot_be_drawn_fails_where_the_script_can_catch_it(
    project, tmp_path, setup, target
):
    _run_script(
        project,
        tmp_path,
        f"{setup}\n"
        f"try: fig.savefig({target!r}, bbox_inches='tight', dpi=300); ok = True\n"
        "except Exception: ok = False\n"
        "assert not ok\nfig, ax = plt.subplots()\n",
    )


@needs_worker
@pytest.mark.parametrize("name", ["'old.png'", "'a.png'"], ids=["must_save_now", "could_wait"])
@pytest.mark.parametrize("hook", ["callback", "artist"])
def test_user_code_in_a_draw_runs_once_per_save(project, tmp_path, name, hook):
    """画图回调、自定义图元可能改图或记次数：存一次就只跑一次，和直接运行一样。"""
    setup = {
        "callback": "fig.canvas.mpl_connect('draw_event', lambda e: seen.append(1))\n",
        "artist": "from matplotlib.lines import Line2D\n"
        "class Mine(Line2D):\n    def draw(self, r):\n        seen.append(1); super().draw(r)\n"
        "ax.add_line(Mine([0, 1], [0, 1]))\n",
    }[hook]
    _run_script(
        project,
        tmp_path,
        "open('old.png', 'wb').write(b'x')\nseen = []\n"
        f"{setup}fig.savefig({name})\nassert len(seen) == 1, seen\n"
        "fig, ax = plt.subplots()\n",
    )


def test_pending_snapshots_stay_within_the_memory_budget(tmp_path, monkeypatch):
    """同一张图反复存：每份待补画的快照都算进上限，超出就先补齐。"""
    from tavotto.engine import deferredsave as ds

    drawn = []
    monkeypatch.setattr(ds, "MAX_HELD_BYTES", 250)
    monkeypatch.setattr(ds, "_modules_trusted", lambda: True)
    monkeypatch.setattr(ds, "_install", lambda: None)
    ds.begin(tmp_path)
    try:
        for i in range(5):
            assert ds.defer(lambda i=i: drawn.append(i), tmp_path / "a.png", i, 100)
            assert sum(ds._held.values()) <= 250
        assert drawn == [0, 1, 2, 3]
        assert all(ds.defer(lambda: None, tmp_path / "a.png", 9, 100) for _ in range(9))
        assert drawn == [0, 1, 2, 3], "同一份快照存几种格式只算一次"
        assert not ds.defer(lambda: None, tmp_path / "a.png", 10, 300)
    finally:
        ds.finish()


def test_every_field_of_the_run_spec_says_what_a_copy_does_with_it():
    """新增字段没有在 `SPEC_FIELDS` 里分类就红：漏一个带路径的，运行与记录就各说各话。"""
    fields = {f.name for f in dataclasses.fields(execspec.ExecutionSpec)}
    assert fields == set(pr.SPEC_FIELDS)
    assert set(pr.SPEC_FIELDS.values()) == {"move", "keep", "plain"}


@pytest.mark.parametrize("profile", ["safe", "native"])
def test_no_project_path_is_left_behind_in_the_run_spec(tmp_path, monkeypatch, profile):
    """每个带路径的字段都塞一条项目内路径：「换」的全部换掉，「留」的一字不动。"""
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    root = tmp_path / "proj"
    (root / "libs").mkdir(parents=True)
    (root / "fig.py").write_text("x = 1\n", encoding="utf-8")
    (root / "d.csv").write_text("1\n", encoding="utf-8")
    p = str(root)
    d, libs = os.path.join(p, "d.csv"), os.path.join(p, "libs")
    if profile == "safe":
        spec = execspec.safe_spec(
            "fig.py",
            p,
            "__main__",
            interpreter=os.path.join(p, ".venv", "python"),
            sandbox=str(tmp_path / "box"),
            cwd_mode=execspec.CWD_PROJECT_ROOT,
            input_remap=[{"kind": "file", "from": os.path.join(p, "gone.csv"), "to": d}],
            argv=(d, f"--out={os.path.join(p, 'new.csv')}"),
            run_config="rc_1",
            write_roots=(p,),
            ignored_paths=(libs,),
            env={"K": p},
        )
    else:
        spec = execspec.desktop_native_spec(
            os.path.join(p, "fig.py"),
            project_root=p,
            interpreter=os.path.join(p, ".venv", "python"),
            cwd=p,
            argv=(d,),
            run_config="rc_1",
            ignored_paths=(libs,),
        )
    copy = pr.create(root)
    moved = copy.execution_spec(spec)
    for name, rule in pr.SPEC_FIELDS.items():
        before, after = getattr(spec, name), getattr(moved, name)
        if rule != "move":
            assert after == before, name
        elif name == "ignored_paths":
            assert after == (libs, str(copy.root / "libs"))
        elif name == "input_remap":
            assert all(r["to"] == str(copy.root / "d.csv") for r in after)
        elif name != "cwd_mode":
            assert p not in json.dumps(after), name


#: 把读到的内容记到项目外，用例据此知道脚本**实际**读到了哪一份
READS = """\
import os, sys
import matplotlib.pyplot as plt
HERE = os.path.dirname(os.path.abspath(__file__))
v = open({requested}).read()
open({seen!r}, "w").write(v)
fig, ax = plt.subplots()
ax.plot([1, 2])
fig.savefig("fig.png")
"""


@pytest.fixture
def edited_after_copying(project, tmp_path, monkeypatch):
    """副本备好之后、脚本读之前，用户又改了原文件。回「脚本读到的内容」。"""
    real = pr.create

    def create(*args, **kw):
        copy = real(*args, **kw)
        (project / "data.csv").write_bytes(b"9\n")
        return copy

    monkeypatch.setattr(pr, "create", create)
    seen = tmp_path / "seen.txt"

    def write(requested):
        (project / "fig.py").write_text(
            READS.format(requested=requested, seen=str(seen)), encoding="utf-8"
        )
        return lambda: seen.read_text(encoding="utf-8")

    return write


def _declare(project, mode, **kw):
    declaredinputs.declare(
        project,
        script="fig.py",
        cwd_mode=mode,
        expected_revision=declaredinputs.state(project)["revision"],
        **{"files": [], **kw},
    )


OLD = "1\n3\n2\n"


@needs_worker
@pytest.mark.parametrize(
    "requested,source",
    [
        ("'/old/machine/x.csv'", "/old/machine/x.csv"),
        ("os.path.join(HERE, 'gone.csv')", "{root}/gone.csv"),
    ],
    ids=["elsewhere", "next_to_the_script"],
)
def test_a_remapped_input_is_recorded_as_it_was_read(
    project, tmp_path, monkeypatch, edited_after_copying, requested, source
):
    monkeypatch.setattr(pool.workdir, "mode_for", lambda *_a, **_k: workdir.MODE_PROJECT_ROOT)
    seen = edited_after_copying(requested)
    rule = {"kind": "file", "from": source.format(root=project), "to": str(project / "data.csv")}
    inputremap.add_rule(project, rule)
    _declare(project, workdir.MODE_PROJECT_ROOT, remaps=[rule["from"]])
    w = _worker(project, tmp_path, "m")
    try:
        resp = w.ensure_built()
        assert seen() == OLD, "读的是这次运行的那一份"
        files = resp["captured_inputs"]["declaration"]["files"]
        assert [f["sha256"] for f in files] == [hashlib.sha256(OLD.encode()).hexdigest()]
        assert w.replica.token not in json.dumps(resp, ensure_ascii=False)
    finally:
        w.shutdown()


@needs_worker
def test_an_approved_sandbox_declaration_still_leaves_evidence(project, tmp_path):
    """批准的是「沙盒」那一档，实际在副本的脚本目录里跑：证据照留，身份仍是批准的那一档。"""
    _declare(project, workdir.MODE_SANDBOX, files=["data.csv"])
    w = _worker(project, tmp_path, "s")
    try:
        assert w.spec.cwd_mode == execspec.CWD_SANDBOX
        resp = w.ensure_built()
        declared = resp["captured_inputs"]["declaration"]
        assert declared["scope"]["cwd_mode"] == execspec.CWD_SANDBOX
        assert [f["id"] for f in declared["files"]] == ["data.csv"]
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("how", ["HERE", "ROOT"])
def test_an_ignored_folder_stays_ignored_in_the_copy(project, tmp_path, monkeypatch, how):
    libs = project / "libs"
    libs.mkdir()
    (libs / "badpkg.py").write_text("raise RuntimeError('incompatible')\n", encoding="utf-8")
    (project / "fig.py").write_text(
        "import os, sys\nimport matplotlib.pyplot as plt\n"
        f"ROOT = {str(project)!r}\nHERE = os.path.dirname(os.path.abspath(__file__))\n"
        f"sys.path.insert(0, os.path.join({how}, 'libs'))\n"
        "try:\n    import badpkg\nexcept ModuleNotFoundError:\n    pass\n"
        "fig, ax = plt.subplots()\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(pathignore, "paths_for", lambda _root: (str(libs),))
    w = _worker(project, tmp_path, "i")
    try:
        assert "fig" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("how", ["written_in", "argument", "environment", "numpy"])
def test_a_project_path_from_anywhere_reads_the_copy_and_is_tracked(
    project, tmp_path, edited_after_copying, how
):
    """参数或环境变量里的项目路径换到副本；写死在脚本里的、复制后又变过的读此刻的原文件。记下的都是读到的那份。"""
    data, run = str(project / "data.csv"), None
    if how == "argument":
        run = execspec.RunSelection(argv=(data,), config_id="rc_" + "a" * 16)
    if how == "environment":
        runenv.write(project, {"set": {"MY_DATA": data}, "path_prepend": [], "dll_dirs": []})
    seen = edited_after_copying(
        {
            "written_in": repr(data),
            "argument": "sys.argv[1]",
            "environment": "os.environ['MY_DATA']",
            "numpy": f"(__import__('numpy').loadtxt({data!r}), os.path.join(HERE, 'data.csv'))[1]",
        }[how]
    )
    plane = pool.EngineWorker if how == "environment" else _plane()
    w = plane("fig.py", str(project), "__main__", base_dir=tmp_path / "p", run=run)
    try:
        resp = w.ensure_built()
        assert seen() == ("9\n" if how == "written_in" else OLD)
        assert _find_inputs(resp).get("data.csv") == _sha(seen())
    finally:
        w.shutdown()


def _find_inputs(value):
    """回包里「读过的文件」：`{相对路径: 摘要}`。"""
    found = {}
    if isinstance(value, dict):
        if isinstance(value.get("path"), str) and isinstance(value.get("sha256"), str):
            found[value["path"]] = value["sha256"]
        for child in value.values():
            found.update(_find_inputs(child))
    elif isinstance(value, list):
        for child in value:
            found.update(_find_inputs(child))
    return found


@needs_worker
def test_a_hard_coded_file_the_script_just_wrote_is_read_back_as_written(project, tmp_path):
    out = str(project / "data.csv")
    (project / "fig.py").write_text(
        "import matplotlib.pyplot as plt\n"
        f"with open({out!r}, 'w') as f: f.write('new')\n"
        f"assert open({out!r}).read() == 'new'\n"
        "fig, ax = plt.subplots()\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "rw")
    try:
        assert "fig" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
def test_a_figure_saved_here_is_found_under_its_hard_coded_path_too(project, tmp_path):
    """存图推迟着没画，脚本换成写死的项目路径去读：也得是刚存的那张。"""
    old = str(project / "fig.png")
    _run_script(
        project,
        tmp_path,
        "here = os.path.dirname(os.path.abspath(__file__))\n"
        "fig.savefig(os.path.join(here, 'fig.png'))\n"
        f"head = open({old!r}, 'rb').read(4)\nassert head == b'\\x89PNG', head\n",
    )


#: 不经过 Python 的写：polars、h5py 这类库都是这样写文件的
C_WRITE = """
import ctypes, sys
libc = ctypes.cdll.msvcrt if sys.platform == "win32" else ctypes.CDLL(None)
libc.fopen.restype = ctypes.c_void_p
libc.fopen.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
libc.fputs.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
libc.fclose.argtypes = [ctypes.c_void_p]
def c_write(path, text):
    f = libc.fopen(path.encode(), b"w"); assert f
    libc.fputs(text.encode(), f); libc.fclose(f)
"""


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


@needs_worker
def test_a_file_a_c_library_just_rewrote_is_read_as_rewritten(project, tmp_path):
    data, seen = str(project / "data.csv"), tmp_path / "seen.txt"
    (project / "fig.py").write_text(
        C_WRITE + "import matplotlib.pyplot as plt\n"
        f"c_write({data!r}, 'new data')\n"
        f"open({str(seen)!r}, 'w').write(open({data!r}).read())\n"
        "fig, ax = plt.subplots()\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "c")
    try:
        rows = _find_inputs(w.ensure_built())
        assert seen.read_text(encoding="utf-8") == "new data"
        assert rows.get("data.csv") == _sha("new data")
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("declared", [False, True])
def test_a_file_changed_during_the_run_is_recorded_as_it_was_read(
    project, tmp_path, edited_after_copying, declared
):
    """运行途中原文件变了：写死路径读到的是新内容，记下的摘要也得是它；再改一次就对不上，图会刷新。"""
    data = project / "data.csv"
    if declared:
        _declare(project, workdir.MODE_SANDBOX, files=["data.csv"])
    seen = edited_after_copying(repr(str(data)))
    w = _worker(project, tmp_path, "x")
    try:
        resp = w.ensure_built()
        assert seen() == "9\n"
        assert _find_inputs(resp).get("data.csv") == _sha("9\n")
        # 批准过的输入留证的是副本那份，脚本读的不是它：宁可没有证据，也不冒充
        assert "captured_inputs" not in resp
        data.write_bytes(b"10\n")
        now = hashlib.sha256(data.read_bytes()).hexdigest()
        assert _find_inputs(resp)["data.csv"] != now, "记下的与此刻对不上，图才会被认出该刷新"
    finally:
        w.shutdown()


@needs_worker
def test_a_file_the_script_changed_in_its_copy_is_seen_under_the_hard_coded_path(project, tmp_path):
    (project / "fig.py").write_text(
        "import os\nimport matplotlib.pyplot as plt\nHERE = os.path.dirname(os.path.abspath(__file__))\n"
        "for n in ('data.csv', 'made.csv'):\n"
        "    with open(os.path.join(HERE, n), 'w') as f: f.write('mine')\n"
        f"    v = open(os.path.join({str(project)!r}, n)).read()\n    assert v == 'mine', v\n"
        "fig, ax = plt.subplots()\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "v")
    try:
        assert "fig" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


@needs_worker
def test_a_module_imported_from_a_hard_coded_folder_is_tracked(project, tmp_path):
    (project / "libs").mkdir()
    (project / "libs" / "myhelp.py").write_text("V = 1\n", encoding="utf-8")
    (project / "fig.py").write_text(
        f"import sys\nsys.path.insert(0, {str(project / 'libs')!r})\nimport myhelp\n"
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nfig.savefig('fig.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "l")
    try:
        assert "libs/myhelp.py" in _find_inputs(w.ensure_built())
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize(
    "call",
    [
        "'out/fig.png'",
        "os.path.join(HERE, 'out', 'fig.png')",
        "'fig.png', quality=95",
        "'fig.emf'",
    ],
)
def test_a_save_that_cannot_succeed_still_opens_the_figure(project, tmp_path, call):
    """文件夹不存在、新版 matplotlib 删掉的参数、不支持的格式：不用副本时图照样能打开，用了副本也得一样。"""
    (project / "fig.py").write_text(
        "import os\nimport matplotlib.pyplot as plt\nHERE = os.path.dirname(os.path.abspath(__file__))\n"
        f"fig, ax = plt.subplots()\nfig.savefig({call})\nplt.close('all')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "m")
    try:
        assert "fig" in w.ensure_built()["stems"]
        assert not (project / "out").exists()
    finally:
        w.shutdown()


@needs_worker
def test_a_script_that_handles_the_failed_save_gets_the_error(project, tmp_path):
    (project / "fig.py").write_text(
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\n"
        "def save(name):\n    fig.savefig(name)\n"
        "try:\n    save('fig.emf')\nexcept ValueError:\n    save('other.png')\n    open('other.png', 'rb').read()\n"
        "else:\n    raise AssertionError\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "h")
    try:
        assert "other" in w.ensure_built()["stems"]
    finally:
        w.shutdown()


HANDLED_BUT_STILL_FAILING = {
    "another_error": "try:\n    fig.savefig('fig.png', quality=95)\nexcept KeyError:\n    pass\n",
    "only_ctrl_c": "def main():\n    fig.savefig('out/fig.png')\ntry:\n    main()\nexcept KeyboardInterrupt:\n    pass\n",
    "reraised": "try:\n    fig.savefig('out/fig.png')\nexcept Exception as e:\n    print(e)\n    raise\n",
    "exits": "import sys\ntry:\n    fig.savefig('out/fig.png')\nexcept Exception as e:\n    print(e)\n    sys.exit(1)\n",
}


@needs_worker
@pytest.mark.parametrize("mode", [workdir.MODE_PROJECT, workdir.MODE_SANDBOX])
@pytest.mark.parametrize("how", sorted(HANDLED_BUT_STILL_FAILING))
def test_a_failed_save_the_script_cannot_survive_still_opens(project, tmp_path, how, mode):
    """接了但接不住（别的类型、只接 Ctrl+C、打印完再抛、退出）：重跑一次照样出图，而且用的是干净的副本。"""
    workdir.set_mode(project, mode)
    (project / "fig.py").write_text(
        "import os\nimport matplotlib.pyplot as plt\nHERE = os.path.dirname(os.path.abspath(__file__))\n"
        "left = os.path.join(HERE, 'sub', 'left.txt')\n"
        "assert not os.path.exists(left), 'left over from the first run'\n"
        "os.makedirs(os.path.dirname(left), exist_ok=True)\nopen(left, 'w').close()\n"
        "data = os.path.join(HERE, 'data.csv')\nold = open(data).read()\nassert 'mine' not in old\n"
        "with open(data, 'w') as f:\n    f.write('mine')\n"
        "fig, ax = plt.subplots()\n" + HANDLED_BUT_STILL_FAILING[how],
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "r")
    try:
        assert list(w.ensure_built()["stems"]) == ["fig"]
    finally:
        w.shutdown()


@needs_worker
def test_a_run_that_fails_for_another_reason_is_not_repeated(project, tmp_path):
    count = tmp_path / "runs.txt"
    (project / "fig.py").write_text(
        f"open({str(count)!r}, 'a').write('x')\nimport matplotlib.pyplot as plt\nfig, ax = plt.subplots()\n"
        "fig.savefig('fig.png')\nraise ValueError('mine')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "o")
    try:
        with pytest.raises(pool.WorkerError):
            w.ensure_built()
        assert count.read_text(encoding="utf-8") == "x"
    finally:
        w.shutdown()


@needs_worker
def test_reading_back_a_save_that_failed_is_still_reported_as_blocked(project, tmp_path):
    (project / "fig.py").write_text(
        "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\n"
        "fig.savefig('fig.png', quality=95)\nopen('fig.png', 'rb').read()\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "b")
    try:
        with pytest.raises(pool.WorkerError) as err:
            w.ensure_built()
        assert err.value.code == "safe_file_operation_blocked"
    finally:
        w.shutdown()


@needs_worker
@pytest.mark.parametrize("eof", [False, True])
def test_a_rerun_reuses_the_answers_but_asks_for_the_password_again(
    project, tmp_path, monkeypatch, eof
):
    """重跑时，填过的（含「结束输入」）不再问一遍；口令不留存，照旧重新问，而且一定问得到。"""
    monkeypatch.setenv(scriptinput.TIMEOUT_ENV, "8")
    asked, got = [], tmp_path / "got.txt"

    def publish(event, _project, data):
        if event != "script.input_requested":
            return
        asked.append(data["prompt"])
        n = len(asked)
        # 每次给不同的值：沿用的一定是第一遍那个
        value = f"secret{n}" if data["secret"] else f"title{n}"
        threading.Thread(
            target=inputbroker.answer,
            args=(data["id"], value),
            kwargs={"eof": eof and not data["secret"]},
            daemon=True,
        ).start()

    monkeypatch.setattr(inputbroker, "_publish", publish)
    monkeypatch.setattr(inputbroker, "_has_answerer", lambda _project: True)
    (project / "fig.py").write_text(
        "import getpass\nimport matplotlib.pyplot as plt\n"
        "try:\n    n = input('title? ')\nexcept EOFError:\n    n = 'none'\n"
        "p = getpass.getpass('password? ')\n"
        f"open({str(got)!r}, 'a').write(n + ' ' + p + '\\n')\n"
        "fig, ax = plt.subplots()\nfig.savefig('out/fig.png')\n",
        encoding="utf-8",
    )
    w = _worker(project, tmp_path, "q")
    try:
        assert "fig" in w.ensure_built()["stems"]
    finally:
        w.shutdown()
    title = "none" if eof else "title1"
    assert got.read_text(encoding="utf-8").splitlines() == [f"{title} secret2", f"{title} secret3"]
    assert asked == ["title? ", "password? ", "password? "]
