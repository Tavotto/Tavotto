"""safe worker：`savefig(P)` 之后读回 P，读到的是脚本刚存的那份（ADR 0239 D1 第 1 条）。

用户反馈的形状：`fig.savefig("out.png")` → `Image.open("out.png").save("out.tiff")`、`fig.savefig("out.pdf")` → 打开 PDF 做字形自检。
以前 savefig 被拦截后什么都不写，读回判 `safe_file_operation_blocked` → 整个脚本在 native 里重跑，那次运行一结束图就不能再编辑。

现在：脚本（或它 import 的本地模块）里有读回图片 / PDF 的写法时，被拦截的 savefig 在本次运行的暂存覆盖层里真写一份，之后的读、状态查询、
复制、改名、删除都看它。**项目里（以及项目外的目标位置）一个字节不写**；没有读回写法的脚本照旧不多渲染。

全部用真 safe worker 子进程与真文件。
"""

# ruff: noqa: F811 — 夹具从兄弟文件导入复用
from __future__ import annotations

import json
import subprocess
import textwrap

import pytest

from tavotto.engine import figcapture
from test_worker_overlay import (  # noqa: F401
    MODES,
    WORKER_PY,
    _blocked,
    _ok,
    _run,
    needs_worker,
    world,
)


def _seen(world) -> dict:
    return json.loads(world[1].read_text(encoding="utf-8"))


def _worker_has(module: str) -> bool:
    return (
        WORKER_PY is not None
        and subprocess.run([WORKER_PY, "-c", f"import {module}"], capture_output=True).returncode
        == 0
    )


READBACKS = {
    "image_open": "from PIL import Image\nwith Image.open(P) as im:\n    im.load(); v = list(im.size)",
    "plt_imread": "v = list(plt.imread(P).shape[1::-1])",
    "open_rb": "import struct\nwith open(P, 'rb') as f:\n    b = f.read()\nv = list(struct.unpack('>II', b[16:24]))",
    "read_bytes": "import struct\nb = Path(P).read_bytes()\nv = list(struct.unpack('>II', b[16:24]))",
}


@needs_worker
@MODES
@pytest.mark.parametrize("stale", [False, True], ids=["fresh", "stale"])
@pytest.mark.parametrize("name", READBACKS)
def test_reading_a_saved_figure_back_sees_what_was_just_saved(world, project_mode, stale, name):
    root, _ = world
    if stale:  # 上一次在终端里跑出来的旧图：读到它就是静默用错数据
        (root / "stage.png").write_bytes(b"stale-old-image")
    p = "'stage.png'" if project_mode else "str(here / 'stage.png')"
    body = f"P = {p}\nfig.set_size_inches(3, 2)\nfig.savefig(P, dpi=100)\n{READBACKS[name]}\nnote(v=v)\n"
    seen, resp = _ok(world, body, project_mode=project_mode)
    assert seen == {"v": [300, 200]}
    assert "stage" in resp["stems"], "savefig 照旧是捕获"
    assert (root / "stage.png").exists() is stale


@needs_worker
def test_the_reported_tiff_conversion_runs_in_safe(world):
    """反馈原形：公共绘图库里存 PNG、转 LZW TIFF。读回写在 import 来的模块里，不在脚本正文。"""
    root, _ = world
    (root / "figure_style.py").write_text(
        textwrap.dedent(
            """\
            from PIL import Image
            def export(fig, stem):
                fig.savefig(f"{stem}.pdf")
                fig.savefig(f"{stem}.png", dpi=100)
                with Image.open(f"{stem}.png") as im:
                    im.convert("RGB").save(f"{stem}.tiff", compression="tiff_lzw")
                    return list(im.size)
            """
        ),
        encoding="utf-8",
    )
    body = (
        "sys.path.insert(0, str(here))\nimport figure_style\nfig.set_size_inches(3, 2)\n"
        "note(v=figure_style.export(fig, str(here / 'out')))\n"
    )
    _worker, resp = _run(world, body)
    assert set(resp["stems"]) == {"out"}
    assert not (root / "out.png").exists() and not (root / "out.pdf").exists()
    # 脚本自己另存的文件照旧真落盘（ADR 0239 裁决 1）
    assert (root / "out.tiff").read_bytes()[:4] in (b"II*\0", b"MM\0*")


