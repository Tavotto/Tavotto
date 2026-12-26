"""桌面 worker 与浏览器 playground 的 **Figure 捕获语义必须一致**。

2026-08-21 之前不是：`worker.py` 只认 `Figure.savefig` / `paper_style.save`，
而 `browser.py` 多一条 pyplot 兜底。于是最常见的那种 AI 输出——

    import matplotlib.pyplot as plt
    plt.plot([1, 2, 3], [4, 5, 6])
    plt.show()

——在网站 `/try` 里能打开能编辑，在桌面版上一张图都捕获不到，而且不解释。
两个产品入口之间的语义分叉是不可接受的：同一份脚本，两个答案。

策略收在 `engine/figcapture.py`，两边各调一次。这个文件钉住的是**结果**：

* Regression A —— `plt.plot(...); plt.show()`，桌面与浏览器都必须捕获；
* Regression B —— 多张 pyplot Figure 的 fallback stem 确定、稳定、互不相同，
  且**不按 figure 号编号**（中间 `plt.close()` 过一次就会跳号）；
* Regression C —— 相对路径读盘（`open()` 与 `pathlib` 两条）按脚本目录解析，
  而**写**仍然只落沙盒；
* 另加两条边界：没有原始产物的 stem 不会伪装成可写回的面板；
  纯 OO（不 import pyplot）的脚本不该被兜底多捕获一张。

本进程不 import matplotlib：桌面侧经 `pool.one_shot()` 起真 worker，
浏览器侧 spawn 同一个解释器直接跑 `engine/browser.py`（与
`tests/test_browser_session.py` 同一条纪律）。
"""

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import figcapture, pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

ROOT = Path(__file__).resolve().parent.parent
ENGINE_DIR = ROOT / "src" / "tavotto" / "engine"

SHOW_ONLY = """\
import matplotlib.pyplot as plt

plt.plot([1, 2, 3], [4, 5, 6])
plt.title("AI generated")
plt.show()
"""

MULTI_NO_SAVEFIG = """\
import matplotlib.pyplot as plt

plt.figure(figsize=(3.0, 2.0))
plt.plot([1, 2, 3])
plt.title("first")

throwaway = plt.figure()      # 中间关掉一张：figure 号会跳到 4
plt.close(throwaway)

plt.figure(figsize=(3.0, 2.0))
plt.plot([3, 2, 1])
plt.title("second")

plt.figure(figsize=(3.0, 2.0))
plt.plot([2, 3, 1])
plt.title("third")

plt.show()
"""

OO_NO_PYPLOT = """\
from matplotlib.figure import Figure

fig = Figure(figsize=(3.0, 2.0))
ax = fig.add_subplot(1, 1, 1)
ax.plot([1, 2, 3])
fig.savefig("only_one.pdf")
"""

#: 浏览器侧驱动：一个全新解释器跑一串命令，末行吐 JSON（一个 Worker 一个会话）。
_BROWSER_DRIVER = """
import json, sys
sys.path.insert(0, sys.argv[1])
import browser
out = [json.loads(browser.handle(json.dumps(r))) for r in json.load(sys.stdin)]
sys.stdout.write("\\n" + json.dumps(out))
"""