@needs_worker
@pytest.mark.parametrize("where", ["sandbox", "sibling"])
def test_targets_outside_the_project_are_read_back_but_never_written(world, tmp_path, where):
    """沙盒里的相对路径，与项目旁边的 `../figures`：同样读得回，真实位置不写。"""
    side = tmp_path / "figures"
    side.mkdir()
    (side / "Stage.png").write_bytes(b"old")
    p = "'Stage.png'" if where == "sandbox" else repr(str(side / "Stage.png"))
    body = f"from PIL import Image\nP = {p}\nfig.set_size_inches(3, 2)\nfig.savefig(P, dpi=100)\nnote(v=list(Image.open(P).size))\n"
    seen, _resp = _ok(world, body)
    assert seen == {"v": [300, 200]}
    assert (side / "Stage.png").read_bytes() == b"old"


@pytest.mark.no_project_copy
@needs_worker
def test_state_queries_and_file_operations_agree_with_the_saved_copy(world, tmp_path):
    root, _ = world
    side = tmp_path / "side"
    side.mkdir()
    (side / "final.png").write_bytes(b"old")
    body = f"""\
from PIL import Image
P = here / "Stage.png"
fig.savefig(P, dpi=100)
n = len(P.read_bytes())
same = [os.path.getsize(P) == n, P.stat().st_size == n, os.stat(P).st_size == n, P.exists(), os.path.isfile(P)]
shutil.copy2(P, {str(side)!r})
os.replace(P, here / "moved.png")
gone = not P.exists()
moved = Image.open(here / "moved.png").size == (640, 480)
fig.savefig(P, dpi=100)
os.replace(P, {str(side / "final.png")!r})
out = Image.open({str(side / "final.png")!r}).size == (640, 480)
os.remove({str(side / "final.png")!r})
note(same=same, gone=gone, moved=moved, out=out)
"""
    seen, resp = _ok(world, body)
    assert seen == {"same": [True] * 5, "gone": True, "moved": True, "out": True}
    assert (side / "final.png").read_bytes() == b"old", "改名 / 删除不许落到项目外的真实文件上"
    assert [p.name for p in side.glob("[Ss]tage*")] == ["Stage.png"], (
        "复制照旧真落盘，名字大小写不变"
    )
    assert resp["runtime"]["fidelity"]["blocked"] == []


@needs_worker
@pytest.mark.skipif(not _worker_has("pymupdf"), reason="渲染解释器里没有 pymupdf")
@pytest.mark.parametrize("stale", [False, True], ids=["fresh", "stale"])
def test_a_pdf_opened_by_a_c_library_is_the_saved_one(world, stale):
    """反馈原形之二：`pymupdf.open(P)` 在 C 里打开文件，覆盖层的 `open` 包装够不着，要在它自己的入口换路径。"""
    root, _ = world
    if stale:
        subprocess.run(
            [WORKER_PY, "-c", "import sys,pymupdf; d=pymupdf.open(); d.new_page(); d.save(sys.argv[1])",
             str(root / "out.pdf")],
            check=True,
        )  # fmt: skip
    body = """\
def audit(p):
    import pymupdf
    with pymupdf.open(p) as doc:
        return doc[0].get_text()
ax.set_title("JustSaved")
fig.savefig(here / "out.pdf")
note(found="JustSaved" in audit(here / "out.pdf"))
"""
    seen, _resp = _ok(world, body)
    assert seen == {"found": True}


@needs_worker
def test_a_later_save_replaces_the_copy(world):
    body = """\
from PIL import Image
P = here / "s.png"
fig.set_size_inches(3, 2); fig.savefig(P, dpi=100); a = Image.open(P).size
fig.set_size_inches(4, 2); fig.savefig(P, dpi=100); b = Image.open(P).size
note(v=[a, b])
"""
    seen, _resp = _ok(world, body)
    assert seen == {"v": [[300, 200], [400, 200]]}


@pytest.mark.no_project_copy
@needs_worker
def test_a_failed_save_never_lets_the_previous_version_stand_in(world):
    """第二版没写成（直接运行里 savefig 会抛）：读回第一版就是静默用错数据，必须判 blocked。"""
    body = """\
from PIL import Image
P = here / "s.png"
fig.savefig(P, dpi=100)
fig.savefig(P, dpi="bad")
note(v=Image.open(P).size)
"""
    _blocked(world, body)


@needs_worker
def test_user_code_that_runs_while_saving_still_goes_through_the_overlay(world):
    """draw 回调是用户代码：存 b.png 期间读 a.png，读到的必须是刚存的那份，不是项目里的旧图。"""
    root, _ = world
    (root / "a.png").write_bytes(b"stale")
    body = """\
seen = []
fig.savefig(here / "a.png")
fig.canvas.mpl_connect("draw_event", lambda e: seen.append(open(here / "a.png", "rb").read(4) == b"\\x89PNG"))
fig.savefig(here / "b.png")
note(seen=sorted(set(seen)))
"""
    seen, _resp = _ok(world, body)
    assert seen == {"seen": [True]}