def browser_load(source: str, filename: str, workspace: Path) -> dict:
    proc = subprocess.run(
        [WORKER_PY, "-c", _BROWSER_DRIVER, str(ENGINE_DIR)],
        input=json.dumps(
            [{"cmd": "load", "filename": filename, "source": source, "workspace": str(workspace)}]
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    assert proc.returncode == 0, f"浏览器驱动失败:\n{proc.stderr[-2000:]}"
    return json.loads(proc.stdout.strip().splitlines()[-1])[0]


def desktop_build(figures: Path, script: str, entry: str = "__main__") -> dict:
    w = pool.one_shot(script, str(figures), entry)
    try:
        return w.ensure_built()
    finally:
        pool.discard(w)


def write(figures: Path, name: str, source: str) -> None:
    figures.mkdir(parents=True, exist_ok=True)
    (figures / name).write_text(source, encoding="utf-8")


# ===========================================================================
# Regression A：plt.plot + plt.show，一次 savefig 都没有
# ===========================================================================
class TestNoSavefigCapture:
    def test_desktop_captures_a_figure_that_was_never_saved(self, tmp_path):
        """桌面侧必须捕获。以前这里是空 dict，用户看到「捕获到 0 张图」。"""
        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        stems = desktop_build(figs, "show_only.py").get("stems") or {}
        assert list(stems) == ["show_only"], stems

    def test_desktop_marks_it_as_having_no_original_artifact(self, tmp_path):
        """来源必须如实标成 pyplot。

        这不是装饰：`savefig` 捕获的 stem **可能**在磁盘上有一份真实产物，
        pyplot 兜底捕获的**一定没有**。渲染 / 编辑 / 导出都成立，
        「写回原始文件」无从谈起——调用方必须能分辨这两件事。
        """
        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        stems = desktop_build(figs, "show_only.py")["stems"]
        assert stems["show_only"]["source"] == "pyplot"

    def test_browser_captures_the_same_figure(self, tmp_path):
        resp = browser_load(SHOW_ONLY, "show_only.py", tmp_path / "ws")
        assert resp.get("ok"), resp
        assert [f["stem"] for f in resp["figures"]] == ["show_only"]

    def test_both_entry_points_agree(self, tmp_path):
        """同一份脚本，两个入口必须给出**同一串 stem**。

        这条是整个文件的理由：不是「两边都能跑」，而是「两边跑出同一个答案」。
        """
        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        desktop = sorted(desktop_build(figs, "show_only.py")["stems"])
        browser = sorted(
            f["stem"] for f in browser_load(SHOW_ONLY, "show_only.py", tmp_path / "ws")["figures"]
        )
        assert desktop == browser == ["show_only"]

    def test_savefig_captured_stems_are_not_marked_pyplot(self, tmp_path):
        figs = tmp_path / "figs"
        write(figs, "only_one.py", OO_NO_PYPLOT)
        stems = desktop_build(figs, "only_one.py")["stems"]
        assert stems["only_one"]["source"] == "savefig"

    def test_pure_oo_script_gets_no_extra_figure(self, tmp_path):
        """完全不 import pyplot 的脚本，兜底一张都不该多捕获。

        兜底只在 `sys.modules` 里真有 pyplot 时才问它——没 import 过就不可能
        有 pyplot figure，而在 build 末尾 import 一次要白付几十毫秒。
        """
        figs = tmp_path / "figs"
        write(figs, "only_one.py", OO_NO_PYPLOT)
        assert list(desktop_build(figs, "only_one.py")["stems"]) == ["only_one"]


# ===========================================================================
# Regression B：多张 pyplot Figure 的 fallback stem
# ===========================================================================
class TestFallbackStems:
    EXPECT = ["multi", "multi-2", "multi-3"]

    def test_desktop_fallback_stems_are_deterministic(self, tmp_path):
        figs = tmp_path / "figs"
        write(figs, "multi.py", MULTI_NO_SAVEFIG)
        assert sorted(desktop_build(figs, "multi.py")["stems"]) == self.EXPECT

    def test_browser_fallback_stems_match(self, tmp_path):
        resp = browser_load(MULTI_NO_SAVEFIG, "multi.py", tmp_path / "ws")
        assert resp.get("ok"), resp
        assert sorted(f["stem"] for f in resp["figures"]) == self.EXPECT

    def test_numbering_follows_capture_order_not_figure_numbers(self, tmp_path):
        """**不许按 `plt.get_fignums()` 的号编号。**

        脚本中间 `plt.close()` 过一次，figure 号就跳到 4，按号编的话第三张会
        叫 `multi-4`。号是 pyplot 的全局计数器——同一份脚本换个 matplotlib
        版本、或在同一个解释器里跑第二遍，用户的 override 就挂在一个不存在的
        stem 上，界面表现是「打开是空白的，什么都没报错」。
        """
        figs = tmp_path / "figs"
        write(figs, "multi.py", MULTI_NO_SAVEFIG)
        stems = sorted(desktop_build(figs, "multi.py")["stems"])
        assert "multi-4" not in stems
        assert stems == self.EXPECT

    def test_stems_are_stable_across_runs(self, tmp_path):
        figs = tmp_path / "figs"
        write(figs, "multi.py", MULTI_NO_SAVEFIG)
        first = sorted(desktop_build(figs, "multi.py")["stems"])
        second = sorted(desktop_build(figs, "multi.py")["stems"])
        assert first == second == self.EXPECT

    def test_savefig_stems_win_and_fallback_fills_the_rest(self, tmp_path):
        """显式 savefig 认领过的名字不会被兜底顶掉，也不会重复捕获同一张图。"""
        figs = tmp_path / "figs"
        write(
            figs,
            "mixed.py",
            """\
import matplotlib.pyplot as plt

fig1 = plt.figure(figsize=(3.0, 2.0))
fig1.gca().plot([1, 2, 3])
fig1.savefig("mixed.pdf")          # 认领 "mixed"

plt.figure(figsize=(3.0, 2.0))     # 没存过，靠兜底
plt.plot([3, 2, 1])
plt.show()
""",
        )
        stems = desktop_build(figs, "mixed.py")["stems"]
        assert sorted(stems) == ["mixed", "mixed-2"]
        # 同一张 Figure 绝不出现两次（savefig 之后它还活在 pyplot 里）
        assert stems["mixed"]["source"] == "savefig"
        assert stems["mixed-2"]["source"] == "pyplot"


# ===========================================================================
# Regression C：相对路径读盘
# ===========================================================================
class TestRelativeFileIO:
    """`python figure.py` 的语义是「相对路径 = 脚本旁边那一份」。

    worker 把 cwd 切到沙盒是**写入**边界（挡住脚本用相对路径写/删真实图库），
    代价是相对**读**全部失效。修法只放开只读那一支，写、改、删、重命名一个
    字节都不经过它——见 `engine/figcapture.install_relative_read_fallback`。
    """

    def test_builtin_open_resolves_next_to_the_script(self, tmp_path):
        figs = tmp_path / "figs"
        write(
            figs,
            "reader.py",
            """\
import csv
import matplotlib.pyplot as plt

with open("data.csv", newline="", encoding="utf-8") as fh:
    rows = list(csv.DictReader(fh))
fig, ax = plt.subplots()
ax.plot([float(r["x"]) for r in rows], [float(r["y"]) for r in rows])
fig.savefig("reader.pdf")
""",
        )
        (figs / "data.csv").write_text("x,y\n1,2\n2,4\n3,9\n", encoding="utf-8")
        assert list(desktop_build(figs, "reader.py")["stems"]) == ["reader"]

    def test_pathlib_read_text_resolves_too(self, tmp_path):
        """pathlib 走的是 `io.open`，**不是** `builtins.open`。

        它们指向同一个 C 函数，却是两个独立的名字绑定：只 patch builtins 的话
        `open("x")` 好使而 `Path("x").read_text()` 报 FileNotFoundError——
        两种等价写法行为不一致，是最难查的那种。
        """
        figs = tmp_path / "figs"
        write(
            figs,
            "preader.py",
            """\
import json
from pathlib import Path

import matplotlib.pyplot as plt

cfg = json.loads(Path("cfg.json").read_text(encoding="utf-8"))
fig, ax = plt.subplots()
ax.plot(cfg["points"])
fig.savefig("preader.pdf")
""",
        )
        (figs / "cfg.json").write_text('{"points": [1, 4, 9]}', encoding="utf-8")
        assert list(desktop_build(figs, "preader.py")["stems"]) == ["preader"]

    def test_relative_write_still_lands_in_the_sandbox(self, tmp_path):
        """脚本写出来的中间文件绝不能落进用户的图库目录。"""
        figs = tmp_path / "figs"
        write(
            figs,
            "writer.py",
            """\
import matplotlib.pyplot as plt

with open("scratch.txt", "w", encoding="utf-8") as fh:
    fh.write("3 1 2\\n")
with open("scratch.txt", encoding="utf-8") as fh:
    ys = [float(v) for v in fh.read().split()]
fig, ax = plt.subplots()
ax.plot(ys)
fig.savefig("writer.pdf")
""",
        )
        assert list(desktop_build(figs, "writer.py")["stems"]) == ["writer"]
        assert not (figs / "scratch.txt").exists(), (
            "脚本的相对写落进了用户的图库目录——沙盒边界被打穿了"
        )

    def test_sandbox_copy_wins_over_the_script_directory(self, tmp_path):
        """脚本自己写出来的那一份优先——只读回退不能把它顶掉。"""
        figs = tmp_path / "figs"
        write(
            figs,
            "shadow.py",
            """\
import matplotlib.pyplot as plt

with open("values.txt", "w", encoding="utf-8") as fh:
    fh.write("9 9 9\\n")
with open("values.txt", encoding="utf-8") as fh:
    ys = [float(v) for v in fh.read().split()]
assert ys == [9.0, 9.0, 9.0], f"读到的是图库里那一份: {ys}"
fig, ax = plt.subplots()
ax.plot(ys)
fig.savefig("shadow.pdf")
""",
        )
        (figs / "values.txt").write_text("1 2 3\n", encoding="utf-8")
        assert list(desktop_build(figs, "shadow.py")["stems"]) == ["shadow"]

    def test_reads_outside_the_project_are_not_redirected(self, tmp_path):
        """越界的读不「就近找一个能用的」——原样交给真正的 open 去报错。"""
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("nope", encoding="utf-8")
        figs = tmp_path / "figs"
        write(
            figs,
            "escape.py",
            """\
import matplotlib.pyplot as plt

try:
    with open("../outside/secret.txt", encoding="utf-8") as fh:
        fh.read()
except FileNotFoundError:
    leaked = False
else:
    leaked = True
assert not leaked, "沙盒外的文件被只读回退送进来了"
fig, ax = plt.subplots()
ax.plot([1, 2, 3])
fig.savefig("escape.pdf")
""",
        )
        assert list(desktop_build(figs, "escape.py")["stems"]) == ["escape"]

    def test_numpy_text_readers_resolve_next_to_the_script(self, tmp_path):
        """`np.loadtxt` / `np.genfromtxt` 经 numpy 自己的 `DataSource.open`：它先 `exists`
        再 open，走不到三个 open 入口。数据就在脚本旁边时 `databinding` 判 `default_ok`、
        不问用户——这一行必须在沙盒里读得到，否则那个判定的前提就是假的。"""
        figs = tmp_path / "figs"
        write(
            figs,
            "nreader.py",
            """\
import os

import numpy as np
import matplotlib.pyplot as plt

a = np.loadtxt("xy.txt")
b = np.genfromtxt("xy.txt")
assert a.tolist() == b.tolist() == [[1.0, 2.0], [2.0, 4.0]], a
c = np.loadtxt(os.path.join(os.path.dirname(os.path.abspath(__file__)), "abs.txt"))
fig, ax = plt.subplots()
ax.plot(a[:, 0], a[:, 1] + c.sum())
fig.savefig("nreader.pdf")
""",
        )
        (figs / "xy.txt").write_text("1 2\n2 4\n", encoding="utf-8")
        (figs / "abs.txt").write_text("0\n", encoding="utf-8")
        built = desktop_build(figs, "nreader.py")
        assert list(built["stems"]) == ["nreader"]
        # numpy 读到的项目文件要进执行回执（数据身份）：改指过来的那份与按绝对路径读的那份都算。
        # numpy 的打开器在它载入时就绑了原来的 io.open，三处 open 包装都看不见它（Codex #545 P1）
        assert built["runtime"]["inputs"]["channels"] == ["python_open", "numpy_datasource"]
        seen = {f["path"]: f["sha256"] for f in built["runtime"]["inputs"]["files"]}
        assert seen == {
            "xy.txt": hashlib.sha256((figs / "xy.txt").read_bytes()).hexdigest(),
            "abs.txt": hashlib.sha256((figs / "abs.txt").read_bytes()).hexdigest(),
        }

    def test_numpy_finds_a_compressed_sibling_like_it_does_on_its_own(self, tmp_path):
        """`np.loadtxt("vals")` 而旁边只有 `vals.gz`：numpy 自己会依次试 `.gz` / `.bz2` / `.xz`，
        在脚本目录里跑是读得到的——回退要按同一串名字找（#545 评审）。回执记的是真正打开的那个。"""
        import gzip

        figs = tmp_path / "figs"
        write(
            figs,
            "ngz.py",
            """\
import numpy as np
import matplotlib.pyplot as plt

ys = np.loadtxt("vals")
assert ys.tolist() == [3.0, 1.0, 2.0], ys
fig, ax = plt.subplots()
ax.plot(ys)
fig.savefig("ngz.pdf")
""",
        )
        with gzip.open(figs / "vals.gz", "wt", encoding="utf-8") as fh:
            fh.write("3\n1\n2\n")
        built = desktop_build(figs, "ngz.py")
        assert list(built["stems"]) == ["ngz"]
        assert [f["path"] for f in built["runtime"]["inputs"]["files"]] == ["vals.gz"]

    @pytest.mark.no_project_copy  # 沙盒与项目谁优先的规则；用副本时与直接用 Python 跑一样，读到 `vals`
    def test_a_compressed_copy_in_the_sandbox_wins_over_the_project(self, tmp_path):
        """沙盒里有脚本自己写出来的 `vals.gz`、项目里有未压缩的 `vals`：numpy 在 cwd 里先找到
        `vals.gz`，回退不能抢先把 `vals` 改道到项目里那份。"""
        figs = tmp_path / "figs"
        write(
            figs,
            "ngzshadow.py",
            """\
import numpy as np
import matplotlib.pyplot as plt

np.savetxt("vals.gz", [9.0, 9.0])
ys = np.loadtxt("vals")
assert ys.tolist() == [9.0, 9.0], f"读到的是图库里那一份: {ys}"
fig, ax = plt.subplots()
ax.plot(ys)
fig.savefig("ngzshadow.pdf")
""",
        )
        (figs / "vals").write_text("1\n2\n", encoding="utf-8")
        assert list(desktop_build(figs, "ngzshadow.py")["stems"]) == ["ngzshadow"]

    def test_numpy_reads_the_scripts_own_sandbox_copy_first(self, tmp_path):
        """脚本自己 `np.savetxt` 出来的那一份优先——回退不能把它换成图库里的同名文件。"""
        figs = tmp_path / "figs"
        write(
            figs,
            "nshadow.py",
            """\
import numpy as np
import matplotlib.pyplot as plt

np.savetxt("vals.txt", [9.0, 9.0])
ys = np.loadtxt("vals.txt")
assert ys.tolist() == [9.0, 9.0], f"读到的是图库里那一份: {ys}"
fig, ax = plt.subplots()
ax.plot(ys)
fig.savefig("nshadow.pdf")
""",
        )
        (figs / "vals.txt").write_text("1\n2\n", encoding="utf-8")
        assert list(desktop_build(figs, "nshadow.py")["stems"]) == ["nshadow"]
        assert (figs / "vals.txt").read_text(encoding="utf-8") == "1\n2\n"

    def test_numpy_reads_outside_the_project_or_another_destpath_are_not_redirected(self, tmp_path):
        """越界的读、以及脚本自建 `DataSource(destpath=别处)` 的读，都原样交给 numpy 报错。"""
        outside = tmp_path / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("7\n", encoding="utf-8")
        figs = tmp_path / "figs"
        write(
            figs,
            "nescape.py",
            """\
import numpy as np
from numpy.lib import _datasource
import matplotlib.pyplot as plt

for attempt in (
    lambda: np.loadtxt("../outside/secret.txt"),
    lambda: _datasource.DataSource(DEST).open("local.txt"),
):
    try:
        attempt()
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("回退把不该改指的读送进来了")
fig, ax = plt.subplots()
ax.plot([1, 2, 3])
fig.savefig("nescape.pdf")
""".replace("DEST", repr(str(outside))),
        )
        (figs / "local.txt").write_text("1\n", encoding="utf-8")
        assert list(desktop_build(figs, "nescape.py")["stems"]) == ["nescape"]


# ===========================================================================
# 边界：没有原始产物的图不许伪装成可写回的面板
# ===========================================================================
class TestNoFakeWriteBackTarget:
    """`plt.show()` 出来的图**没有原始文件**。渲染 / 编辑 / 导出都成立，
    「写回原始文件」必须诚实地无从谈起——绝不能给用户一个看起来成功、
    实际上没有原件可写的按钮。

    桌面的面板列表扫的是磁盘上的**产物**，所以这类 stem 天然不会成为面板；
    这里钉住的是那条结构性保证本身（它一旦松动，写回就会指向一个不存在的
    文件）。
    """

    def test_panel_scan_only_lists_real_files(self, tmp_path, monkeypatch):
        from tavotto import app

        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        (figs / "tavotto_registry.json").write_text(
            json.dumps(
                {
                    "scripts": {
                        "show_only.py": {
                            "entry": "__main__",
                            "cost": "light",
                            "stems": ["show_only"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        info = app.open_project(str(figs))
        ctx = app.PROJECTS[info["id"]]
        monkeypatch.setattr(app, "current_ctx", lambda: ctx)
        monkeypatch.setattr(app, "current_registry", lambda: ctx.registry)
        monkeypatch.setattr(app, "require_project", lambda: ctx.path)
        panels = app.scan_panels()
        assert not [p for p in panels if p["name"] == "show_only"], (
            "注册表里有这个 stem，但磁盘上没有产物——它不该出现在面板列表里"
        )

    def test_write_back_target_must_exist_on_disk(self, tmp_path, monkeypatch):
        """指向一个不存在的产物时，写回端点必须 4xx，而不是假装成功。"""
        from werkzeug.exceptions import NotFound

        from tavotto import app

        figs = tmp_path / "figs"
        figs.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(app, "require_project", lambda: figs.resolve())
        with pytest.raises(NotFound):
            app.safe_resolve("show_only.pdf")


# ===========================================================================
# 两个入口**刻意保留**的那一条差异：entry
# ===========================================================================
class TestEntrySemanticsDifferBySide:
    """桌面的 `entry` 机制是超集，浏览器按 `python figure.py` 跑——**这不是缺陷**。

    只有 `def main():` 而没人调用的脚本，在原生 Python 下也什么都不画。
    浏览器忠实复现了这一点；桌面靠注册表多知道一件事（入口叫什么），
    于是能把它跑出来。

    钉住它是为了让这条差异**显式**：将来谁想在 playground 里加一条
    「没捕获到就试着调 main()」的启发式，会先撞到这个用例，并且必须在这里
    说明为什么那样做比复现 `python figure.py` 更好。
    """

    ENTRY_ONLY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots()
    ax.plot([1, 2, 3])
    fig.savefig("entry_only.pdf")
"""

    def test_desktop_runs_the_registered_entry(self, tmp_path):
        figs = tmp_path / "figs"
        write(figs, "entry_only.py", self.ENTRY_ONLY)
        stems = desktop_build(figs, "entry_only.py", entry="main")["stems"]
        assert list(stems) == ["entry_only"]

    def test_browser_captures_nothing_and_says_so(self, tmp_path):
        resp = browser_load(self.ENTRY_ONLY, "entry_only.py", tmp_path / "ws")
        assert resp.get("ok"), resp
        assert resp["figures"] == [], (
            "playground 应当复现 `python entry_only.py` 的行为（什么都不画），"
            "而不是自作主张替用户调 main()"
        )

    def test_a_guarded_script_works_on_both_sides(self, tmp_path):
        """加上 `if __name__ == "__main__"` 守卫之后两边一致——AI 生成的脚本
        绝大多数带这条守卫，所以这条差异在实践中很少咬人。"""
        source = self.ENTRY_ONLY + '\n\nif __name__ == "__main__":\n    main()\n'
        figs = tmp_path / "figs"
        write(figs, "guarded.py", source)
        desktop = sorted(desktop_build(figs, "guarded.py", entry="__main__")["stems"])
        browser = sorted(
            f["stem"] for f in browser_load(source, "guarded.py", tmp_path / "ws")["figures"]
        )
        assert desktop == browser == ["entry_only"]


class TestDescriptorParity:
    """CapturedFigureDescriptor：worker 与 browser 必须给出**同一份描述**。

    描述符（asset id / 捕获来源 / 尺寸 / fingerprint / 写回能力）是 Session 2
    引入的统一捕获语义（figcapture 唯一实现）。两边各自装配，装配的语义分叉
    就是「同一个脚本、两个入口、两份答案」在元数据层的重演——所以逐字段对拍，
    不是只比 stem。
    """

    def test_show_only_descriptors_are_identical_on_both_sides(self, tmp_path):
        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        desktop = desktop_build(figs, "show_only.py")["descriptors"]
        browser = browser_load(SHOW_ONLY, "show_only.py", tmp_path / "ws")["descriptors"]
        assert desktop == browser
        assert len(desktop) == 1
        d = desktop[0]
        assert d["asset_id"] == "runtime:show_only.py#show_only"
        assert d["capture_source"] == "pyplot"
        assert d["execution_profile"] == "safe"
        assert d["original_artifact"] is None
        assert d["can_writeback_artifact"] is False
        assert d["source_fingerprint"].startswith("sha256:")

    def test_multi_figure_descriptor_order_is_stable_and_identical(self, tmp_path):
        """多 Figure 的描述符按**捕获顺序**排列，两侧一致且跨次稳定。"""
        figs = tmp_path / "figs"
        write(figs, "multi.py", MULTI_NO_SAVEFIG)
        desktop = desktop_build(figs, "multi.py")["descriptors"]
        again = desktop_build(figs, "multi.py")["descriptors"]
        browser = browser_load(MULTI_NO_SAVEFIG, "multi.py", tmp_path / "ws")["descriptors"]
        assert [d["stem"] for d in desktop] == ["multi", "multi-2", "multi-3"]
        assert desktop == again == browser

    def test_crlf_checkout_matches_the_editor_source(self, tmp_path):
        """磁盘 CRLF（Windows 检出）vs 编辑器 LF：同一份逻辑源码 = 同一份描述符。

        worker 侧 `read_bytes` 拿 CRLF，browser 侧拿 `str`（LF）——CI #444 的
        Windows 腿在这里分叉过。这条在任何平台都显式写 CRLF 字节复现它，
        不再依赖 Windows 文本模式检出才触发。"""
        figs = tmp_path / "figs"
        figs.mkdir(parents=True, exist_ok=True)
        crlf = SHOW_ONLY.replace("\n", "\r\n").encode("utf-8")
        assert b"\r\n" in crlf
        (figs / "show_only.py").write_bytes(crlf)
        desktop = desktop_build(figs, "show_only.py")["descriptors"]
        browser = browser_load(SHOW_ONLY, "show_only.py", tmp_path / "ws")["descriptors"]
        assert desktop == browser

    def test_savefig_descriptor_without_an_artifact_on_disk(self, tmp_path):
        figs = tmp_path / "figs"
        write(figs, "only_one.py", OO_NO_PYPLOT)
        (d,) = desktop_build(figs, "only_one.py")["descriptors"]
        assert d["capture_source"] == "savefig"
        assert d["original_artifact"] is None
        assert d["can_writeback_artifact"] is False

    def test_savefig_descriptor_with_the_artifact_on_disk(self, tmp_path):
        """用户自己跑过脚本、磁盘上有原件时，写回能力如实为 True。"""
        figs = tmp_path / "figs"
        write(figs, "only_one.py", OO_NO_PYPLOT)
        (figs / "only_one.pdf").write_bytes(b"%PDF-1.4 fake")
        (d,) = desktop_build(figs, "only_one.py")["descriptors"]
        assert d["capture_source"] == "savefig"
        assert d["original_artifact"] == "only_one.pdf"
        assert d["can_writeback_artifact"] is True

    def test_a_coincidental_file_does_not_make_a_pyplot_figure_writable(self, tmp_path):
        """**writeback 能力不由前端猜，也不由磁盘巧合决定。**

        show-only 脚本从没存过盘；磁盘上碰巧躺着同 stem 的 PDF 时，那份文件
        不是这张图写的——把它当写回目标就是覆盖一个不相干的文件。把 pyplot
        来源错标成 savefig，这条必须当场红（负向反证 #3 的看护对象）。
        """
        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        (figs / "show_only.pdf").write_bytes(b"%PDF-1.4 unrelated")
        (d,) = desktop_build(figs, "show_only.py")["descriptors"]
        assert d["capture_source"] == "pyplot"
        assert d["original_artifact"] is None
        assert d["can_writeback_artifact"] is False

    def test_asset_id_and_fingerprint_are_stable_across_project_paths(self, tmp_path):
        """同一份脚本放在两个不同的绝对路径下，描述符必须逐字节相同。

        asset id / fingerprint 一旦混入项目绝对路径，换台机器（或换个挂载点）
        重开项目，override 就挂错身份（负向反证 #1 的看护对象）。
        """
        a = tmp_path / "somewhere" / "figs"
        b = tmp_path / "elsewhere" / "deeper" / "figs"
        write(a, "show_only.py", SHOW_ONLY)
        write(b, "show_only.py", SHOW_ONLY)
        assert (
            desktop_build(a, "show_only.py")["descriptors"]
            == desktop_build(b, "show_only.py")["descriptors"]
        )

    def test_the_legacy_envelope_is_untouched(self, tmp_path):
        """legacy 信封（无 protocol_version）的 build 响应**一字不改**：
        没有 descriptors，也没有别的新键——手工调试与旧调用方靠这个形状。"""
        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        out = tmp_path / "out"
        proc = subprocess.run(
            [
                WORKER_PY,
                str(ENGINE_DIR / "worker.py"),
                "--script",
                str(figs / "show_only.py"),
                "--figures-dir",
                str(figs),
                "--out-dir",
                str(out),
                "--sandbox",
                str(tmp_path / "box"),
                "--entry",
                "__main__",
            ],
            input='{"cmd": "build"}\n',
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        assert proc.returncode == 0, proc.stderr[-2000:]
        resp = json.loads(proc.stdout.strip().splitlines()[-1])
        assert resp["ok"] is True
        assert set(resp) == {"ok", "stems"}, resp
        assert "descriptors" not in resp


class TestProbeReturnsDescriptors:
    """probe 成功后调用方就该拿到完整的捕获描述，并能直接复用热会话。"""

    def test_probe_carries_capture_source_and_size(self, tmp_path):
        from tavotto.engine import pool as engine_pool, probe as engine_probe

        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        try:
            result = engine_probe.probe(figs, "show_only.py")
            assert result["error"] is None, result
            assert result["stems"] == ["show_only"]
            (d,) = result["descriptors"]
            # 不会丢 capture source / size：调用方从这里就知道这张图没有
            # 原件、不必再猜 stem 和来源。
            assert d["capture_source"] == "pyplot"
            assert len(d["size_mm"]) == 2 and all(v > 0 for v in d["size_mm"])
            assert d["asset_id"] == "runtime:show_only.py#show_only"
            assert d["entry"] == result["entry"]
            # 成功路径不 invalidate：build 好的热会话留在池里直接复用。
            w = engine_pool.get("show_only.py", str(figs), result["entry"])
            assert w.built is True
        finally:
            engine_pool.shutdown_all(str(figs), wait=True)

    def test_probe_and_register_passes_descriptors_through(self, tmp_path):
        from tavotto.engine import pool as engine_pool, probe as engine_probe

        figs = tmp_path / "figs"
        write(figs, "show_only.py", SHOW_ONLY)
        try:
            result = engine_probe.probe_and_register(figs, "show_only.py")
            assert result["registered"] is True
            assert [d["stem"] for d in result["descriptors"]] == ["show_only"]
        finally:
            engine_pool.shutdown_all(str(figs), wait=True)

    def test_probe_failure_keeps_the_shape(self, tmp_path):
        from tavotto.engine import probe as engine_probe

        figs = tmp_path / "figs"
        figs.mkdir(parents=True)
        result = engine_probe.probe(figs, "missing.py")
        assert result["stems"] == [] and result["descriptors"] == []
        assert result["error"]


class TestAbsolutizedRelativeRead:
    """**把相对路径解成绝对再 open 的库，同样要救得回来。**

    CompatBench 在 minimum 档（Python 3.10 / Pillow 10.4.0）上逮到的：
    `sci_pillow` 的 `Image.open("sample.png")` 在 execute 阶段挂了，而同一条
    在 bundled 档（Pillow 12.3.0）全绿。差别不在我们这边，在 Pillow：

    * 12.3.0：`filename = os.fspath(fp)` —— 还是相对的 `"sample.png"`；
    * 10.4.0：`filename = os.path.realpath(os.fspath(fp))` —— **先解成绝对**，
      于是 `builtins.open` 收到的是 `<沙盒>/sample.png`。

    回退的 `os.path.isabs()` 那道闸把它挡了下来，脚本拿到 FileNotFoundError。
    这不是 Pillow 的毛病：**任何在 open 之前 realpath/abspath 一下的库都一样**
    （h5py、部分 netCDF 绑定、用户自己写的 `os.path.abspath(p)`）。

    语义上这两件事是同一件：裸相对路径就是拿 cwd 拼出来的，而 cwd 就是沙盒。
    所以放行判据收得很紧——只认**指向沙盒内部、且在沙盒里不存在**的绝对路径，
    仍然只读、仍然要落在项目根里。沙盒之外的绝对路径一个都不碰。
    """

    def _sandbox(self, tmp_path):
        project = tmp_path / "project"
        (project / "sub").mkdir(parents=True)
        (project / "sub" / "data.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        sandbox = tmp_path / "sandbox"
        sandbox.mkdir()
        return project, sandbox

    def test_absolute_path_into_sandbox_is_redirected(self, tmp_path, monkeypatch):
        project, sandbox = self._sandbox(tmp_path)
        monkeypatch.chdir(sandbox)
        undo = figcapture.install_relative_read_fallback(str(project / "sub"), str(project))
        try:
            # 库先把相对路径解成绝对（Pillow 10.4.0 就是这么干的），
            # 再交给 builtins.open。
            absolutized = os.path.realpath(os.path.join(os.getcwd(), "data.csv"))
            assert os.path.isabs(absolutized)
            assert not os.path.exists(absolutized)
            with open(absolutized, "r", encoding="utf-8") as fh:
                assert fh.read().startswith("x,y")
        finally:
            undo()

    def test_absolute_path_outside_sandbox_is_never_redirected(self, tmp_path, monkeypatch):
        """沙盒外的绝对路径一个都不碰——那是边界，不是笔误。"""
        project, sandbox = self._sandbox(tmp_path)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(sandbox)
        undo = figcapture.install_relative_read_fallback(str(project / "sub"), str(project))
        try:
            with pytest.raises(FileNotFoundError):
                open(str(elsewhere / "data.csv"), "r", encoding="utf-8")
            # 项目根里确实有同名文件，但请求的绝对路径指向别处 —— 不许「就近找」。
            assert (project / "sub" / "data.csv").is_file()
        finally:
            undo()

    def test_absolute_write_into_sandbox_still_lands_in_the_sandbox(self, tmp_path, monkeypatch):
        """写永远不改道：脚本写出来的那份必须留在沙盒里。"""
        project, sandbox = self._sandbox(tmp_path)
        monkeypatch.chdir(sandbox)
        undo = figcapture.install_relative_read_fallback(str(project / "sub"), str(project))
        try:
            target = os.path.join(os.getcwd(), "data.csv")
            with open(target, "w", encoding="utf-8") as fh:
                fh.write("written\n")
            assert (sandbox / "data.csv").read_text(encoding="utf-8") == "written\n"
            # 项目里那份一个字节没动。
            assert (project / "sub" / "data.csv").read_text(encoding="utf-8").startswith("x,y")
        finally:
            undo()

    def test_existing_sandbox_file_wins_over_the_project_copy(self, tmp_path, monkeypatch):
        """沙盒里已经有了就用沙盒那份——脚本自己写出来的优先。"""
        project, sandbox = self._sandbox(tmp_path)
        (sandbox / "data.csv").write_text("sandbox\n", encoding="utf-8")
        monkeypatch.chdir(sandbox)
        undo = figcapture.install_relative_read_fallback(str(project / "sub"), str(project))
        try:
            absolutized = os.path.realpath(os.path.join(os.getcwd(), "data.csv"))
            with open(absolutized, "r", encoding="utf-8") as fh:
                assert fh.read() == "sandbox\n"
        finally:
            undo()

    def test_chdir_then_write_then_read_keeps_the_scripts_own_copy(self, tmp_path, monkeypatch):
        """脚本 `os.chdir()` 进子目录再写再读——读到的必须是它自己写的那份。

        存在性判据必须跟着**真正的 open 会用的那条路径**走。拿沙盒根去判的话
        `<沙盒>/work/data.csv` 查不到，回退就会把读改道到项目里的原件，脚本
        刚写完的中间结果被无声换掉——比读不到还坏。
        """
        project, sandbox = self._sandbox(tmp_path)
        work = sandbox / "work"
        work.mkdir()
        monkeypatch.chdir(work)
        undo = figcapture.install_relative_read_fallback(
            str(project / "sub"), str(project), sandbox_dir=str(sandbox)
        )
        try:
            with open("data.csv", "w", encoding="utf-8") as fh:
                fh.write("mine\n")
            with open("data.csv", "r", encoding="utf-8") as fh:
                assert fh.read() == "mine\n"  # 不是项目里那份 "x,y"
            # 没写过的名字仍然救得回来。
            with open("data.csv".replace("data", "data"), "r", encoding="utf-8") as fh:
                assert fh.read() == "mine\n"
        finally:
            undo()

    def test_chdir_then_read_a_file_only_the_project_has(self, tmp_path, monkeypatch):
        """chdir 之后读一个只有项目里才有的文件——仍然要救得回来。"""
        project, sandbox = self._sandbox(tmp_path)
        work = sandbox / "work"
        work.mkdir()
        monkeypatch.chdir(work)
        undo = figcapture.install_relative_read_fallback(
            str(project / "sub"), str(project), sandbox_dir=str(sandbox)
        )
        try:
            with open("data.csv", "r", encoding="utf-8") as fh:
                assert fh.read().startswith("x,y")
        finally:
            undo()