@pytest.mark.no_project_copy
@needs_worker
def test_rewriting_a_saved_figure_with_open_still_lands_in_the_project(world):
    """后处理后写回原名：脚本自己 `open('wb')` 的写入照旧真落盘（ADR 0239 裁决 1），之后读到的也是它写的。"""
    root, _ = world
    body = """\
P = here / "s.png"
fig.savefig(P)
data = open(P, "rb").read()
with open(P, "wb") as f:
    f.write(b"mine" + data[:4])
note(v=open(P, "rb").read(4).decode())
"""
    _worker, resp = _run(world, body)
    assert (root / "s.png").read_bytes() == b"mine\x89PNG"
    assert resp["runtime"]["fidelity"]["blocked"] == []


APPEND = {
    "open_ab": "with open(P, 'ab') as f:\n    f.write(b'tail')",
    "open_r_plus": "with open(P, 'r+b') as f:\n    f.seek(0, 2); f.write(b'tail')",
    "path_open": "with P.open('a+b') as f:\n    f.write(b'tail')",
    "os_open": "fd = os.open(P, os.O_WRONLY | os.O_APPEND | getattr(os, 'O_BINARY', 0))\nos.write(fd, b'tail'); os.close(fd)",
}


@pytest.mark.no_project_copy
@needs_worker
@MODES
@pytest.mark.parametrize("stale", [False, True], ids=["fresh", "stale"])
@pytest.mark.parametrize("name", APPEND)
def test_postprocessing_a_saved_figure_in_place_lands_in_the_project(
    world, project_mode, stale, name
):
    """追加 / 读写打开存过的图：真实文件 = 这次存的图 + 脚本的改动，不能改在随后丢掉的副本上。"""
    root, _ = world
    if stale:
        (root / "s.png").write_bytes(b"stale-old-image")
    body = f"P = here / 's.png'\nfig.savefig(P)\nopen(P, 'rb').read()\n{APPEND[name]}\nnote(v=P.read_bytes()[-4:].decode())\n"
    worker, resp = _run(world, body, project_mode=project_mode)
    assert _seen(world) == {"v": "tail"}
    data = (root / "s.png").read_bytes()
    assert data.startswith(b"\x89PNG") and data.endswith(b"tail")
    assert resp["runtime"]["fidelity"]["blocked"] == []


# 截断重写：不带 `O_CREAT` 的那种要求真实文件已经在（原先只删了覆盖层副本，打开直接 FileNotFoundError）
TRUNCATE = {
    "open_wb": "with open(P, 'wb') as f:\n    f.write(b'tail')",
    "os_open_no_creat": "fd = os.open(P, os.O_WRONLY | os.O_TRUNC | getattr(os, 'O_BINARY', 0))\nos.write(fd, b'tail'); os.close(fd)",
}


@pytest.mark.no_project_copy
@needs_worker
@MODES
@pytest.mark.parametrize("stale", [False, True], ids=["fresh", "stale"])
@pytest.mark.parametrize("name", TRUNCATE)
def test_rewriting_a_saved_figure_in_place_lands_in_the_project(world, project_mode, stale, name):
    root, _ = world
    if stale:
        (root / "s.png").write_bytes(b"stale-old-image")
    body = f"P = here / 's.png'\nfig.savefig(P)\nopen(P, 'rb').read()\n{TRUNCATE[name]}\nnote(v=P.read_bytes().decode())\n"
    worker, resp = _run(world, body, project_mode=project_mode)
    assert _seen(world) == {"v": "tail"}
    assert (root / "s.png").read_bytes() == b"tail"
    assert resp["runtime"]["fidelity"]["blocked"] == []


@needs_worker
def test_appending_after_deleting_a_saved_figure_starts_an_empty_file(world):
    root, _ = world
    (root / "s.png").write_bytes(b"stale-old-image")
    body = """\
P = here / "s.png"
fig.savefig(P)
open(P, "rb").read()
os.remove(P)
with open(P, "ab") as f:
    f.write(b"new")
note(v=open(P, "rb").read().decode())
"""
    worker, _resp = _run(world, body)
    assert _seen(world) == {"v": "new"}
    assert (root / "s.png").read_bytes() == b"new"


SPAWN = "import subprocess\nsubprocess.run([sys.executable, '-c', 'pass'])\n"


@pytest.mark.no_project_copy
@needs_worker
def test_a_subprocess_after_a_readback_is_not_trusted(world):
    """子进程读的是真实位置上的旧图：脚本用过副本又起了子进程，这次就不算 safe 成功，由回退在真实文件上跑。"""
    (world[0] / "s.png").write_bytes(b"stale")
    _blocked(world, "fig.savefig(here / 's.png')\nopen(here / 's.png', 'rb').read()\n" + SPAWN)


@needs_worker
def test_a_subprocess_without_a_readback_is_as_before(world):
    """没用过副本的脚本起子进程：与以前一样成功（盲区照旧写在 `unobserved` 里）。"""
    _seen, resp = _ok(world, "os.stat(here / 'cache.csv')\nfig.savefig(here / 's.png')\n" + SPAWN)
    assert "s" in resp["stems"]


@pytest.mark.no_project_copy
@needs_worker
@pytest.mark.parametrize("end", ["raise RuntimeError('x')", "sys.exit(3)"])
def test_a_script_that_fails_after_a_readback_is_retried_on_real_files(world, end):
    _blocked(world, f"fig.savefig(here / 's.png')\nopen(here / 's.png', 'rb').read()\n{end}\n")


@pytest.mark.no_project_copy
@needs_worker
def test_probing_a_renamed_figure_is_still_blocked(world):
    """改名之后的目的地：探测答「在」以后可能交给认不出的 C 读取器，照旧判 blocked（ADR 0239 D1 第 3 条未放开）。"""
    (world[0] / "final.png").write_bytes(b"stale")
    _blocked(
        world,
        "fig.savefig(here / 's.png')\nopen(here / 's.png', 'rb').read()\n"
        "os.replace(here / 's.png', here / 'final.png')\nos.path.exists(here / 'final.png')\n",
    )


@pytest.mark.no_project_copy
@needs_worker
def test_a_script_without_a_readback_does_not_render_twice(world):
    """没有读回写法：savefig 照旧只捕获、不渲染（否则每个脚本首图都要多等一遍存盘）。"""
    body = """\
import numpy as np
np.loadtxt(here / "cache.csv"); json.load(open(OUT)) if OUT.exists() else None
draws = []
fig.canvas.mpl_connect("draw_event", lambda e: draws.append(1))
real = type(fig.canvas).print_figure
type(fig.canvas).print_figure = lambda *a, **k: (draws.append(2), real(*a, **k))[1]
fig.savefig(here / "a.png"); fig.savefig(here / "a.pdf")
type(fig.canvas).print_figure = real
note(draws=draws)
"""
    seen, resp = _ok(world, body)
    assert seen == {"draws": []} and "a" in resp["stems"]


@pytest.mark.no_project_copy
@needs_worker
def test_an_unrecognised_readback_still_falls_back(world):
    """认不出的读回写法：不渲染副本，账本照旧判 blocked（由 0127 回退兜底），不许读到旧图还算成功。"""
    (world[0] / "s.png").write_bytes(b"stale")
    body = "rd = getattr(__import__('builtins'), 'op' + 'en')\nfig.savefig(here / 's.png')\nrd(here / 's.png', 'rb').read()\n"
    _blocked(world, body)


@pytest.mark.no_project_copy
@needs_worker
def test_the_ops_switch_keeps_the_old_behaviour(world, monkeypatch):
    monkeypatch.setenv("TAVOTTO_SAFE_OVERLAY", "0")
    _blocked(world, "fig.savefig(here / 's.png')\nopen(here / 's.png', 'rb').read()\n")


@pytest.mark.parametrize(
    "source, want",
    [
        ("Image.open(p)", {"binary"}),
        ("from cv2 import imread as load", {"binary"}),
        ("from PIL.Image import open as o", {"binary", "text"}),
        ("fitz.open(p)", {"binary"}),
        ("plt.imread(p)", {"binary"}),
        ("PdfReader(p)", {"binary"}),
        ("shutil.copy(a, b)", {"binary", "text"}),
        ("open(p, 'rb')", {"binary", "text"}),
        ("open(p, mode='rb')", {"binary", "text"}),
        ("p.read_text()", {"text"}),
        ("open(p)", {"text"}),
        ("open(p, 'w')", set()),
        ("df.copy()", set()),
        ("pd.read_csv(p)", set()),
        ("plt.savefig(p)", set()),
        ("def broken(", set()),
    ],
)
def test_readback_shapes(source, want):
    assert figcapture.saved_file_readers(source.encode()) == want
