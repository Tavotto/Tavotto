"""worker 协议 round-trip：build → override → 全量列表还原 → export 保真。

本进程不 import matplotlib——spawn pool.find_worker_python() 找到的科学栈
解释器跑 engine/worker.py，走真实 stdin/stdout JSON 协议。覆盖：
  * 拦截 savefig 捕获 Figure（合成脚本走 paper_style.save 方言）
  * override 全量列表语义：缺失 key 自动恢复原值（undo 的基础）
  * export 应用 patches 后的 PDF 矢量文字保真
  * 协议 v1 信封（文件末尾一节）：回显、错误 code、hash 自检、legacy 兼容
"""

import json
import math
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import pymupdf
import pytest

from support.pipedrain import StderrDrain
from support.previewkit import preview_file
from tavotto.engine import patchspec, pool, project_watch

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

FIG_SCRIPT = """\
import matplotlib.pyplot as plt
from paper_style import save

def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [1, 0, 2], label="series-a")
    ax.set_title("Original Title")
    ax.set_xlabel("x label")
    ax.set_ylabel("Signal (cm$^{-1}$)")
    ax.legend()
    save(fig, "TestFig_a")

    fig3d = plt.figure(figsize=(3, 2))
    ax3 = fig3d.add_subplot(projection="3d")
    ax3.plot([0, 1], [0, 1], [0, 1])
    ax3.set_title("3D Title")
    ax3.set_zlabel("z depth")
    save(fig3d, "TestFig_3d")

    fig2, ax2 = plt.subplots(figsize=(3, 2))
    ax2.scatter([0, 1, 2], [2, 1, 0], label="pts")
    ax2.plot([0, 1, 2], [0, 1, 2], label="ln-b")
    ax2.plot([0, 1, 2], [2, 2, 2], label="ln-c")
    ax2.legend()
    save(fig2, "TestFig_sc")
"""

PAPER_STYLE_STUB = """\
def save(fig, stem, outdir="figures"):
    fig.savefig(f"{stem}.pdf")
"""


def _drain(proc, timeout=10) -> str:
    """把 worker 已经写出的 stderr 收上来（进程已死时会立刻读到 EOF）。"""
    drain = getattr(proc, "stderr_drain", None)
    if drain is not None:
        return drain.tail(4000, wait=timeout) or "（无 stderr 输出）"
    box: list = []
    t = threading.Thread(target=lambda: box.append(proc.stderr.read()), daemon=True)
    t.start()
    t.join(timeout)
    return (box[0] if box else "") or "（无 stderr 输出）"


def _rpc(proc, obj, timeout=120):
    """发一条命令读一行回应。

    读取放在线程里加超时，而不是 `select.select`——Windows 的 select 只接受
    socket，对管道会直接 WinError 10038。产品侧的 pool.py 本来就是阻塞
    readline，这里只是给测试补一个卡死时的保险丝。
    """
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()

    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    assert not reader.is_alive(), f"worker 超时（{timeout}s）: {obj.get('cmd')}"
    line = box[0] if box else ""
    # 空行 = stdout 到了 EOF = worker 死了。光断言 `assert ''` 什么也看不出来，
    # 把子进程的 stderr 一并带上——worker 的 traceback 全在那儿。
    assert line, f"worker 无响应: {obj.get('cmd')}\n--- worker stderr ---\n{_drain(proc)}"
    resp = json.loads(line)
    assert resp.get("ok"), f"{resp.get('error', resp)}\n{resp.get('traceback', '')}"
    return resp


def _text_value(manifest, gid):
    for el in manifest["elements"]:
        if el["gid"] == gid:
            for f in el.get("editable", []):
                if f["prop"] == "text":
                    return f["value"]
    raise AssertionError(f"manifest 中找不到 {gid} 的 text 字段")


def _spawn(script: Path, figs: Path, tmp_path: Path, entry: str = "main"):
    proc = subprocess.Popen(
        [
            WORKER_PY,
            str(pool.WORKER_PY),
            "--script",
            str(script),
            "--figures-dir",
            str(figs),
            "--out-dir",
            str(tmp_path / "out"),
            "--sandbox",
            str(tmp_path / "sandbox"),
            "--entry",
            entry,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
    )  # 同 pool.py：管道钉死 UTF-8
    proc.stderr_drain = StderrDrain(
        proc
    )  # 与子进程并发排空 stderr（support/pipedrain.py；#549 Windows 分片的教训）
    return proc


@pytest.fixture
def worker(tmp_path):
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "paper_style.py").write_text(PAPER_STYLE_STUB, encoding="utf-8")
    (figs / "fig_test.py").write_text(FIG_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_test.py", figs, tmp_path)
    yield proc, tmp_path / "out", tmp_path
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


def test_full_roundtrip(worker):
    proc, out, tmp = worker

    # ---- build：savefig 拦截捕获 Figure，不写真实文件 ----
    resp = _rpc(proc, {"cmd": "build"})
    assert "TestFig_a" in resp["stems"]
    assert not list((tmp / "figures").glob("*.pdf")), "build 期间不得写出真实图文件"

    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )

    # ---- override：改标题 ----
    patch = [{"gid": title_gid, "prop": "text", "value": "Changed Title"}]
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": patch})
    assert _text_value(resp["manifest"], title_gid) == "Changed Title"
    assert preview_file(out, "TestFig_a", ".svg").exists()  # 预览 SVG 已重出

    # ---- 全量列表语义：空列表 = 撤销全部，自动恢复原值 ----
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": []})
    assert _text_value(resp["manifest"], title_gid) == "Original Title"

    # ---- export：应用 patches 全质量导出，矢量文字保真 ----
    pdf = tmp / "export.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_a",
            "patches": patch,
            "path": str(pdf),
            "format": "pdf",
            "dpi": 600,
        },
    )
    with pymupdf.open(pdf) as doc:
        text = doc[0].get_text()
    assert "Changed Title" in text
    assert "series-a" in text  # 图例也在

    # ---- 未知 stem 结构化报错，进程不退出 ----
    _assert_unknown_stem(proc)


def test_export_is_state_neutral(worker):
    """export 是**一次性动作**，不得把它那组 patches 留在常驻 figure 上。

    真实后果：历史版本恢复（重放旧 patches）和画布导出（每个面板各带一套
    overrides）之后，热会话的真实状态与前端手里的 lastPatches 错位——override
    的「全量列表」语义会拿着错的 applied 表去还原，用户看到的图开始漂。
    看护方式与 preview_png 同构：导出前后的 render_png 必须逐字节相同。
    """
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )

    patch = [{"gid": title_gid, "prop": "text", "value": "Hot Session Title"}]
    _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": patch})
    resp = _rpc(proc, {"cmd": "render_png", "stem": "TestFig_a", "width": 400})
    png_before = Path(resp["path"]).read_bytes()

    # 用另一组 patches 导出（空列表 = 脚本原始状态，与热会话状态截然不同）
    pdf = tmp / "neutral.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_a",
            "patches": [],
            "path": str(pdf),
            "format": "pdf",
            "dpi": 200,
        },
    )
    with pymupdf.open(pdf) as doc:
        assert "Original Title" in doc[0].get_text()  # 导出确实用的是自己那组

    resp = _rpc(proc, {"cmd": "render_png", "stem": "TestFig_a", "width": 400})
    png_after = Path(resp["path"]).read_bytes()
    assert png_after == png_before, "export 污染了热会话状态"


def test_export_stays_state_neutral_when_it_fails(worker):
    """导出**失败**时同样要还原——异常路径才是最需要这条纪律的地方。

    `try` 曾经起在 `apply()` 与 `mkdir()` 之后，只护住 savefig。可这两步才是
    会抛的那两步（目标目录不可写、路径过长、Windows 上被占用），于是失败一次
    就把这次导出专用的 patches 留在了常驻 figure 上。画布合成导出用的是**热
    会话**逐个面板应用各自的 overrides，一次没还原，后面每个面板都画错。
    这里用「把目标目录做成一个文件」制造 mkdir 失败，不依赖权限位（CI 上常以
    root 跑，chmod 挡不住它）。
    """
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )

    patch = [{"gid": title_gid, "prop": "text", "value": "Hot Session Title"}]
    _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": patch})
    resp = _rpc(proc, {"cmd": "render_png", "stem": "TestFig_a", "width": 400})
    png_before = Path(resp["path"]).read_bytes()

    blocker = tmp / "blocker"  # 是文件，不是目录 → mkdir 必炸
    blocker.write_bytes(b"x")
    # 手写协议：_rpc 断言 ok=True，而本例要的正是一次失败（同 _assert_unknown_stem）
    proc.stdin.write(
        json.dumps(
            {
                "cmd": "export",
                "stem": "TestFig_a",
                "patches": [],
                "path": str(blocker / "nope.pdf"),
                "format": "pdf",
                "dpi": 200,
            }
        )
        + "\n"
    )
    proc.stdin.flush()
    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(120)
    assert not reader.is_alive() and box and box[0], "worker 对失败的导出无回应"
    assert json.loads(box[0])["ok"] is False, "导出本该失败"

    resp = _rpc(proc, {"cmd": "render_png", "stem": "TestFig_a", "width": 400})
    assert Path(resp["path"]).read_bytes() == png_before, "失败的导出污染了热会话状态"


def _pos_of(manifest, gid):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    return next(f["value"] for f in el.get("editable", []) if f["prop"] == "position")


def test_axes3d_position_roundtrip(worker):
    """3D 子图放开 position：可拖动（resizable）、可移动、全量列表恢复原位。
    Axes3D.set_position 后 matplotlib 按盒比例微调 x/w，断言按 y 落位判定。"""
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_3d", ".json").read_text(encoding="utf-8"))
    ax = next(el for el in man["elements"] if el["role"] == "axes3d")
    assert ax.get("resizable") is True
    pos0 = _pos_of(man, ax["gid"])

    patch = [{"gid": ax["gid"], "prop": "position", "value": [0.3, 0.55, 0.4, 0.4]}]
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_3d", "patches": patch})
    pos1 = _pos_of(resp["manifest"], ax["gid"])
    assert abs(pos1[1] - 0.55) < 0.1, pos1  # y 明显移向目标
    assert pos1[1] - pos0[1] > 0.2  # 相对原位确实动了

    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_3d", "patches": []})
    pos2 = _pos_of(resp["manifest"], ax["gid"])
    assert pos2 == pytest.approx(pos0, abs=0.05)


def _field(manifest, gid, prop):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    return next((f for f in el.get("editable", []) if f["prop"] == prop), None)


def test_axes3d_zlabel_exposed_with_labelpad(worker):
    """3D 的 z 轴标签要可选中（此前漏注册）；不可拖（mplot3d 每帧重算位置，
    set_label_coords 无效），位置微调走 labelpad。"""
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_3d", ".json").read_text(encoding="utf-8"))
    zl = next(e for e in man["elements"] if e["gid"].endswith(".zlabel"))
    assert zl["draggable"] is False
    assert _field(man, zl["gid"], "text")["value"] == "z depth"
    pad0 = _field(man, zl["gid"], "labelpad")["value"]

    patch = [{"gid": zl["gid"], "prop": "labelpad", "value": 25}]
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_3d", "patches": patch})
    assert _field(resp["manifest"], zl["gid"], "labelpad")["value"] == 25

    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_3d", "patches": []})
    assert _field(resp["manifest"], zl["gid"], "labelpad")["value"] == pytest.approx(pad0)


def test_axes3d_axis_arrows_roundtrip(worker):
    """3D 轴箭头：开关 + 样式旋钮 + 全量列表还原；导出走 do_3d_projection
    的私有几何助手，matplotlib 升版时此处最先报警。"""
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_3d", ".json").read_text(encoding="utf-8"))
    ax = next(el for el in man["elements"] if el["role"] == "axes3d")
    assert _field(man, ax["gid"], "axis_arrows")["value"] is False

    patch = [
        {"gid": ax["gid"], "prop": "axis_arrows", "value": True},
        {"gid": ax["gid"], "prop": "arrow_color", "value": "#CC0000"},
        {"gid": ax["gid"], "prop": "arrow_width", "value": 1.2},
    ]
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_3d", "patches": patch})
    assert _field(resp["manifest"], ax["gid"], "axis_arrows")["value"] is True
    assert _field(resp["manifest"], ax["gid"], "arrow_color")["value"].lower() == "#cc0000"
    assert resp.get("warnings") == []  # 私有助手可用，没有「应用失败」

    # 带箭头导出 PDF：draw 路径（含投影现算落边）不炸即为过；文字仍矢量
    pdf = tmp / "arrows3d.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_3d",
            "patches": patch,
            "path": str(pdf),
            "format": "pdf",
            "dpi": 600,
        },
    )
    with pymupdf.open(pdf) as doc:
        assert "3D Title" in doc[0].get_text()

    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_3d", "patches": []})
    assert _field(resp["manifest"], ax["gid"], "axis_arrows")["value"] is False


def test_scatter_marker_roundtrip(worker):
    """散点 marker 可整体替换（set_paths），全量列表语义可恢复原始路径。"""
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_sc", ".json").read_text(encoding="utf-8"))
    sc = next(e for e in man["elements"] if e["role"] == "scatter")
    f = _field(man, sc["gid"], "marker")
    assert f is not None and f["value"] == "original"
    assert "s" in f["options"]

    patch = [{"gid": sc["gid"], "prop": "marker", "value": "s"}]
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_sc", "patches": patch})
    assert _field(resp["manifest"], sc["gid"], "marker")["value"] == "s"

    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_sc", "patches": []})
    assert _field(resp["manifest"], sc["gid"], "marker")["value"] == "original"


def test_legend_entry_order_roundtrip(worker):
    """图例条目顺序：按原始序号排列重建图例盒；空列表恢复原序。"""
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_sc", ".json").read_text(encoding="utf-8"))
    leg = next(e for e in man["elements"] if e["role"] == "legend")
    f = _field(man, leg["gid"], "entry_order")
    assert f is not None and f["value"] == [0, 1, 2]
    labels0 = list(f["options"])
    assert len(labels0) == 3

    patch = [{"gid": leg["gid"], "prop": "entry_order", "value": [2, 0, 1]}]
    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_sc", "patches": patch})
    f2 = _field(resp["manifest"], leg["gid"], "entry_order")
    assert f2["value"] == [2, 0, 1]
    # options 按**原始序**（ADR 0034）：options[value[k]] 是显示位 k 上的字，
    # 重排后 options 本身不动
    assert f2["options"] == labels0

    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_sc", "patches": []})
    f3 = _field(resp["manifest"], leg["gid"], "entry_order")
    assert f3["value"] == [0, 1, 2]
    assert f3["options"] == labels0

    # 重排后导出的 PDF 图例文字仍是矢量（重建型属性不破坏导出）
    pdf = tmp / "order.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_sc",
            "patches": patch,
            "path": str(pdf),
            "format": "pdf",
            "dpi": 600,
        },
    )
    with pymupdf.open(pdf) as doc:
        text = doc[0].get_text()
    for lab in labels0:
        assert lab in text


def _assert_unknown_stem(proc):
    """未知 stem 要回结构化错误而不是让 worker 退出。

    这里手写协议（而非走 _rpc）是因为 _rpc 断言 ok=True，正好是本例要否定的。
    """
    proc.stdin.write(json.dumps({"cmd": "override", "stem": "nope", "patches": []}) + "\n")
    proc.stdin.flush()
    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(30)
    assert not reader.is_alive() and box and box[0], "worker 对未知 stem 无回应"
    resp = json.loads(box[0])
    assert resp["ok"] is False and "nope" in resp["error"]
    assert proc.poll() is None

    _rpc(proc, {"cmd": "ping"})


def test_fontfamily_override_syncs_mathtext(worker):
    """改字体必须连 $…$ 上下标一起改。set_fontfamily 只影响正文，mathtext
    仍按自己的字体集渲染——修好前正文换成衬线、上标还是 DejaVu Sans，
    同一个文字框里两种字体。几何级看护：导出 PDF 后 ylabel 区域内的
    所有字形（含上标的 −1）字体族必须一致。"""
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    el = next(
        e
        for e in man["elements"]
        for f in e.get("editable", [])
        if f["prop"] == "text" and "cm$^{-1}$" in str(f["value"])
    )
    patch = [{"gid": el["gid"], "prop": "fontfamily", "value": "serif"}]
    _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": patch})

    pdf = tmp / "font_export.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_a",
            "patches": patch,
            "path": str(pdf),
            "format": "pdf",
            "dpi": 600,
        },
    )
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        w, h = page.rect.width, page.rect.height
        bx, by, bw, bh = el["bbox"]
        clip = pymupdf.Rect(bx * w - 2, by * h - 2, (bx + bw) * w + 2, (by + bh) * h + 2)
        fonts = {
            s["font"]
            for blk in page.get_text("rawdict", clip=clip)["blocks"]
            for ln in blk.get("lines", [])
            for s in ln.get("spans", [])
        }
    assert fonts, "ylabel 区域抽不到文字"
    assert all("Serif" in f for f in fonts), f"上下标没跟着换字体: {fonts}"

    # 撤销（全量列表语义）后 math 字体集也要回到原生状态：再导出，上标回到 Sans
    _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": []})
    pdf2 = tmp / "font_export_undo.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_a",
            "patches": [],
            "path": str(pdf2),
            "format": "pdf",
            "dpi": 600,
        },
    )
    with pymupdf.open(pdf2) as doc:
        fonts2 = {
            s["font"]
            for blk in doc[0].get_text("rawdict", clip=clip)["blocks"]
            for ln in blk.get("lines", [])
            for s in ln.get("spans", [])
        }
    assert fonts2 and all("Serif" not in f for f in fonts2), f"撤销未还原 math 字体: {fonts2}"


def test_non_ascii_survives_the_pipe(worker):
    """图内文字含非 ASCII（中文 / µ / ⁻¹）时协议不能崩。

    回归看护：worker 用 ensure_ascii=False 写 JSON，Windows 的默认 stdio 编码
    跟系统区域走（cp1252/cp936），不钉死 UTF-8 就会 UnicodeEncodeError 把
    worker 打死——症状是「worker 无响应」，而不是一条能看懂的错误。
    """
    proc, out, tmp = worker
    _rpc(proc, {"cmd": "build"})
    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )

    tricky = "反应速率 µm·h⁻¹ ±0.5 ℃"
    resp = _rpc(
        proc,
        {
            "cmd": "override",
            "stem": "TestFig_a",
            "patches": [{"gid": title_gid, "prop": "text", "value": tricky}],
        },
    )
    assert _text_value(resp["manifest"], title_gid) == tricky

    pdf = tmp / "cjk.pdf"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_a",
            "patches": [{"gid": title_gid, "prop": "text", "value": tricky}],
            "path": str(pdf),
            "format": "pdf",
            "dpi": 300,
        },
    )
    assert pdf.is_file() and pdf.stat().st_size > 0
    assert proc.poll() is None, "worker 不该因为非 ASCII 文字退出"


PLAIN_SCRIPT = """\
import matplotlib.pyplot as plt
from pathlib import Path

OUT = Path(__file__).resolve().parent / "panels"
OUT.mkdir(parents=True, exist_ok=True)


def save_panel(fig, stem):
    # 文件名藏在变量里、stem 还是函数形参：静态扫描无从得知，只有运行时才知道
    fig.savefig(OUT / f"{stem}.pdf")
    plt.close(fig)          # 脚本自己关图；worker 的 CAPTURE 已持有引用


def main():
    for name in ("PlainFig_a", "PlainFig_b"):
        fig, ax = plt.subplots(figsize=(3, 2))
        ax.plot([0, 1], [1, 0])
        ax.set_title(name)
        save_panel(fig, name)
"""


ARROW_GRADIENT_SCRIPT = """\
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import to_rgb
from matplotlib.patches import FancyArrowPatch, PathPatch
from matplotlib.path import Path as MplPath


def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    x = np.linspace(0.0, 10.0, 60)
    curve = np.exp(-((x - 5.0) ** 2) / 2.0)
    ax.plot(x, curve, color="#111111")

    # 「形状渐变填充」的标准画法：imshow 竖直渐变 + PathPatch 裁剪
    verts = np.concatenate([np.column_stack((x, np.zeros_like(x))),
                            np.column_stack((x[::-1], curve[::-1]))])
    codes = np.full(len(verts), MplPath.LINETO, dtype=np.uint8)
    codes[0] = MplPath.MOVETO
    codes[-1] = MplPath.CLOSEPOLY
    clip = PathPatch(MplPath(verts, codes), transform=ax.transData,
                     facecolor="none", edgecolor="none")
    ax.add_patch(clip)
    rgb = np.asarray(to_rgb("#4C78A8"), dtype=float)
    light = rgb + (1.0 - rgb) * 0.82
    ramp = np.linspace(light, rgb, 256).reshape(256, 1, 3)
    rgba = np.concatenate([ramp, np.full((256, 1, 1), 0.82)], axis=2)
    image = ax.imshow(rgba, extent=(0.0, 10.0, 0.0, 1.0), origin="lower",
                      aspect="auto", interpolation="bicubic", zorder=1)
    image.set_clip_path(clip)

    # 独立箭头（add_patch）+ annotate 纯箭头，两条注册路径都要盖到
    arrow = FancyArrowPatch(posA=(5.0, 1.4), posB=(5.0, 1.05),
                            transform=ax.transData, arrowstyle="-|>",
                            linewidth=0.75, mutation_scale=7,
                            color="#76008A", zorder=11)
    ax.add_patch(arrow)
    ax.annotate("", xy=(3.0, 0.6), xytext=(2.0, 1.3),
                arrowprops=dict(arrowstyle="->", color="#2A6F3C"))

    ax.set_ylim(0, 1.6)
    fig.savefig("ArrowGrad.pdf")
"""


def _field_value(manifest, gid, prop):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    return next(f["value"] for f in el["editable"] if f["prop"] == prop)


def test_arrowpatch_and_gradient_fill_editable(tmp_path):
    """独立箭头（FancyArrowPatch / annotate）与单色渐变填充要能改。

    用户的 XPS 谱图脚本正是这两种画法：add_patch 的峰位箭头 + 「imshow 渐变
    + PathPatch 裁剪」的组分填充。此前两者都不在 manifest 里，界面上根本
    选不中。看护：manifest 暴露 → override 换色生效 → 空列表还原原值。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_ag.py").write_text(ARROW_GRADIENT_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_ag.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        resp = _rpc(proc, {"cmd": "override", "stem": "ArrowGrad", "patches": []})
        man = resp["manifest"]
        arrows = [e for e in man["elements"] if e["role"] == "arrow_patch"]
        # add_patch 的独立箭头 + annotate 的标注箭头都在
        assert {e["gid"] for e in arrows} >= {"axes_0.arrows_1", "axes_0.texts_0.arrow"}, [
            e["gid"] for e in arrows
        ]
        for e in arrows:
            assert e.get("bbox"), f"{e['gid']} 没有 bbox，画布上选不中"
        assert _field_value(man, "axes_0.arrows_1", "color").lower() == "#76008a"
        # 渐变位图暴露基色；真数据 imshow 不会有这个字段（检测为单色渐变才给）
        assert _field_value(man, "axes_0.images_0", "gradient_color").lower() == "#4c78a8"

        # 换色：箭头改红、渐变基色改绿
        patches = [
            {"gid": "axes_0.arrows_1", "prop": "color", "value": "#D00000"},
            {"gid": "axes_0.images_0", "prop": "gradient_color", "value": "#2A9D8F"},
        ]
        resp = _rpc(proc, {"cmd": "override", "stem": "ArrowGrad", "patches": patches})
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        man = resp["manifest"]
        assert _field_value(man, "axes_0.arrows_1", "color").lower() == "#d00000"
        assert _field_value(man, "axes_0.images_0", "gradient_color").lower() == "#2a9d8f"

        # 全量列表语义：空列表 = 全部还原
        resp = _rpc(proc, {"cmd": "override", "stem": "ArrowGrad", "patches": []})
        man = resp["manifest"]
        assert _field_value(man, "axes_0.arrows_1", "color").lower() == "#76008a"
        assert _field_value(man, "axes_0.images_0", "gradient_color").lower() == "#4c78a8"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_arrowpatch_endpoints_and_style_roundtrip(tmp_path):
    """独立箭头可自由挪动与改样式。

    - 独立箭头（add_patch）manifest 带 arrow_endpoints（figure 分数、y 向下），
      endpoints_frac override 拖到哪端点就落到哪；
    - arrowstyle / linestyle 可换、可还原（全量列表语义）；
    - 纯箭头注释（`annotate("", …)`）也出端点——它的拖动写注释的锚点，
      不写 patch（见 `test_pure_arrow_annotation_drags_via_its_anchors`）。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_ae.py").write_text(ARROW_GRADIENT_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_ae.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        resp = _rpc(proc, {"cmd": "override", "stem": "ArrowGrad", "patches": []})
        man = resp["manifest"]

        standalone = next(e for e in man["elements"] if e["gid"] == "axes_0.arrows_1")
        annotate = next(e for e in man["elements"] if e["gid"] == "axes_0.texts_0.arrow")
        pts = standalone.get("arrow_endpoints")
        assert pts and len(pts) == 2, standalone
        # 脚本里 posA=(5,1.4) 在 posB=(5,1.05) 上方：top-origin 下 A 的 fy 更小
        assert pts[0][1] < pts[1][1]
        assert all(0.0 <= v <= 1.0 for p in pts for v in p)
        # 纯箭头注释：[尾, 头] = [xytext, xy]。脚本里 xytext=(2.0, 1.3) 在 xy=(3.0, 0.6)
        # 左上方：top-origin 下尾的 fx 更小、fy 更小
        ann_pts = annotate.get("arrow_endpoints")
        assert ann_pts and ann_pts[0][0] < ann_pts[1][0] and ann_pts[0][1] < ann_pts[1][1]
        assert _field_value(man, "axes_0.arrows_1", "arrowstyle") == "-|>"
        assert _field_value(man, "axes_0.texts_0.arrow", "arrowstyle") == "->"
        assert _field_value(man, "axes_0.arrows_1", "linestyle") == "-"

        # 整体右移 0.1（figure 分数）+ 换样式
        moved = [round(pts[0][0] + 0.1, 4), pts[0][1], round(pts[1][0] + 0.1, 4), pts[1][1]]
        patches = [
            {"gid": "axes_0.arrows_1", "prop": "endpoints_frac", "value": moved},
            {"gid": "axes_0.arrows_1", "prop": "arrowstyle", "value": "->"},
            {"gid": "axes_0.arrows_1", "prop": "linestyle", "value": "--"},
        ]
        resp = _rpc(proc, {"cmd": "override", "stem": "ArrowGrad", "patches": patches})
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        man = resp["manifest"]
        el = next(e for e in man["elements"] if e["gid"] == "axes_0.arrows_1")
        got = el["arrow_endpoints"]
        for want, have in zip([moved[:2], moved[2:]], got):
            assert abs(want[0] - have[0]) < 0.01 and abs(want[1] - have[1]) < 0.01, (moved, got)
        assert _field_value(man, "axes_0.arrows_1", "arrowstyle") == "->"
        assert _field_value(man, "axes_0.arrows_1", "linestyle") == "--"

        # 全量列表语义：空列表 = 端点与样式全部还原
        resp = _rpc(proc, {"cmd": "override", "stem": "ArrowGrad", "patches": []})
        man = resp["manifest"]
        el = next(e for e in man["elements"] if e["gid"] == "axes_0.arrows_1")
        for want, have in zip(pts, el["arrow_endpoints"]):
            assert abs(want[0] - have[0]) < 0.01 and abs(want[1] - have[1]) < 0.01
        assert _field_value(man, "axes_0.arrows_1", "arrowstyle") == "-|>"
        assert _field_value(man, "axes_0.arrows_1", "linestyle") == "-"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


PURE_ARROW_SCRIPT = """\
import matplotlib.pyplot as plt


def main():
    fig = plt.figure(figsize=(4, 3))
    ax = fig.add_axes([0.1, 0.1, 0.8, 0.8])
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")
    # 用户流程图的 draw_arrow：纯箭头注释、数据坐标、两端各缩 2pt      texts_0
    ax.annotate("", xy=(40, 60), xytext=(20, 60),
                arrowprops=dict(arrowstyle="-|>", color="#4885B8", lw=1.8,
                                shrinkA=2, shrinkB=2))
    # 尾巴按 offset points 挂在头上                                   texts_1
    ax.annotate("", xy=(70, 30), xytext=(-30, 20), textcoords="offset points",
                arrowprops=dict(arrowstyle="->", color="#B34700"))
    # 两端都是子图分数                                                texts_2
    ax.annotate("", xy=(0.9, 0.9), xycoords="axes fraction",
                xytext=(0.7, 0.8), textcoords="axes fraction",
                arrowprops=dict(arrowstyle="->", color="#2A6F3C"))
    # 有字的注释：拖尾巴 = 拖字，字自己能拖；箭头不出端点                  texts_3
    ax.annotate("note", xy=(50, 10), xytext=(60, 20),
                arrowprops=dict(arrowstyle="->"))
    # 坐标系是 Artist：锚点要 renderer 才算得出，逆算不回去              texts_4
    ax.annotate("", xy=(0.5, 0.5), xycoords=ax.patch, xytext=(10, 90),
                arrowprops=dict(arrowstyle="->"))
    # 像素单位：逆算出的像素值随 dpi 漂（导出换 dpi 就落到别处），不出端点   texts_5 / 6
    ax.annotate("", xy=(30, 20), xytext=(-40, 0), textcoords="offset pixels",
                arrowprops=dict(arrowstyle="->"))
    ax.annotate("", xy=(200, 150), xycoords="figure pixels", xytext=(10, 10),
                arrowprops=dict(arrowstyle="->"))
    # 字号单位：锚点随注释字号缩放，改字号就漂，不出端点                 texts_7 / 8
    ax.annotate("", xy=(80, 80), xytext=(-3, -2), textcoords="offset fontsize",
                arrowprops=dict(arrowstyle="->"))
    ax.annotate("", xy=(0.2, 0.2), xycoords="axes fraction",
                xytext=(2, 3), textcoords="axes fontsize",
                arrowprops=dict(arrowstyle="->"))
    # points 坐标：负值照样从左下角线性延伸（3.8.4 / 3.10.8 / 3.11.1 实测），拖过边界
    # 不换参考角                                                         texts_9
    ax.annotate("", xy=(40, 150), xycoords="figure points",
                xytext=(20, 60), textcoords="axes points",
                arrowprops=dict(arrowstyle="->"))
    fig.savefig("PureArrow.pdf")
"""


def _pdf_stroke_bbox(pdf: Path, rgb: tuple[float, float, float]):
    """PDF 里指定描边色的矢量路径的并集框（PDF 点、y 向下）——导出件里箭头在哪。"""
    rects = []
    with pymupdf.open(pdf) as doc:
        page = doc[0]
        for d in page.get_drawings():
            c = d.get("color")
            if c and all(abs(a - b) < 0.01 for a, b in zip(c, rgb)):
                rects.append(d["rect"])
        size = (page.rect.width, page.rect.height)
    assert rects, f"导出件里没有 {rgb} 这支箭头"
    r = rects[0]
    for x in rects[1:]:
        r |= x
    return r, size


def test_pure_arrow_annotation_drags_via_its_anchors(tmp_path):
    """纯箭头注释（`annotate("", xy=…, xytext=…)`）可以拖，拖完不弹回。

    2026-09-24 用户的流程图：10 根箭头全是 `ax.annotate("", …)`，此前 manifest 不给
    端点——箭头 patch 每次 draw 都被注释机制按 xy / xyann 重定位，直接改 patch 下一帧
    就弹回。现在 `endpoints_frac` 写的是**注释本身的两个锚点**（经各自坐标系逆算）：

    - 可逆坐标系（data / offset points / axes fraction）出端点，[尾, 头] = [xytext, xy]；
      有字的注释、Artist 坐标系、像素单位（换 dpi 就漂）、字号单位（改字号就漂）不出
      （不伪造能力）；
    - 拖完：端点落在目标、**画出来的箭头**（patch 的 bbox）跟着平移、再渲染一次不弹回、
      导出的 PDF 里箭头在新位置；
    - 空列表还原：端点与 bbox 逐位回到脚本原样。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_pure_arrow.py").write_text(PURE_ARROW_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": []})["manifest"]
        el = {e["gid"]: e for e in man["elements"]}
        movable = ["axes_0.texts_0.arrow", "axes_0.texts_1.arrow", "axes_0.texts_2.arrow"]
        for gid in movable:
            pts = el[gid].get("arrow_endpoints")
            assert pts and len(pts) == 2, (gid, el[gid])
        for gid in (
            "axes_0.texts_3.arrow",
            "axes_0.texts_4.arrow",
            "axes_0.texts_5.arrow",
            "axes_0.texts_6.arrow",
            "axes_0.texts_7.arrow",
            "axes_0.texts_8.arrow",
        ):
            assert "arrow_endpoints" not in el[gid], gid
        # 用户的那根：数据坐标 (20,60) → (40,60)，水平向右；尾在左
        (tx, ty), (hx, hy) = el["axes_0.texts_0.arrow"]["arrow_endpoints"]
        assert tx < hx and ty == pytest.approx(hy, abs=1e-4)

        # 三根各自整体挪 (+0.1, +0.15)；offset 那根再单拖头（形状变了，尾不动）
        def shifted(gid, dx, dy):
            (ax_, ay_), (bx_, by_) = el[gid]["arrow_endpoints"]
            return [round(v, 4) for v in (ax_ + dx, ay_ + dy, bx_ + dx, by_ + dy)]

        targets = {gid: shifted(gid, 0.1, 0.15) for gid in movable}
        (oax, oay), (obx, oby) = el["axes_0.texts_1.arrow"]["arrow_endpoints"]
        targets["axes_0.texts_1.arrow"] = [oax, oay, round(obx + 0.12, 4), round(oby - 0.2, 4)]
        patches = [{"gid": g, "prop": "endpoints_frac", "value": v} for g, v in targets.items()]
        for _ in range(2):  # 第二遍 = 同一组 patch 再渲染一次：不弹回、幂等
            resp = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": patches})
            assert resp.get("warnings") in (None, []), resp.get("warnings")
            moved = {e["gid"]: e for e in resp["manifest"]["elements"]}
            for gid, want in targets.items():
                got = [v for p in moved[gid]["arrow_endpoints"] for v in p]
                assert got == pytest.approx(want, abs=2e-4), (gid, want, got)
            # 画出来的那支箭头真的走了（patch 的 bbox 由 draw 时的重定位决定——
            # 改的若是 patch 而不是注释，这里量到的就是弹回原处的那一支）
            for gid in ("axes_0.texts_0.arrow", "axes_0.texts_2.arrow"):
                b0, b1 = el[gid]["bbox"], moved[gid]["bbox"]
                assert b1[0] - b0[0] == pytest.approx(0.1, abs=2e-3), (gid, b0, b1)
                assert b1[1] - b0[1] == pytest.approx(0.15, abs=2e-3), (gid, b0, b1)
                assert b1[2:] == pytest.approx(b0[2:], abs=2e-3), (gid, b0, b1)

        # 导出件：用户那根（#4885B8）在 PDF 里也挪了 (+0.1, +0.15) 个图幅
        pdf0, pdf1 = tmp_path / "before.pdf", tmp_path / "after.pdf"
        for path, ps in ((pdf0, []), (pdf1, patches)):
            _rpc(
                proc,
                {
                    "cmd": "export",
                    "stem": "PureArrow",
                    "patches": ps,
                    "path": str(path),
                    "format": "pdf",
                    "dpi": 300,
                },
            )
        blue = (0x48 / 255, 0x85 / 255, 0xB8 / 255)
        r0, (pw, ph) = _pdf_stroke_bbox(pdf0, blue)
        r1, _ = _pdf_stroke_bbox(pdf1, blue)
        assert (r1.x0 - r0.x0) / pw == pytest.approx(0.1, abs=3e-3), (r0, r1)
        assert (r1.y0 - r0.y0) / ph == pytest.approx(0.15, abs=3e-3), (r0, r1)

        back = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": []})["manifest"]
        restored = {e["gid"]: e for e in back["elements"]}
        for gid in movable:
            assert restored[gid]["arrow_endpoints"] == el[gid]["arrow_endpoints"], gid
            assert restored[gid]["bbox"] == pytest.approx(el[gid]["bbox"], abs=1e-9), gid
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_annotation_endpoints_bind_to_empty_text_through_clear_drag_restore(tmp_path):
    """有字的注释：清空文字 → 拖箭头 → 恢复文字。端点那条 override 还留在列表里，但注释
    已不是纯箭头，它必须**失效**（#552 评审）：文字回到原处、箭头回到脚本原样、manifest
    不再出端点——否则这条看不见的 override 会继续改有字注释的 `xyann`，把字挪走。

    同一组 patch 的全新 worker 重放必须与热态一致（热态 ≠ 重放就是写回 409 的那类分岔）；
    而「文字清空 + 端点」这一组无论列表里谁先谁后，都落到拖过的位置。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_pure_arrow.py").write_text(PURE_ARROW_SCRIPT, encoding="utf-8")
    text_gid, arrow_gid = "axes_0.texts_3", "axes_0.texts_3.arrow"

    def els(resp):
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        return {e["gid"]: e for e in resp["manifest"]["elements"]}

    procs = []
    try:
        hot = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path)
        procs.append(hot)
        _rpc(hot, {"cmd": "build"})
        base = els(_rpc(hot, {"cmd": "override", "stem": "PureArrow", "patches": []}))
        assert "arrow_endpoints" not in base[arrow_gid]  # 有字：不出端点

        clear = {"gid": text_gid, "prop": "text", "value": ""}
        cleared = els(_rpc(hot, {"cmd": "override", "stem": "PureArrow", "patches": [clear]}))
        pts = cleared[arrow_gid].get("arrow_endpoints")
        assert pts, "文字清空后它就是纯箭头注释，应当出端点"
        target = [round(pts[0][0] + 0.1, 4), round(pts[0][1] - 0.1, 4), pts[1][0], pts[1][1]]
        drag = {"gid": arrow_gid, "prop": "endpoints_frac", "value": target}
        dragged = els(_rpc(hot, {"cmd": "override", "stem": "PureArrow", "patches": [clear, drag]}))
        got = [v for p in dragged[arrow_gid]["arrow_endpoints"] for v in p]
        assert got == pytest.approx(target, abs=2e-4)

        # 恢复文字：text 那条撤掉，端点那条还在
        restored = els(_rpc(hot, {"cmd": "override", "stem": "PureArrow", "patches": [drag]}))
        assert "arrow_endpoints" not in restored[arrow_gid]
        assert restored[text_gid]["anchor"] == pytest.approx(base[text_gid]["anchor"], abs=1e-6)
        assert restored[arrow_gid]["bbox"] == pytest.approx(base[arrow_gid]["bbox"], abs=1e-6)

        # 全新 worker 全量重放同一组 patch：与热态一致
        fresh = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path / "fresh")
        procs.append(fresh)
        _rpc(fresh, {"cmd": "build"})
        replay = els(_rpc(fresh, {"cmd": "override", "stem": "PureArrow", "patches": [drag]}))
        assert replay[text_gid]["anchor"] == pytest.approx(restored[text_gid]["anchor"], abs=1e-6)
        assert replay[arrow_gid]["bbox"] == pytest.approx(restored[arrow_gid]["bbox"], abs=1e-6)
        # 「清空 + 端点」两种列表序都落到拖过的位置（判据看这一轮将落成的文字，不看列表序）
        for order in ([clear, drag], [drag, clear]):
            # 每种列表序都从「字已恢复、端点失效」起步：上一轮的空文字不能替这一轮兜底
            els(_rpc(fresh, {"cmd": "override", "stem": "PureArrow", "patches": [drag]}))
            e = els(_rpc(fresh, {"cmd": "override", "stem": "PureArrow", "patches": order}))
            got = [v for p in e[arrow_gid]["arrow_endpoints"] for v in p]
            assert got == pytest.approx(target, abs=2e-4), order
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=10)


def test_restored_text_can_be_dragged_after_its_arrow_endpoints_went_stale(tmp_path):
    """清空文字 → 拖箭头 → 恢复文字 → **拖文字** → 再渲染一次：字停在拖过的位置（#552 第五轮）。

    恢复文字后端点那条 override 失效；失效这个裁决若被清掉，下一次无变化的渲染会把
    None ≠ False 当成「裁决变了」再撤一次锚点——xyann 被拽回原样，而没变的 pos_frac
    被跳过，字弹回去。全新 worker 重放同一组 patch（两种列表序）必须与热态一致。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_pure_arrow.py").write_text(PURE_ARROW_SCRIPT, encoding="utf-8")
    text_gid, arrow_gid = "axes_0.texts_3", "axes_0.texts_3.arrow"

    def els(proc, patches):
        resp = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": patches})
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        return {e["gid"]: e for e in resp["manifest"]["elements"]}

    procs = []
    try:
        hot = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path)
        procs.append(hot)
        _rpc(hot, {"cmd": "build"})
        base = els(hot, [])
        clear = {"gid": text_gid, "prop": "text", "value": ""}
        pts = els(hot, [clear])[arrow_gid]["arrow_endpoints"]
        drag_arrow = {
            "gid": arrow_gid,
            "prop": "endpoints_frac",
            "value": [round(pts[0][0] + 0.1, 4), round(pts[0][1] - 0.1, 4), pts[1][0], pts[1][1]],
        }
        els(hot, [clear, drag_arrow])
        els(hot, [drag_arrow])  # 恢复文字：端点失效
        a0 = base[text_gid]["anchor"]
        want = [round(a0[0] - 0.12, 4), round(a0[1] + 0.05, 4)]
        drag_text = {"gid": text_gid, "prop": "pos_frac", "value": want}
        first = els(hot, [drag_arrow, drag_text])
        again = els(hot, [drag_arrow, drag_text])  # 无变化的再渲染一次
        for e in (first, again):
            assert e[text_gid]["anchor"] == pytest.approx(want, abs=1e-3), e[text_gid]["anchor"]
            assert "arrow_endpoints" not in e[arrow_gid]

        fresh = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path / "fresh")
        procs.append(fresh)
        _rpc(fresh, {"cmd": "build"})
        for order in ([drag_arrow, drag_text], [drag_text, drag_arrow]):
            els(fresh, [])
            e = els(fresh, order)
            assert e[text_gid]["anchor"] == pytest.approx(again[text_gid]["anchor"], abs=1e-6)
            assert e[arrow_gid]["bbox"] == pytest.approx(again[arrow_gid]["bbox"], abs=1e-6)
    finally:
        for p in procs:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=10)


def test_points_anchors_dragged_across_their_reference_edge_stay_put(tmp_path):
    """points 坐标系的端点拖过参考边（坐标变号）：落在请求的图幅位置，再渲染一次也不跳。

    #552 第五轮评审担心「正值从左下角、负值从右上角算」——实测 3.8.4 / 3.10.8 / 3.11.1
    的 `_get_xy_transform` 都是从左下角线性延伸，负值不换参考角；这条用例把它钉住，
    matplotlib 哪天改回按符号选角，这里先红。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_pure_arrow.py").write_text(PURE_ARROW_SCRIPT, encoding="utf-8")
    gid = "axes_0.texts_9.arrow"
    proc = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": []})["manifest"]
        el = next(e for e in man["elements"] if e["gid"] == gid)
        assert el.get("arrow_endpoints"), el
        # 子图从 0.1 起：尾（axes points）拖到 0.03 = 越过子图左边、坐标变负；
        # 头（figure points）拖到 -0.02 = 越过图幅左边、坐标变负
        (_tx, ty), (_hx, hy) = el["arrow_endpoints"]
        target = [0.03, ty, -0.02, hy]
        patches = [{"gid": gid, "prop": "endpoints_frac", "value": target}]
        for _ in range(2):
            resp = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": patches})
            assert resp.get("warnings") in (None, []), resp.get("warnings")
            moved = next(e for e in resp["manifest"]["elements"] if e["gid"] == gid)
            got = [v for p in moved["arrow_endpoints"] for v in p]
            assert got == pytest.approx(target, abs=2e-4), got
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


CATEGORICAL_ARROW_SCRIPT = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(4, 3))
    groups = ["对照组", "处理 A", "处理 B"]
    ax.bar(groups, [3.1, 5.4, 4.2])
    ax.annotate("", xy=("处理 A", 5.6), xytext=("对照组", 3.3), arrowprops=dict(arrowstyle="->"))
    fig.savefig("CatArrow.pdf")
"""


def test_pure_arrow_on_categorical_axis_is_draggable(tmp_path):
    """坐标写成组名的纯箭头注释（分类轴）：出端点、拖动后落在请求处、预览与导出不抛。

    「一元素数组转 float」那一维由下一条用例单独钉：它在 matplotlib 3.8 上才出现，
    而 3.8 自己的 `Annotation._get_xy` 也是 `float(convert_xunits(x))`——把那条弃用当
    错误时 matplotlib 自己的 draw 先炸，端到端在任何一档上都量不到我们这一行。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_cat.py").write_text(CATEGORICAL_ARROW_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_cat.py", figs, tmp_path)
    gid = "axes_0.texts_0.arrow"
    try:
        built = _rpc(proc, {"cmd": "build"})
        assert built.get("ok"), built
        man = _rpc(proc, {"cmd": "override", "stem": "CatArrow", "patches": []})["manifest"]
        el = next(e for e in man["elements"] if e["gid"] == gid)
        pts = el.get("arrow_endpoints")
        assert pts and len(pts) == 2, el
        assert pts[0][0] < pts[1][0]  # 尾在「对照组」、头在「处理 A」
        target = [round(pts[0][0] + 0.05, 4), pts[0][1], round(pts[1][0] + 0.05, 4), pts[1][1]]
        patches = [{"gid": gid, "prop": "endpoints_frac", "value": target}]
        resp = _rpc(proc, {"cmd": "override", "stem": "CatArrow", "patches": patches})
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        moved = next(e for e in resp["manifest"]["elements"] if e["gid"] == gid)
        got = [v for p in moved["arrow_endpoints"] for v in p]
        assert got == pytest.approx(target, abs=2e-4), got
        png = _rpc(proc, {"cmd": "preview_png", "stem": "CatArrow", "patches": patches})
        assert png.get("ok") is True, png
        pdf = tmp_path / "cat.pdf"
        exp = _rpc(
            proc,
            {
                "cmd": "export",
                "stem": "CatArrow",
                "patches": patches,
                "path": str(pdf),
                "format": "pdf",
                "dpi": 300,
            },
        )
        assert exp.get("ok") is True, exp
        assert pdf.exists() and pdf.stat().st_size > 0
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


_UNIT_SCALAR_DRIVER = r"""
import sys, warnings
sys.path.insert(0, sys.argv[1])
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import overrides

fig, ax = plt.subplots()
ax.bar(["对照组", "处理 A", "处理 B"], [3.1, 5.4, 4.2])
ann = ax.annotate("", xy=("处理 A", 5.6), xytext=("对照组", 3.3), arrowprops=dict(arrowstyle="->"))
ax.figure.canvas.draw()
want = overrides.annotation_arrow_display(ann)

# matplotlib 3.8 的分类换算回**一元素数组**（3.10 / 3.11 回标量）：按 3.8 的形状喂，
# 与这台机器上装的是哪一档无关
cx, cy = ann.convert_xunits, ann.convert_yunits
ann.convert_xunits = lambda v: np.atleast_1d(np.asarray(cx(v), dtype=float))
ann.convert_yunits = lambda v: np.atleast_1d(np.asarray(cy(v), dtype=float))
with warnings.catch_warnings():
    warnings.simplefilter("error", DeprecationWarning)
    got = overrides.annotation_arrow_display(ann)
assert np.allclose(np.asarray(got), np.asarray(want)), (got, want)
print("OK")
"""


def test_annotation_anchor_conversion_takes_the_single_element_not_float_of_array():
    """注释锚点的单位换算结果是一元素数组时（matplotlib 3.8 的分类轴），取出那个元素再
    转数字，不对数组调 `float()`——后者在 NumPy ≥ 1.25 是 DeprecationWarning、将来报错，
    到那时图里有一根组名坐标的纯箭头注释，manifest 就建不出来。这里把那条弃用当错误，
    按 3.8 的返回形状喂换算函数：与装的是哪一档 matplotlib 无关，每档都量得到。"""
    engine = Path(__file__).resolve().parent.parent / "src" / "tavotto" / "engine"
    out = subprocess.run(
        [WORKER_PY, "-c", _UNIT_SCALAR_DRIVER, str(engine)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stdout + out.stderr
    assert out.stdout.strip().endswith("OK"), out.stdout


def test_pure_arrow_annotation_head_dragged_out_of_axes_stays_drawn(tmp_path):
    """头拖出子图范围也照画：'data' 锚点离开数据范围时 matplotlib 默认整条注释不画
    （`annotation_clip`）；端点是 figure 锚定的，拖到哪就画在哪。还原时 clip 一并还原。"""
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_pure_arrow.py").write_text(PURE_ARROW_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_pure_arrow.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "PureArrow", "patches": []})["manifest"]
        gid = "axes_0.texts_0.arrow"
        base = next(e for e in man["elements"] if e["gid"] == gid)
        (ax_, ay_), _head = base["arrow_endpoints"]
        # 子图占 [0.1, 0.9]：头挪到 0.97 已在数据范围之外
        value = [ax_, ay_, 0.97, ay_]
        resp = _rpc(
            proc,
            {
                "cmd": "override",
                "stem": "PureArrow",
                "patches": [{"gid": gid, "prop": "endpoints_frac", "value": value}],
            },
        )
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        moved = next(e for e in resp["manifest"]["elements"] if e["gid"] == gid)
        x, _y, w, _h = moved["bbox"]
        # 画出来了、且伸到了子图外（扣掉 shrinkB 与箭帽，右缘仍 > 0.93）
        assert x + w > 0.93, moved["bbox"]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


FLOWCHART_SHAPES_SCRIPT = """\
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch


def main():
    fig = plt.figure(figsize=(4, 3))
    ax = fig.add_axes([0.05, 0.05, 0.9, 0.9])
    ax.set_xlim(1, 100)     # 下界取 1：对数轴用例要把这条轴换成 log
    ax.set_ylim(0, 100)
    ax.axis("off")
    # 流程图的画法（2026-09-21 用户脚本）：圆角框 + 单独的 ax.text 标签
    ax.add_patch(FancyBboxPatch((10, 60), 30, 12, boxstyle="round,pad=1.2",
                                facecolor="#E8F2FA", edgecolor="#8BB7DA"))
    ax.text(25, 66, "step", ha="center", va="center")
    ax.axhspan(20, 30, alpha=0.2)                      # patches_1：混合 transform
    ax.bar([70, 85], [20, 35], width=8)                 # 柱：不是形状，不可拖
    fig.savefig("Shapes.pdf")
"""


def test_patch_shapes_are_draggable_via_pos_frac(tmp_path):
    """独立形状（FancyBboxPatch / axhspan 的 Rectangle …）可在画布上拖动。

    2026-09-21 用户反馈：流程图脚本里的框拖不动——从前 Patch family 只开样式，
    位置一条没有。契约：manifest 标 `draggable` + `anchor`（包围盒左下角、figure
    分数、y 向下）+ `drag_prop == "pos_frac"`；override 值是锚点该落到哪，bbox
    随之整体平移；空列表还原后锚点与包围盒逐位回到脚本原样。柱形系列**不**
    拖（位置是数据），它是伪元素，不在这条契约里。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_shapes.py").write_text(FLOWCHART_SHAPES_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_shapes.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": []})["manifest"]
        shapes = [e for e in man["elements"] if e["role"] == "patch"]
        assert [e["gid"] for e in shapes] == ["axes_0.patches_0", "axes_0.patches_1"], shapes
        for e in shapes:
            assert e["draggable"] is True, e
            assert e["drag_prop"] == "pos_frac", e
            # 锚点 = 包围盒左下角（y 向下：左下角的 fy 是 bbox 的底边）
            x, y, _w, h = e["bbox"]
            assert e["anchor"] == pytest.approx([x, y + h], abs=1e-6), e
        bars = next(e for e in man["elements"] if e["role"] == "bar_series")
        assert bars["draggable"] is False and "drag_prop" not in bars

        box = shapes[0]
        target = [round(box["anchor"][0] + 0.2, 4), round(box["anchor"][1] - 0.15, 4)]
        resp = _rpc(
            proc,
            {
                "cmd": "override",
                "stem": "Shapes",
                "patches": [{"gid": box["gid"], "prop": "pos_frac", "value": target}],
            },
        )
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        moved = next(e for e in resp["manifest"]["elements"] if e["gid"] == box["gid"])
        assert moved["anchor"] == pytest.approx(target, abs=1e-4)
        # 整个框跟着锚点平移（尺寸不变）
        assert moved["bbox"][0] - box["bbox"][0] == pytest.approx(0.2, abs=1e-4)
        assert moved["bbox"][1] - box["bbox"][1] == pytest.approx(-0.15, abs=1e-4)
        assert moved["bbox"][2:] == pytest.approx(box["bbox"][2:], abs=1e-6)
        # 标签是独立的 Text，不跟着框走（拖框只挪框；一起挪走多选）
        label0 = next(e for e in man["elements"] if e["gid"] == "axes_0.texts_0")
        label1 = next(e for e in resp["manifest"]["elements"] if e["gid"] == "axes_0.texts_0")
        assert label1["anchor"] == pytest.approx(label0["anchor"], abs=1e-6)

        back = _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": []})["manifest"]
        restored = next(e for e in back["elements"] if e["gid"] == box["gid"])
        assert restored["anchor"] == pytest.approx(box["anchor"], abs=1e-9)
        assert restored["bbox"] == pytest.approx(box["bbox"], abs=1e-9)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


SHARED_SCALE_SCRIPT = """\
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, PowerNorm

# 两张**自定义**色图（用户脚本就是 from_list 出来的）：兄弟各有各的，共用的只是 norm
GREEN_B = LinearSegmentedColormap.from_list("paper_b", ["#edf5df", "#3f942c"])
GREEN_C = LinearSegmentedColormap.from_list("paper_c", ["#fffef5", "#e5bd00"])


def main():
    rng = np.random.RandomState(0)
    fig, (ax_b, ax_c) = plt.subplots(1, 2, figsize=(4.6, 2.4))
    x = np.linspace(0.5, 2.0, 7)
    f = np.linspace(1.30, 1.52, 7)
    norm = PowerNorm(gamma=1.45, vmin=0.0, vmax=1.0)     # 一份 norm，两块网格
    mesh_b = ax_b.pcolormesh(x, f, rng.rand(7, 7), cmap=GREEN_B, norm=norm,
                             shading="nearest", rasterized=True)
    ax_c.pcolormesh(x, f, rng.rand(7, 7), cmap=GREEN_C, norm=norm,
                    shading="nearest", rasterized=True)
    for ax in (ax_b, ax_c):
        ax.set_ylim(1.34, 1.51)
    fig.colorbar(mesh_b, ax=ax_c)                        # 挂在 (b) 上、摆在 (c) 旁
    fig.savefig("Shared.pdf")
"""


def _cmap_original_name(manifest, gid):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    field = next(f for f in el["editable"] if f["prop"] == "cmap")
    return (field.get("cmap_original") or {}).get("name")


def test_colorbar_colormap_reaches_every_mappable_sharing_its_norm(tmp_path):
    """色条的色图落到**共用同一份 norm 对象**的每一块网格上，不只是 `cb.mappable`。

    2026-09-21 用户的 PRB 三联图：(b)(c) 两块 pcolormesh 传同一个 PowerNorm、色条
    挂在 (b) 上却摆在 (c) 旁边——从色条换色图只有 (b) 变，紧挨着色条的 (c) 纹丝
    不动。契约：manifest 的色条条目发 `scale_gids`（兄弟的 gid，不含 mappable
    本人）；色条的 cmap override 之后两块网格的 `cmap` 字段都是新值，兄弟也报
    `cmap_original`；空列表还原后两块都回脚本原样。上下限走共用的 norm，本来就
    一起变。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_shared.py").write_text(SHARED_SCALE_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_shared.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": []})["manifest"]
        cb = next(e for e in man["elements"] if e["role"] == "colorbar")
        assert cb["mappable_gid"] == "axes_0.collections_0"
        assert cb["scale_gids"] == ["axes_1.collections_0"]
        assert _field_value(man, "axes_0.collections_0", "cmap") == "paper_b"
        assert _field_value(man, "axes_1.collections_0", "cmap") == "paper_c"

        patches = [{"gid": cb["gid"], "prop": "cmap", "value": "plasma"}]
        resp = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": patches})
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        man = resp["manifest"]
        assert _field_value(man, "axes_0.collections_0", "cmap") == "plasma"
        assert _field_value(man, "axes_1.collections_0", "cmap") == "plasma", (
            "共用 norm 的兄弟没有跟着色条换色图"
        )
        assert _field_value(man, cb["gid"], "cmap") == "plasma"
        # 「脚本原样」各说各的：兄弟报的是它自己那张（paper_c），不是 mappable 的
        # （#474 评审：拿色条那条 key 的原样冒充兄弟的，选择器会画错、点回去还原成另一张）
        assert _cmap_original_name(man, "axes_0.collections_0") == "paper_b"
        assert _cmap_original_name(man, "axes_1.collections_0") == "paper_c"
        assert _cmap_original_name(man, cb["gid"]) == "paper_b"

        # 上下限：一处写、两块变（共用的 norm）
        patches.append({"gid": cb["gid"], "prop": "vmin", "value": 0.25})
        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": patches})["manifest"]
        assert _field_value(man, "axes_1.collections_0", "vmin") == pytest.approx(0.25)

        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": []})["manifest"]
        for gid, name in (
            ("axes_0.collections_0", "paper_b"),
            ("axes_1.collections_0", "paper_c"),
            (cb["gid"], "paper_b"),
        ):
            assert _field_value(man, gid, "cmap") == name, gid
            assert _field_value(man, gid, "vmin") == pytest.approx(0.0), gid
            assert _cmap_original_name(man, gid) is None, gid
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


TWO_COLORBARS_SCRIPT = SHARED_SCALE_SCRIPT.replace(
    "    fig.colorbar(mesh_b, ax=ax_c)                        # 挂在 (b) 上、摆在 (c) 旁\n",
    "    fig.colorbar(mesh_b, ax=ax_b)\n    fig.colorbar(mesh_c, ax=ax_c)\n",
).replace("    ax_c.pcolormesh(", "    mesh_c = ax_c.pcolormesh(")


def test_peer_colorbars_on_a_shared_scale_keep_their_own_originals(tmp_path):
    """两块共用 norm 的网格**各挂一条色条**：从 A 换色图两块都变、B 的字段跟着变，
    而 B 的 `cmap_original` 是它自己那块网格的（paper_c），不是 A 那块的（#474 评审
    第二轮：色条代理不是别名组的窄成员，「自己名下的原样」要经它的 mappable 去取）。"""
    assert (
        "mesh_c = ax_c.pcolormesh(" in TWO_COLORBARS_SCRIPT
        and "fig.colorbar(mesh_c" in TWO_COLORBARS_SCRIPT
    )
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_two.py").write_text(TWO_COLORBARS_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_two.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": []})["manifest"]
        cb_a, cb_b = [e for e in man["elements"] if e["role"] == "colorbar"]
        assert (cb_a["mappable_gid"], cb_b["mappable_gid"]) == (
            "axes_0.collections_0",
            "axes_1.collections_0",
        )
        assert cb_a["scale_gids"] == ["axes_1.collections_0"]
        assert cb_b["scale_gids"] == ["axes_0.collections_0"]

        patches = [{"gid": cb_a["gid"], "prop": "cmap", "value": "plasma"}]
        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": patches})["manifest"]
        for gid in ("axes_0.collections_0", "axes_1.collections_0", cb_a["gid"], cb_b["gid"]):
            assert _field_value(man, gid, "cmap") == "plasma", gid
        assert _cmap_original_name(man, cb_a["gid"]) == "paper_b"
        assert _cmap_original_name(man, cb_b["gid"]) == "paper_c", "B 报成了 A 那块的原样"
        assert _cmap_original_name(man, "axes_1.collections_0") == "paper_c"

        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": []})["manifest"]
        assert _field_value(man, cb_b["gid"], "cmap") == "paper_c"
        assert _cmap_original_name(man, cb_b["gid"]) is None

        # 只改兄弟自己的（窄 override）：**整组一起换**（用户裁决 2026-10-18，ADR 0135 修订：
        # 色阶组任一成员改 cmap = 整组改）。每个成员仍各报**自己**的脚本原样——A 与它的色条报
        # paper_b、B 与它的色条报 paper_c，谁也不拿对方的当自己的（#474 评审第五轮的初衷保留）
        narrow = [{"gid": "axes_1.collections_0", "prop": "cmap", "value": "cividis"}]
        man = _rpc(proc, {"cmd": "override", "stem": "Shared", "patches": narrow})["manifest"]
        for gid in ("axes_0.collections_0", "axes_1.collections_0", cb_a["gid"], cb_b["gid"]):
            assert _field_value(man, gid, "cmap") == "cividis", gid
        assert _cmap_original_name(man, "axes_0.collections_0") == "paper_b"
        assert _cmap_original_name(man, cb_a["gid"]) == "paper_b"
        assert _cmap_original_name(man, "axes_1.collections_0") == "paper_c"
        assert _cmap_original_name(man, cb_b["gid"]) == "paper_c"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


UNMAPPED_SIBLING_SCRIPT = """\
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap, PowerNorm

CM_A = LinearSegmentedColormap.from_list("paper_b", ["#edf5df", "#3f942c"])
CM_L = LinearSegmentedColormap.from_list("paper_l", ["#000000", "#ff0000"])


def main():
    rng = np.random.RandomState(0)
    fig, ax = plt.subplots(figsize=(4.0, 2.6))
    norm = PowerNorm(gamma=1.2, vmin=0.0, vmax=1.0)
    mesh = ax.pcolormesh(np.linspace(0, 1, 6), np.linspace(0, 1, 6), rng.rand(6, 6),
                         cmap=CM_A, norm=norm, shading="nearest")
    # 没有数组、颜色写死的线组：传了共用的 norm、也有 set_cmap，但它没在映射——
    # 归 `linecoll` 族，没有 cmap handler，原样采不到
    ax.add_collection(LineCollection([[(0.1, 1.1), (0.9, 1.1)]], colors="#804000",
                                     cmap=CM_L, norm=norm, linewidths=3))
    # 有数组的线组：映射着色、归通用 collection 族，是正经的色阶兄弟
    ax.add_collection(LineCollection([[(0.1, 1.2), (0.9, 1.2)]], array=np.array([0.7]),
                                     cmap=CM_L, norm=norm, linewidths=3))
    # 有数组、颜色却写死的线组：归通用族（有 handler），但映射没在生效——组员是，
    # 事实不发（换色图一个像素不动，界面不该摆「与色条共用色阶」）
    ax.add_collection(LineCollection([[(0.1, 1.25), (0.9, 1.25)]], array=np.array([0.3]),
                                     colors="#123456", cmap=CM_L, norm=norm, linewidths=3))
    ax.set_ylim(0, 1.3)
    fig.colorbar(mesh, ax=ax)
    fig.savefig("Unmapped.pdf")
"""


def test_scale_siblings_only_count_artists_whose_colormap_can_be_restored(tmp_path):
    """色阶兄弟只收原样采得到的：没在映射的线组即便传了共用的 norm 也不算
    （#474 评审第三轮——它没有 cmap handler，撤销时只能拿 mappable 的原样冒充）；
    有数组却把颜色写死的线组是结构上的组员、**事实不发**（第四轮——换色图一个像素
    不动，界面不摆假的「共用色阶」）；映射着色的线组是正经兄弟，色图跟着色条走、
    撤销回它自己的那张。"""
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_unmapped.py").write_text(UNMAPPED_SIBLING_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_unmapped.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Unmapped", "patches": []})["manifest"]
        cb = next(e for e in man["elements"] if e["role"] == "colorbar")
        plain = next(e for e in man["elements"] if e["role"] == "linecoll")
        mapped, fixed = [
            e
            for e in man["elements"]
            if e["role"] == "collection" and e["gid"] != cb["mappable_gid"]
        ]
        # 写死颜色的那条有数组、归通用族，但它的 cmap 字段本来就不宣称（映射没在生效）
        assert not any(f["prop"] == "cmap" for f in fixed["editable"])
        assert cb["scale_gids"] == [mapped["gid"]], cb.get("scale_gids")
        assert plain["gid"] not in cb["scale_gids"] and fixed["gid"] not in cb["scale_gids"]
        assert _field_value(man, mapped["gid"], "cmap") == "paper_l"

        patches = [{"gid": cb["gid"], "prop": "cmap", "value": "plasma"}]
        man = _rpc(proc, {"cmd": "override", "stem": "Unmapped", "patches": patches})["manifest"]
        assert _field_value(man, mapped["gid"], "cmap") == "plasma"
        assert _cmap_original_name(man, mapped["gid"]) == "paper_l"

        man = _rpc(proc, {"cmd": "override", "stem": "Unmapped", "patches": []})["manifest"]
        assert _field_value(man, mapped["gid"], "cmap") == "paper_l"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


GATED_COLORBAR_SCRIPT = """\
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import PowerNorm


def main():
    rng = np.random.RandomState(0)
    fig, ax = plt.subplots(figsize=(4.0, 2.6))
    norm = PowerNorm(gamma=1.2, vmin=0.0, vmax=1.0)
    ax.pcolormesh(np.linspace(0, 1, 6), np.linspace(0, 1, 6), rng.rand(6, 6),
                  cmap="Greens", norm=norm, shading="nearest")
    # 色条挂在**映射着色的线组**上；给它设过 edgecolor 之后映射就断了
    lc = LineCollection([[(0.1, 1.15), (0.9, 1.15)]], array=np.array([0.7]),
                        cmap="Greens", norm=norm, linewidths=4)
    ax.add_collection(lc)
    ax.set_ylim(0, 1.3)
    fig.colorbar(lc, ax=ax)
    fig.savefig("Gated.pdf")
"""


def test_scale_coverage_survives_the_colorbars_own_gate(tmp_path):
    """色条自己的映射断了（它的线组被设了 edgecolor）→ 三个色阶控件收起来，
    但 `scale_gids`（覆盖关系）**照发**：先前写下的色条 cmap override 仍在给兄弟上色，
    兄弟页「回到脚本原样」要靠它找到那条 override 并清掉（#474 评审第七轮）。「兄弟页
    摆不摆链接」由前端按色条有没有 cmap 字段判（`colorScalePanels.test.tsx`）。"""
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_gated.py").write_text(GATED_COLORBAR_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_gated.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Gated", "patches": []})["manifest"]
        cb = next(e for e in man["elements"] if e["role"] == "colorbar")
        mesh = next(
            e
            for e in man["elements"]
            if e["role"] == "collection" and e["gid"] != cb["mappable_gid"]
        )
        assert cb["scale_gids"] == [mesh["gid"]]
        assert any(f["prop"] == "cmap" for f in cb["editable"])

        # 先从色条换色图（兄弟跟着变），再把色条的线组设死边色：控件收起、覆盖照报
        recolor = {"gid": cb["gid"], "prop": "cmap", "value": "plasma"}
        kill = {"gid": cb["mappable_gid"], "prop": "edgecolor", "value": "#804000"}
        man = _rpc(proc, {"cmd": "override", "stem": "Gated", "patches": [recolor]})["manifest"]
        assert _field_value(man, mesh["gid"], "cmap") == "plasma"
        man = _rpc(proc, {"cmd": "override", "stem": "Gated", "patches": [recolor, kill]})[
            "manifest"
        ]
        cb2 = next(e for e in man["elements"] if e["gid"] == cb["gid"])
        assert not any(f["prop"] == "cmap" for f in cb2["editable"]), "映射断了色条还给 cmap"
        assert cb2["scale_gids"] == [mesh["gid"]], (
            "覆盖关系随控件一起消失，兄弟找不到该清的 override"
        )
        assert _field_value(man, mesh["gid"], "cmap") == "plasma"
        assert any(
            f["prop"] == "cmap"
            for f in next(e for e in man["elements"] if e["gid"] == mesh["gid"])["editable"]
        )

        # 兄弟页「回到脚本原样」= 清整组（含那条色条的 override）→ 兄弟回 Greens
        man = _rpc(proc, {"cmd": "override", "stem": "Gated", "patches": [kill]})["manifest"]
        assert _field_value(man, mesh["gid"], "cmap") == "Greens"
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_closed_figure_still_builds(tmp_path):
    """脚本 `savefig` 完就 `plt.close(fig)` 时仍要能起来。

    matplotlib 3.11 起 plt.close 会把 canvas 退回 FigureCanvasBase——它没有
    get_renderer，量包围盒时直接 AttributeError，整张图一个元素都出不来。
    「存完就 close」是极常见写法（examples/figures/paper_style.py 就这么写），
    manifest 必须自己补 Agg canvas，不能指望脚本把 figure 留成什么样。
    这条用例在旧版 matplotlib 上恒过，只有装了新版才有意义——CI 特意装最新版。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_closed.py").write_text(PLAIN_SCRIPT, encoding="utf-8")

    proc = _spawn(figs / "fig_closed.py", figs, tmp_path)
    try:
        resp = _rpc(proc, {"cmd": "build"})
        stem = sorted(resp["stems"])[0]
        # manifest 真的建出来了（元素非空），而不是只回了个 stem 列表
        resp = _rpc(proc, {"cmd": "override", "stem": stem, "patches": []})
        roles = {e["role"] for e in resp["manifest"]["elements"]}
        assert "title" in roles, roles
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_build_without_paper_style(tmp_path):
    """图库里没有 paper_style.py 也必须能起来。

    paper_style 是某些图库的私有方言，不是引擎的依赖。曾经 worker 无保护地
    `import paper_style`，于是任何不带这个模块的图库（比如论文的
    supporting_information 目录）都以 ModuleNotFoundError 开局，一张图也渲染
    不了。顺带覆盖裸 savefig + 动态文件名 + 脚本自己 plt.close 的写法。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_plain.py").write_text(PLAIN_SCRIPT, encoding="utf-8")
    assert not (figs / "paper_style.py").exists()

    proc = _spawn(figs / "fig_plain.py", figs, tmp_path)
    try:
        resp = _rpc(proc, {"cmd": "build"})
        assert sorted(resp["stems"]) == ["PlainFig_a", "PlainFig_b"]
        # 拦截仍然生效：真实文件一个都没写出去
        assert not list((figs / "panels").glob("*.pdf"))
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


ARGV_SCRIPT = """\
import sys
from pathlib import Path

import matplotlib.pyplot as plt


def main():
    # 按命令行参数命名输出的脚本；不给参数就用默认名
    names = sys.argv[1:] or ["ArgvFig_default"]
    for name in names:
        fig, ax = plt.subplots(figsize=(2, 1.5))
        ax.plot([0, 1], [0, 1])
        fig.savefig(Path(f"{name}.pdf"))
        plt.close(fig)
"""


def test_script_sees_its_own_argv_not_the_workers(tmp_path):
    """脚本读到的 sys.argv 必须是它自己的，不能是 worker 的内部参数。

    worker 是 `python worker.py --script … --out-dir … --entry main` 起来的，
    不重置 argv 的话 `sys.argv[1:]` 会拿到那一串开关；按参数命名输出的脚本
    于是存出一堆叫 "--entry"/"--out-dir" 的图（试运行探测时当场撞见过，
    注册表会被这些垃圾 stem 灌满）。真跑 `python fig.py` 时 argv 只有脚本自己。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_argv.py").write_text(ARGV_SCRIPT, encoding="utf-8")

    proc = _spawn(figs / "fig_argv.py", figs, tmp_path)
    try:
        resp = _rpc(proc, {"cmd": "build"})
        assert sorted(resp["stems"]) == ["ArgvFig_default"]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


SUBDIR_SCRIPT = """\
from pathlib import Path

import matplotlib.pyplot as plt

import shared_data


def main():
    fig, ax = plt.subplots(figsize=(2, 1.5))
    ax.plot(shared_data.YS)
    fig.savefig((Path("out") / "SubFig_1").with_suffix(".pdf"))
    plt.close(fig)
"""


def test_script_in_subdirectory_can_import_neighbours(tmp_path):
    """面板脚本放子目录（panels/）时，同目录的模块要 import 得到。

    只把图库根加进 sys.path 的话，子目录脚本 import 隔壁模块直接
    ModuleNotFoundError——而「脚本放子目录」正是静态扫描新支持的写法。
    """
    figs = tmp_path / "figures"
    (figs / "panels").mkdir(parents=True)
    (figs / "panels" / "shared_data.py").write_text("YS = [1, 2, 3]\n", encoding="utf-8")
    (figs / "panels" / "fig_sub.py").write_text(SUBDIR_SCRIPT, encoding="utf-8")

    proc = _spawn(figs / "panels" / "fig_sub.py", figs, tmp_path)
    try:
        resp = _rpc(proc, {"cmd": "build"})
        assert sorted(resp["stems"]) == ["SubFig_1"]
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


HANG_SCRIPT = """\
import time


def main():
    # build 阶段永远不返回——死循环 / 极慢计算的脚本对 worker 来说就是这个样子
    time.sleep(600)
"""


def test_shutdown_all_kills_hung_worker(tmp_path, monkeypatch):
    """脚本卡死时 `shutdown_all(wait=True)` 必须真把子进程杀掉，不留僵尸。

    `request()` 在持 `w.lock` 的状态下无超时阻塞 readline，`shutdown()` 抢同一把
    锁也跟着卡死，永远走不到它 finally 里的 `proc.kill()`；旧实现里 join 超时只是
    不再等，卡死的渲染子进程于是成为孤儿，在用户机器上继续跑死循环占 CPU。

    这里走 pool 的真实退出路径（`/api/shutdown` 与 reset_projects 用的就是它），
    而不是 `_spawn` 出来的裸子进程。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_hang.py").write_text(HANG_SCRIPT, encoding="utf-8")

    monkeypatch.setattr(pool, "_SHUTDOWN_JOIN_TIMEOUT", 0.5)  # 否则用例要干等 10 秒
    w = pool.get("fig_hang.py", str(figs), "main")
    pid = w.proc.pid

    def hold_the_lock():
        try:
            w.ensure_built()  # 前端的渲染请求；卡在 readline 上不返回
        except Exception:  # noqa: BLE001 — 子进程被 kill 后这里必然抛，与断言无关
            pass

    try:
        threading.Thread(target=hold_the_lock, daemon=True).start()
        deadline = time.time() + 30
        while not w.lock.locked() and time.time() < deadline:
            time.sleep(0.05)
        assert w.lock.locked(), "请求线程没占住 worker 锁，用例前提不成立"

        pool.shutdown_all(figures_dir=str(figs), wait=True)

        assert w.proc.wait(timeout=10) is not None  # 已被 kill 并回收
        if os.name == "posix":
            # 再从 OS 层确认 PID 已消失（没留僵尸）。Windows 上做不了这条探测：
            # Popen 还握着进程句柄时 PID 不会被回收，os.kill(pid, 0) 对
            # 已终止的进程照样成功（死 PID 则抛 EINVAL 而非 ProcessLookupError），
            # 那边 wait() 返回本身就等价于「已终止且句柄可回收」。
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
    finally:
        if w.proc.poll() is None:  # 兜底：绝不在测试机上留僵尸
            w.proc.kill()
            w.proc.wait(timeout=10)


def test_request_timeout_kills_and_rebuilds_worker(tmp_path, monkeypatch):
    """死循环脚本必须以「超时」收场，而不是把会话永久占死。

    旧实现里 `request()` 持着 `w.lock` 无超时阻塞 readline：一个死循环脚本就
    让这个 (项目, 脚本) 的会话从此谁也用不了，连 `shutdown()` 都抢不到锁。
    看护三件事：报超时 code、进程真被杀掉、下一次 get() 能重建。这一跳是 build，
    所以码是 build 专用的那个（ADR 0050）——build 走静默看门狗，报文说的是
    「多久没有输出」，与热态的 `worker_timeout` 不是同一句话。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_hang.py").write_text(HANG_SCRIPT, encoding="utf-8")

    # 看门狗登场之后（ADR 0050）要钉的是这两个：静默阈值决定「多久没输出算卡死」，
    # 兜底上限拦一直打印的循环。只钉 `BUILD_TIMEOUT` 的话这条用例会干等 20 分钟——
    # HANG_SCRIPT 是完全静默的死循环，正好落在静默那一档上。
    monkeypatch.setattr(pool, "BUILD_IDLE_TIMEOUT", 2.0)
    monkeypatch.setattr(pool, "BUILD_HARD_TIMEOUT", 20.0)
    w = pool.get("fig_hang.py", str(figs), "main")
    try:
        with pytest.raises(pool.WorkerError) as e:
            w.ensure_built()
        assert e.value.code == pool.BUILD_TIMEOUT_CODE
        # 判死的是静默看门狗，所以措辞说的是判据本身，并给出下一步
        assert "没有任何输出" in str(e.value)
        assert "打一行进度输出" in str(e.value)

        assert w.proc.wait(timeout=10) is not None  # 已被 kill 并回收
        assert not w.alive()

        # 状态未知的会话绝不复用：下一次请求原地重建一个新进程
        w2 = pool.get("fig_hang.py", str(figs), "main")
        assert w2 is not w and w2.alive()
    finally:
        pool.shutdown_all(figures_dir=str(figs), wait=True)


REPLAY_SCRIPT = """\
import matplotlib.pyplot as plt

def main():
    fig, ax = plt.subplots(figsize=(4, 3))
    ax.plot([0, 1, 2], [1, 0, 2], label="s")
    ax.text(0.2, 0.3, "note", transform=ax.transAxes)
    ax.legend()
    fig.savefig("ReplayFig.pdf")

    # aspect="equal"（imshow 默认）：draw 时才 apply_aspect，几何变更后
    # 不刷新布局的话 figure 锚定换算会拿旧 transform 落错位置
    fig2, ax2 = plt.subplots(figsize=(4, 3))
    ax2.imshow([[0, 1], [1, 0]])
    ax2.text(0.2, 0.3, "eqnote", transform=ax2.transAxes)
    fig2.savefig("ReplayEq.pdf")
"""


def _anchor_of(manifest, gid):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    return el.get("anchor")


def _bbox_of(manifest, gid):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    return el["bbox"]


def test_frac_anchored_props_survive_geometry_moves(tmp_path):
    """figure 锚定的位置（pos_frac 等）不得随后续几何变动漂移（FigS3 错位回归）。

    真实事故：用户先拖好一批 axes 文字（pos_frac），随后又挪子图 / 改图幅。
    旧实现里 pos_frac 只在「值变了」的那一次换算进 artist 本地坐标，几何再动
    文字就跟着子图漂走——写回 PDF 定格的是漂移后的样子，重开后全量重放又
    落回声明位置，「文字全部错位」。看护三件事：
      1. 热会话里子图移动后，文字仍钉在声明的 figure 锚点上；
      2. 图幅（size_mm）变化后同样成立；
      3. 清空重放（≈冷启动重放）与热会话逐步应用收敛到同一状态。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_replay.py").write_text(REPLAY_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_replay.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayFig", "patches": []})
        man = resp["manifest"]
        txt = next(
            e["gid"] for e in man["elements"] if e["role"] == "text" and "texts_" in e["gid"]
        )
        axg = next(e["gid"] for e in man["elements"] if e["role"] == "axes")

        # 1) 先放文字（pos_frac 在列表里排在几何之前——与真实事故同序）
        p1 = [{"gid": txt, "prop": "pos_frac", "value": [0.3, 0.2]}]
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayFig", "patches": p1})
        a1 = _anchor_of(resp["manifest"], txt)
        assert a1 == pytest.approx([0.3, 0.2], abs=0.02), a1

        # 2) 再挪子图：文字必须钉在声明的 figure 锚点上，不随子图漂移
        p2 = p1 + [{"gid": axg, "prop": "position", "value": [0.5, 0.5, 0.42, 0.4]}]
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayFig", "patches": p2})
        a2 = _anchor_of(resp["manifest"], txt)
        assert a2 == pytest.approx([0.3, 0.2], abs=0.02), a2

        # 3) 改图幅后同样成立（分数锚点与物理尺寸无关）
        p3 = p2 + [{"gid": "figure", "prop": "size_mm", "value": [120, 80]}]
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayFig", "patches": p3})
        a3 = _anchor_of(resp["manifest"], txt)
        assert a3 == pytest.approx([0.3, 0.2], abs=0.02), a3
        bbox_live = _bbox_of(resp["manifest"], txt)

        # 4) 清空再一次性全量应用（= 冷启动重放）：与热会话状态逐位收敛
        _rpc(proc, {"cmd": "override", "stem": "ReplayFig", "patches": []})
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayFig", "patches": p3})
        bbox_replay = _bbox_of(resp["manifest"], txt)
        assert bbox_replay == pytest.approx(bbox_live, abs=0.005), (bbox_live, bbox_replay)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_frac_anchored_props_survive_axis_scale_changes(tmp_path):
    """先拖、再把轴换成对数：拖过的形状与文字仍钉在声明的 figure 锚点上。

    `[xy]scale` 被 `_apply_rank` 钉在 pos_frac 之前（第 4 档），所以它是第 0–4 档里
    唯一不算几何的 prop：热会话里 pos_frac「值没变」被跳过，形状 / 文字带着线性轴下
    算出的本地坐标随对数轴漂走；全量重放里 log 先于 pos_frac，落在声明处——写回校验
    当场 replay_divergence（#472 评审实测：文字 0.677 vs 0.429，形状 0.577 vs 0.343）。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_shapes.py").write_text(FLOWCHART_SHAPES_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_shapes.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": []})["manifest"]
        box, label = "axes_0.patches_0", "axes_0.texts_0"
        targets = {
            box: [round(_anchor_of(man, box)[0] + 0.2, 4), round(_anchor_of(man, box)[1] - 0.1, 4)],
            label: [
                round(_anchor_of(man, label)[0] + 0.2, 4),
                round(_anchor_of(man, label)[1] - 0.1, 4),
            ],
        }
        drag = [{"gid": g, "prop": "pos_frac", "value": v} for g, v in targets.items()]
        # 先拖（热会话第一步），再换对数轴（第二步，pos_frac 一个字节没变）
        _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": drag})
        both = drag + [{"gid": "axes_0", "prop": "xscale", "value": "log"}]
        hot = _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": both})["manifest"]
        for gid, want in targets.items():
            assert _anchor_of(hot, gid) == pytest.approx(want, abs=1e-3), (
                gid,
                _anchor_of(hot, gid),
            )
        # 清空再一次性全量应用（≈ 冷启动重放）：与热会话逐位收敛
        _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": []})
        replay = _rpc(proc, {"cmd": "override", "stem": "Shapes", "patches": both})["manifest"]
        for gid in targets:
            assert _bbox_of(replay, gid) == pytest.approx(_bbox_of(hot, gid), abs=1e-6), gid
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


SUBFIGURE_SCRIPT = """\
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, Rectangle


def main():
    fig = plt.figure(figsize=(6, 3))
    left, right = fig.subfigures(1, 2)
    lax = left.subplots()
    lax.plot([0, 1], [0, 1])
    # 右半边子图幅：这里的 artist `get_figure()` 回的是 SubFigure，figure 分数却按根算
    ax = right.subplots()
    ax.add_patch(Rectangle((0.2, 0.2), 0.3, 0.3, facecolor="#E8F2FA"))
    ax.text(0.6, 0.7, "note")
    ax.add_patch(FancyArrowPatch(posA=(0.1, 0.8), posB=(0.5, 0.9), transform=ax.transData,
                                 arrowstyle="-|>", mutation_scale=8))
    fig.savefig("SubFig.pdf")
"""


def test_frac_anchored_props_land_inside_subfigures(tmp_path):
    """SubFigure 里的形状 / 文字 / 独立箭头：拖到哪就落到哪。

    `artist.get_figure()` 在子图幅里回的是 SubFigure，而 manifest 的 anchor 与 pos_frac
    都按根 Figure 的分数算——拿子图幅的 bbox 换算，右半边的目标 0.845 落在 0.4225
    （正好一半）（#472 评审 P2，文字与箭头是同一条缺口）。`pathgeom.frac_to_display`
    现在一律回到根 Figure。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_sub.py").write_text(SUBFIGURE_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_sub.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        man = _rpc(proc, {"cmd": "override", "stem": "SubFig", "patches": []})["manifest"]
        movers = {
            e["gid"]: e for e in man["elements"] if e.get("anchor") or e.get("arrow_endpoints")
        }
        assert {e["role"] for e in movers.values()} >= {"patch", "text", "arrow_patch"}, (
            movers.keys()
        )
        patches, want = [], {}
        for gid, e in movers.items():
            if e.get("arrow_endpoints"):
                (ax_, ay_), (bx_, by_) = e["arrow_endpoints"]
                want[gid] = [ax_ + 0.05, ay_ - 0.05, bx_ + 0.05, by_ - 0.05]
                patches.append({"gid": gid, "prop": "endpoints_frac", "value": want[gid]})
            else:
                want[gid] = [e["anchor"][0] + 0.05, e["anchor"][1] - 0.05]
                patches.append({"gid": gid, "prop": e["drag_prop"], "value": want[gid]})
        resp = _rpc(proc, {"cmd": "override", "stem": "SubFig", "patches": patches})
        assert resp.get("warnings") in (None, []), resp.get("warnings")
        for gid, target in want.items():
            e = next(x for x in resp["manifest"]["elements"] if x["gid"] == gid)
            got = (
                [*e["arrow_endpoints"][0], *e["arrow_endpoints"][1]]
                if e.get("arrow_endpoints")
                else e["anchor"]
            )
            assert got == pytest.approx(target, abs=2e-3), (gid, target, got)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_frac_anchor_exact_on_aspect_equal_axes(tmp_path):
    """aspect="equal"（imshow 方图）的子图：几何变更后 figure 锚点仍逐位可信。

    apply_aspect 只在 draw 时发生——同一次 apply 里「先挪子图、紧接着换算
    pos_frac」若不强制刷新布局，换算用的是未贴合长宽比的旧 transform，
    文字会系统性落偏（FigS3 的 AFM 方图正是这一型）。看护：挪过子图后
    文字 anchor 仍与声明值一致。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_replay.py").write_text(REPLAY_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_replay.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayEq", "patches": []})
        man = resp["manifest"]
        txt = next(
            e["gid"] for e in man["elements"] if e["role"] == "text" and "texts_" in e["gid"]
        )
        axg = next(e["gid"] for e in man["elements"] if e["role"] == "axes")

        p = [
            {"gid": txt, "prop": "pos_frac", "value": [0.35, 0.25]},
            {"gid": axg, "prop": "position", "value": [0.45, 0.4, 0.42, 0.45]},
        ]
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayEq", "patches": p})
        a = _anchor_of(resp["manifest"], txt)
        assert a == pytest.approx([0.35, 0.25], abs=0.02), a

        # 图幅变化叠加后仍然成立
        p2 = p + [{"gid": "figure", "prop": "size_mm", "value": [130, 90]}]
        resp = _rpc(proc, {"cmd": "override", "stem": "ReplayEq", "patches": p2})
        a2 = _anchor_of(resp["manifest"], txt)
        assert a2 == pytest.approx([0.35, 0.25], abs=0.02), a2
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


# =========================== 协议 v1（ADR 0003） ============================
# worker 双栈兼容：带 protocol_version 走 v1，不带的照旧。这一组用例是
# Rust supervisor（Phase C）接手前把契约钉在 Python 两侧的地方——信封字段、
# 回显语义、错误 code、legacy 兼容，改一条就得先改 ADR。


def _v1(cmd, *, stem=None, payload=None, rid="r-test-1", generation=7, revision=3, patch_hash=None):
    env = {
        "protocol_version": 1,
        "request_id": rid,
        "worker_generation": generation,
        "render_revision": revision,
        "cmd": cmd,
        "payload": payload or {},
    }
    if stem is not None:
        env["stem"] = stem
    if patch_hash is not None:
        env["canonical_patch_hash"] = patch_hash
    return env


def _raw(proc, env, timeout=120):
    """发一条请求读一行回应，**不断言 ok**（错误信封用例要的就是 ok=false）。"""
    proc.stdin.write(json.dumps(env, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    assert not reader.is_alive(), f"worker 超时（{timeout}s）: {env.get('cmd')}"
    line = box[0] if box else ""
    assert line, f"worker 无响应: {env.get('cmd')}\n--- stderr ---\n{_drain(proc)}"
    return json.loads(line)


def _ok(proc, env, timeout=120):
    resp = _raw(proc, env, timeout)
    assert resp.get("ok"), resp
    return resp


def test_v1_envelope_echoes_generation_revision_and_hash(worker):
    """v1 全链路 build → render → export，信封字段一律**原样回显**。

    generation/revision/hash 是 supervisor 的账本，worker 插手就多一个可能
    对不上的地方；回显让上层把响应对回请求（超时重建后的迟到响应靠它识别）。
    """
    proc, out, tmp = worker

    resp = _ok(proc, _v1("build", rid="r-b1", generation=2, revision=0))
    assert resp["protocol_version"] == 1
    assert resp["request_id"] == "r-b1"
    assert resp["worker_generation"] == 2 and resp["render_revision"] == 0
    assert "TestFig_a" in resp["stems"]

    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )
    patch = [{"gid": title_gid, "prop": "text", "value": "V1 Title"}]
    h = patchspec.patch_hash(patch)

    resp = _ok(
        proc,
        _v1(
            "render",
            stem="TestFig_a",
            payload={"patches": patch},
            rid="r-r1",
            generation=2,
            revision=5,
            patch_hash=h,
        ),
    )
    assert resp["request_id"] == "r-r1" and resp["render_revision"] == 5
    assert resp["canonical_patch_hash"] == h
    assert "hash_mismatch" not in resp  # 两侧规范化实现一致
    assert _text_value(resp["manifest"], title_gid) == "V1 Title"
    assert resp["warnings"] == []

    pdf = tmp / "v1_export.pdf"
    resp = _ok(
        proc,
        _v1(
            "export",
            stem="TestFig_a",
            payload={"patches": patch, "path": str(pdf), "format": "pdf", "dpi": 200},
            rid="r-e1",
            patch_hash=h,
        ),
    )
    assert resp["request_id"] == "r-e1" and resp["path"] == str(pdf)
    with pymupdf.open(pdf) as doc:
        assert "V1 Title" in doc[0].get_text()

    # render_png / preview_png / ping 也在 v1 命令集里
    resp = _ok(proc, _v1("render_png", stem="TestFig_a", payload={"width": 300}, rid="r-p1"))
    assert Path(resp["path"]).exists()
    resp = _ok(
        proc,
        _v1(
            "preview_png",
            stem="TestFig_a",
            payload={"patches": [], "width": 300, "tag": "hist1"},
            rid="r-p2",
        ),
    )
    assert Path(resp["path"]).exists()
    assert _ok(proc, _v1("ping", rid="r-ping"))["request_id"] == "r-ping"


def test_v1_error_envelope_shapes(worker):
    """错误信封：code / retryable / message / traceback + 回显；进程不退出。"""
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-b2"))

    resp = _raw(proc, _v1("render", stem="nope", payload={"patches": []}, rid="r-err1"))
    assert resp["ok"] is False
    assert resp["protocol_version"] == 1 and resp["request_id"] == "r-err1"
    err = resp["error"]
    assert err["code"] == "unknown_stem" and err["retryable"] is False
    assert "nope" in err["message"]
    assert "TestFig_a" in err["known"]  # 告诉调用方有哪些 stem

    resp = _raw(proc, _v1("frobnicate", rid="r-err2"))
    assert resp["error"]["code"] == "unknown_cmd"
    assert "render" in resp["error"]["known"]

    # 信封字段缺失/类型错 → bad_request
    for bad in (
        {"protocol_version": 1, "cmd": "ping"},  # 无 rid
        {"protocol_version": 1, "request_id": "r-x", "cmd": 1},  # cmd 非串
        {
            "protocol_version": 1,
            "request_id": "r-x",
            "cmd": "ping",
            "payload": [],
        },  # payload 非对象
        {"protocol_version": 99, "request_id": "r-x", "cmd": "ping"},
    ):
        resp = _raw(proc, bad)
        assert resp["ok"] is False, bad
        assert resp["error"]["code"] == "bad_request", bad

    # export 缺 path 也是 bad_request（不是 internal——调用方写错了）
    resp = _raw(proc, _v1("export", stem="TestFig_a", payload={"patches": []}, rid="r-err3"))
    assert resp["error"]["code"] == "bad_request"

    assert proc.poll() is None  # 全程没把 worker 打死
    _ok(proc, _v1("ping", rid="r-alive"))


def test_v1_hash_mismatch_is_flagged_but_still_executed(worker):
    """哈希对不上 = 两侧序列化分歧，**标记但照常执行**。

    当场拒绝会把一个可观测的对齐问题变成一次用户可见的渲染失败；标记 +
    stderr 警告则让上层（未来的 Rust supervisor）自己发现并去修。
    """
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-b3"))
    man = json.loads(preview_file(out, "TestFig_a", ".json").read_text(encoding="utf-8"))
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )
    patch = [{"gid": title_gid, "prop": "text", "value": "Mismatch Title"}]

    resp = _ok(
        proc,
        _v1(
            "render",
            stem="TestFig_a",
            payload={"patches": patch},
            rid="r-hm",
            patch_hash="sha256:" + "0" * 64,
        ),
    )
    assert resp["hash_mismatch"] is True
    assert resp["worker_patch_hash"] == patchspec.patch_hash(patch)
    assert resp["canonical_patch_hash"] == "sha256:" + "0" * 64  # 仍原样回显
    assert _text_value(resp["manifest"], title_gid) == "Mismatch Title"

    # 等价写法（乱序 + 重复条目）算出的哈希一致，不该报 mismatch
    equivalent = [
        {"gid": title_gid, "prop": "text", "value": "早写的"},
        {"gid": title_gid, "prop": "text", "value": "Mismatch Title"},
    ]
    resp = _ok(
        proc,
        _v1(
            "render",
            stem="TestFig_a",
            payload={"patches": equivalent},
            rid="r-hm2",
            patch_hash=patchspec.patch_hash(patch),
        ),
    )
    assert "hash_mismatch" not in resp


def test_v1_cancel_is_an_honest_idempotent_noop(worker):
    """cancel 不假装能中断 matplotlib：串行 worker 读到它时目标早已结束。"""
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-b4"))

    resp = _ok(proc, _v1("cancel", payload={"request_id": "r-b4"}, rid="r-c1"))
    assert resp["cancelled"] is False and resp["seen"] is True
    assert "已执行完毕" in resp["note"]

    resp = _ok(proc, _v1("cancel", payload={"request_id": "r-未见过"}, rid="r-c2"))
    assert resp["cancelled"] is False and resp["seen"] is False

    # 幂等：再取消一次还是同一个答案
    assert _ok(proc, _v1("cancel", payload={"request_id": "r-b4"}, rid="r-c3"))["seen"] is True
    resp = _raw(proc, _v1("cancel", rid="r-c4"))  # 没给目标 id
    assert resp["error"]["code"] == "bad_request"


def test_v1_render_reports_the_preview_verdict(worker):
    """v1 的 render **恒带** `preview`（ADR 0022）：这一版该用哪种表示法。

    没有它的话前端只看得到「有没有 svg」，而「没有 svg」有两种成因——老后端
    没实现 inline_svg，和引擎按硬闸主动不读。两者要走完全不同的路（前者保留
    上一版画面，后者切位图预览），猜错任何一个都是用户可见的错。

    只在 v1 出现：legacy 那条由
    `test_legacy_envelope_keeps_the_old_response_shape` 反向钉住。
    """
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-pb"))

    resp = _ok(
        proc,
        _v1(
            "render",
            stem="TestFig_a",
            payload={"patches": [], "inline_svg": True},
            rid="r-pv1",
            patch_hash=patchspec.patch_hash([]),
        ),
    )
    preview = resp["preview"]
    # 这张小图远在闸内：照旧内联 SVG，表示法是 vector
    assert preview["mode"] == "vector"
    assert preview["reason"] == "normal"
    assert preview["rasterized_artist_count"] == 0
    # `svg_bytes` 说的是**磁盘上那一份**的大小，不是响应里那串的长度——
    # 判定发生在读之前，量的必须是同一个东西
    assert preview["svg_bytes"] == preview_file(out, "TestFig_a", ".svg").stat().st_size
    assert len(resp["svg"].encode("utf-8")) == preview["svg_bytes"]

    # 不要 inline_svg 时判定照做（表示法是这一版的属性，与要不要那串文本无关）
    resp = _ok(
        proc,
        _v1(
            "render",
            stem="TestFig_a",
            payload={"patches": []},
            rid="r-pv2",
            patch_hash=patchspec.patch_hash([]),
        ),
    )
    assert resp["preview"]["mode"] == "vector"
    assert "svg" not in resp


def test_v1_render_reports_hybrid_for_a_heavy_data_layer(tmp_path):
    """真 worker、真 v1 信封上的 hybrid（ADR 0022 Session 03）。

    上面那条钉的是 vector 与 raster 两档；这一条钉中间那档**在协议上说得出口**：
    `mode=hybrid` + `reason=complexity_budget` + `rasterized_artist_count>0`，
    而且 **SVG 照旧内联**——hybrid 有产物，它不是「不给 SVG」的那一档。

    22 500 个 cell 刚过 `MESH_CELL_BUDGET`（20 000）：画得起，又真的越线。
    行为的全部细节在 `tests/test_preview_hybrid.py`，这里只问信封。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_mesh.py").write_text(
        "import numpy as np\n"
        "import matplotlib.pyplot as plt\n"
        "def main():\n"
        "    rng = np.random.default_rng(0)\n"
        "    fig, ax = plt.subplots(figsize=(3.2, 2.6))\n"
        "    edges = np.linspace(0, 1, 151)\n"
        '    ax.pcolormesh(edges, edges, rng.standard_normal((150, 150)), shading="flat")\n'
        '    ax.plot([0, 1], [0, 1], color="w", label="guide")\n'
        "    ax.legend()\n"
        '    fig.savefig("Mesh.pdf")\n',
        encoding="utf-8",
    )
    proc = _spawn(figs / "fig_mesh.py", figs, tmp_path)
    try:
        _ok(proc, _v1("build", rid="r-hy0"))
        resp = _ok(
            proc,
            _v1(
                "render",
                stem="Mesh",
                payload={"patches": [], "inline_svg": True},
                rid="r-hy1",
                patch_hash=patchspec.patch_hash([]),
            ),
        )
        preview = resp["preview"]
        assert preview["mode"] == "hybrid"
        assert preview["reason"] == "complexity_budget"
        assert preview["rasterized_artist_count"] == 1
        assert preview["estimated_primitives"] > 20_000
        # 有 SVG，且判定量与产物是同一个东西
        assert preview["svg_bytes"] == preview_file(tmp_path / "out", "Mesh", ".svg").stat().st_size
        assert len(resp["svg"].encode("utf-8")) == preview["svg_bytes"]
        # mesh 变成一个 `<image>`，22 500 个 `<path>` 一个都没生出来
        assert resp["svg"].count("<image") == 1
        assert resp["svg"].count("<path") < 100, resp["svg"].count("<path")
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_legacy_envelope_keeps_the_old_response_shape(worker):
    """无 protocol_version 的老信封必须**一字不变**地按旧形状回应。

    手工 `echo '{"cmd":"build"}' | python worker.py …` 调试、以及任何还没
    切过来的调用方都靠它；双栈兼容不是「顺便也能跑」，是明确的契约。
    """
    proc, out, tmp = worker
    resp = _rpc(proc, {"cmd": "build"})
    assert "protocol_version" not in resp and "request_id" not in resp
    assert set(resp) == {"ok", "stems"}

    resp = _rpc(proc, {"cmd": "override", "stem": "TestFig_a", "patches": []})
    assert set(resp) == {"ok", "manifest", "warnings"}

    # 老的错误形状也不变：扁平 error 字符串 + known
    proc.stdin.write(json.dumps({"cmd": "override", "stem": "nope", "patches": []}) + "\n")
    proc.stdin.flush()
    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(30)
    resp = json.loads(box[0])
    assert resp["ok"] is False
    assert isinstance(resp["error"], str) and "nope" in resp["error"]
    assert resp["known"] == sorted(["TestFig_a", "TestFig_3d", "TestFig_sc"])

    resp = _rpc(proc, {"cmd": "ping"})
    assert set(resp) == {"ok"}


def test_v1_script_error_is_not_retryable(tmp_path):
    """用户脚本自己炸了 → script_error / retryable=false（重试还是同一个结果）。"""
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_boom.py").write_text(
        "def main():\n    raise ValueError('脚本自己炸了')\n", encoding="utf-8"
    )
    proc = _spawn(figs / "fig_boom.py", figs, tmp_path)
    try:
        resp = _raw(proc, _v1("build", rid="r-boom"))
        assert resp["ok"] is False and resp["request_id"] == "r-boom"
        err = resp["error"]
        assert err["code"] == "script_error" and err["retryable"] is False
        assert "脚本自己炸了" in err["message"]
        assert "ValueError" in err["traceback"]  # 真正的原因原样带着
        assert proc.poll() is None  # 进程不退出，可继续排障
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


def test_pool_speaks_v1_end_to_end(tmp_path):
    """pool 侧真实链路：EngineWorker 发 v1、带 generation、结果照旧可用。"""
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "paper_style.py").write_text(PAPER_STYLE_STUB, encoding="utf-8")
    (figs / "fig_test.py").write_text(FIG_SCRIPT, encoding="utf-8")
    try:
        w = pool.get("fig_test.py", str(figs), "main")
        assert w.generation >= 1
        resp = w.override("TestFig_a", [])
        assert "manifest" in resp and w.rev == 1

        # 同一池键重建一次：generation 必须 +1（supervisor 靠它认代）
        w.proc.kill()
        w.proc.wait(timeout=10)
        w2 = pool.get("fig_test.py", str(figs), "main")
        assert w2 is not w and w2.generation == w.generation + 1
    finally:
        pool.shutdown_all(figures_dir=str(figs), wait=True)


def test_v1_bad_payload_args_are_bad_request_not_internal(worker):
    """width/dpi 写错类型 = 调用方的错（bad_request），不是 internal。

    这条分界不能靠「在渲染里 catch ValueError」实现——matplotlib 画图时
    自己就会抛 ValueError，那样排障会被指到完全错误的方向。
    """
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-b5"))
    resp = _raw(proc, _v1("render_png", stem="TestFig_a", payload={"width": "很宽"}, rid="r-bad1"))
    assert resp["error"]["code"] == "bad_request"
    resp = _raw(
        proc,
        _v1(
            "export",
            stem="TestFig_a",
            payload={"patches": [], "path": str(tmp / "x.pdf"), "dpi": {"nope": 1}},
            rid="r-bad2",
        ),
    )
    assert resp["error"]["code"] == "bad_request"
    resp = _raw(
        proc, _v1("render", stem="TestFig_a", payload={"patches": "不是数组"}, rid="r-bad3")
    )
    assert resp["error"]["code"] == "bad_request"
    assert proc.poll() is None


def test_cold_timing_charges_engine_cleanup_to_the_app(tmp_path):
    """Advance only the worker clock at known steps. No sleep or speed assumption."""
    script = tmp_path / "clock_figure.py"
    script.write_text(
        "import builtins, matplotlib.pyplot as plt\n"
        "def main():\n"
        "    builtins.advance(2)\n"
        "    plt.plot([0, 1])\n"
        "    plt.savefig('line.pdf')\n"
        "    raise SystemExit(0)\n",
        encoding="utf-8",
    )
    harness = """
import builtins, runpy, sys, time
sys.argv = sys.argv[1:]
ns = runpy.run_path(sys.argv[0])
worker = ns['Worker']
class Clock:
    t = 0
    def perf_counter(self):
        return self.t
    def __getattr__(self, key):
        return getattr(time, key)
clock = Clock()
def advance(seconds):
    clock.t += seconds
builtins.advance = advance
worker.build.__globals__['time'] = clock
ns['figsession'].ms_since.__globals__['time'] = clock
def step(owner, key, seconds):
    original = getattr(owner, key)
    def wrapped(*a, **kw):
        advance(seconds)
        return original(*a, **kw)
    setattr(owner, key, wrapped)
step(ns['figcapture'], 'freeze_trusted_surface', 1)
step(worker, '_observe_external_modules', 4)
step(ns['figsession'].LiveFigureSession, 'instrument_all', 8)
step(worker, '_build_descriptors', 16)
ns['main']()
"""
    resp = subprocess.run(
        [
            WORKER_PY,
            "-B",
            "-c",
            harness,
            str(pool.WORKER_PY),
            "--script",
            str(script),
            "--figures-dir",
            str(tmp_path),
            "--out-dir",
            str(tmp_path / "out"),
            "--sandbox",
            str(tmp_path / "sandbox"),
        ],
        cwd=tmp_path,
        input=(json.dumps(_v1("build")) + "\n").encode(),
        capture_output=True,
        timeout=120,
        check=True,
    )
    result = json.loads(resp.stdout)
    assert result["ok"], result
    t = result["timings"]
    assert t["script_exec_ms"] == 2000
    assert t["build_prepare_ms"] == 1000
    assert t["build_capture_ms"] == 4000
    assert t["build_instrument_ms"] == 8000
    assert t["build_record_ms"] == 16000
    assert t["script_build_ms"] == 31000


def test_v1_timings_have_the_documented_shape(worker):
    """真 worker 的阶段计时：键齐、都是数、量级说得通。

    这些数字要拿去做「慢在哪一段」的判断（docs/perf-baseline.md），所以
    形状必须钉住：build 给 script_exec/script_build，render 给
    patch_apply/canvas_draw/manifest，export 给 patch_apply/export。
    **不给 `svg_ms`**——SVG 序列化与 draw 在 matplotlib 里分不开，合并在
    canvas_draw_ms 里（ADR 0003 §9）。
    """
    proc, out, tmp = worker

    resp = _ok(proc, _v1("build", rid="r-t1"))
    t = resp["timings"]
    assert set(t) == {
        "script_exec_ms",
        "script_build_ms",
        "build_prepare_ms",
        "build_capture_ms",
        "build_instrument_ms",
        "build_record_ms",
    }
    components = [v for k, v in t.items() if k != "script_build_ms"]
    assert all(v >= 0 for v in components)
    assert sum(components) == pytest.approx(t["script_build_ms"], abs=0.003)
    assert all(isinstance(v, float) for v in t.values())
    # build = 跑脚本 + instrument + 每个 stem 的首次预览，必然 ≥ 脚本本身
    assert 0 < t["script_exec_ms"] <= t["script_build_ms"]

    resp = _ok(proc, _v1("render", stem="TestFig_a", payload={"patches": []}, rid="r-t2"))
    t = resp["timings"]
    assert set(t) == {
        "patch_apply_ms",
        "canvas_draw_ms",
        "manifest_ms",
        "manifest_prepare_ms",
        "manifest_layout_ms",
        "manifest_measure_ms",
        "manifest_final_geometry_ms",
        "preview_plan_ms",
    }
    assert "svg_ms" not in t
    assert all(isinstance(v, float) and v >= 0 for v in t.values())
    assert t["canvas_draw_ms"] > 0 and t["manifest_ms"] > 0
    assert (
        abs(t["manifest_prepare_ms"] + t["manifest_final_geometry_ms"] - t["manifest_ms"]) <= 0.01
    )
    # ticklabel_memo / vector_text_metrics 上下文收尾在 prepare 里但不属于测量。
    # 不得让漏算了大量时间的分段报告自称完整。
    prep = t["manifest_prepare_ms"]
    gap = prep - t["manifest_layout_ms"] - t["manifest_measure_ms"]
    assert abs(gap) <= max(2.0, prep * 0.05)
    # 复杂度分析（ADR 0022 / Session 03）进的是热路径，它必须比它省下的那件事
    # 便宜几个数量级——量它就是为了让「它其实很贵」这件事没法悄悄发生
    assert t["preview_plan_ms"] < t["canvas_draw_ms"]

    pdf = tmp / "timed_export.pdf"
    resp = _ok(
        proc,
        _v1(
            "export",
            stem="TestFig_a",
            payload={"patches": [], "path": str(pdf), "format": "pdf", "dpi": 150},
            rid="r-t3",
        ),
    )
    t = resp["timings"]
    assert set(t) == {"patch_apply_ms", "export_ms"} and t["export_ms"] > 0

    # 第二次 build 是 no-op：计时表为空而不是凭空冒出一个 script_build_ms
    assert _ok(proc, _v1("build", rid="r-t4"))["timings"] == {}
    # 不带计时的命令不许多出这个键
    assert "timings" not in _ok(
        proc, _v1("render_png", stem="TestFig_a", payload={"width": 200}, rid="r-t5")
    )


def test_v1_inline_svg_returns_the_very_svg_it_just_wrote(worker):
    """`inline_svg` 让 SVG 与 manifest 在**同一个响应**里回来。

    为什么必须原子：以前前端 render 之后再 GET 一次 `/api/engine/svg`，读的是
    磁盘上 `out_dir/<stem>.svg`。同一个 stem 的另一个变体（画布上的复制面板）
    或另一个标签页的渲染插在两跳中间，第二跳拿到的就是别人的图，而 manifest
    是自己这次的——元素框与看到的图对不上。worker 串行执行，在响应里带上
    刚写完的那份天然配对。
    """
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-i0"))

    # 不要就一个字段都不多（信封形状对老调用方一字不变）
    plain = _ok(proc, _v1("render", stem="TestFig_a", payload={"patches": []}, rid="r-i1"))
    assert "svg" not in plain

    gid = next(
        el["gid"]
        for el in plain["manifest"]["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )
    resp = _ok(
        proc,
        _v1(
            "render",
            stem="TestFig_a",
            rid="r-i2",
            payload={
                "patches": [{"gid": gid, "prop": "text", "value": "Inline Title"}],
                "inline_svg": True,
            },
        ),
    )
    svg = resp["svg"]
    assert svg.lstrip().startswith("<?xml") or svg.lstrip().startswith("<svg")
    # 与磁盘上那一份逐字节相同（同一次渲染的产物，不是另存的第二份）
    assert svg == preview_file(out, "TestFig_a", ".svg").read_text(encoding="utf-8")
    # 而且确实是这一次的：manifest 与 SVG 里都是新标题
    assert "Inline" in svg
    assert any(
        f["value"] == "Inline Title"
        for el in resp["manifest"]["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text"
    )

    # 写错类型是 bad_request（真值判断会让 "false" 静默地做反）
    bad = _raw(
        proc,
        _v1("render", stem="TestFig_a", rid="r-i3", payload={"patches": [], "inline_svg": "yes"}),
    )
    assert bad["error"]["code"] == "bad_request"
    assert proc.poll() is None


def test_v1_preview_dpi_is_optional_and_validated(worker):
    """按请求给预览 dpi：给了就用，写错是 bad_request（不是 internal）。

    这是 Phase E 唯一一条有数据支撑的旋钮（含 imshow 的面板上 200→100 让
    savefig 从 ~29ms 降到 ~17ms、SVG 从 827KB 降到 196KB；纯矢量图上毫无
    影响）。**前端目前不发**，交互降质归 Phase F 判断。
    """
    proc, out, tmp = worker
    _ok(proc, _v1("build", rid="r-d0"))

    # 给了就照常渲染（矢量图上产物一致，只有嵌入位图会变）
    resp = _ok(
        proc,
        _v1("render", stem="TestFig_a", payload={"patches": [], "preview_dpi": 72}, rid="r-d1"),
    )
    assert preview_file(out, "TestFig_a", ".svg").exists() and resp["manifest"]["elements"]

    for bad in (0, -10, "很高"):
        resp = _raw(
            proc,
            _v1(
                "render",
                stem="TestFig_a",
                payload={"patches": [], "preview_dpi": bad},
                rid=f"r-d-{bad}",
            ),
        )
        assert resp["error"]["code"] == "bad_request", (bad, resp)
    assert proc.poll() is None


# ================== workerd 控制面（ADR 0004，Phase C） ==================
# 上面那些用例跑的是 Python 池（conftest 把 TAVOTTO_WORKERD 钉成 0，Python 实现
# 始终是参考实现）。这一节把**同样几件事**在 Rust supervisor 上再走一遍：
# 渲染 / 全量列表还原 / 导出状态中立 / 超时重建。两条控制面在这些语义上必须
# 逐条一致——有一条不一致，用户就会在「装没装 workerd」之间看到不同的图。


def _workerd_binary() -> str | None:
    """忽略 conftest 的默认禁用开关，只看 cargo 产物在不在。"""
    saved = os.environ.pop("TAVOTTO_WORKERD", None)
    try:
        from tavotto.engine import workerd_client

        return workerd_client.find_workerd()
    finally:
        if saved is not None:
            os.environ["TAVOTTO_WORKERD"] = saved


WORKERD_EXE = _workerd_binary()
needs_workerd = pytest.mark.skipif(
    WORKERD_EXE is None, reason="没有 tavotto-workerd 产物（先在 workerd/ 里 cargo build）"
)


@pytest.fixture
def workerd_figs(tmp_path, monkeypatch):
    """一个用 workerd 控制面的图库目录。"""
    from tavotto.engine import workerd_client

    monkeypatch.setenv("TAVOTTO_WORKERD", WORKERD_EXE or "0")
    workerd_client.reset_client()
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "paper_style.py").write_text(PAPER_STYLE_STUB, encoding="utf-8")
    (figs / "fig_test.py").write_text(FIG_SCRIPT, encoding="utf-8")
    try:
        yield figs
    finally:
        pool.shutdown_all(figures_dir=str(figs), wait=True)
        workerd_client.reset_client()


def _title_gid(worker, stem="TestFig_a"):
    man = json.loads(preview_file(worker.out_dir, stem, ".json").read_text(encoding="utf-8"))
    return next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )


@needs_workerd
def test_workerd_render_and_full_list_restore(workerd_figs):
    """workerd 路径的 build → render → 全量列表还原，与 Python 池同语义。"""
    w = pool.get("fig_test.py", str(workerd_figs), "main")
    assert isinstance(w, pool.WorkerdWorker), "应当走 workerd 控制面"
    assert w.generation >= 1

    w.ensure_built()
    gid = _title_gid(w)
    resp = w.override("TestFig_a", [{"gid": gid, "prop": "text", "value": "Workerd Title"}])
    assert _text_value(resp["manifest"], gid) == "Workerd Title"
    assert w.svg_path("TestFig_a").exists()
    assert w.rev == 1

    # 空列表 = 撤销全部，自动恢复原值（undo 的基础）
    resp = w.override("TestFig_a", [])
    assert _text_value(resp["manifest"], gid) == "Original Title"


@needs_workerd
def test_workerd_export_is_state_neutral(workerd_figs, tmp_path):
    """导出是一次性动作，不得把它那组 patches 留在常驻 figure 上。

    与 Python 池的 `test_export_is_state_neutral` 同一条断言（导出前后的
    render_png 逐字节相同）——控制面换了，这条数据损坏级的保证不许松。
    """
    w = pool.get("fig_test.py", str(workerd_figs), "main")
    gid = _title_gid(w) if w.built else (w.ensure_built(), _title_gid(w))[1]

    w.override("TestFig_a", [{"gid": gid, "prop": "text", "value": "Hot Session Title"}])
    png_before = w.render_png("TestFig_a", 400).read_bytes()

    pdf = tmp_path / "workerd_neutral.pdf"
    w.export("TestFig_a", [], str(pdf), "pdf", 200)
    with pymupdf.open(pdf) as doc:
        assert "Original Title" in doc[0].get_text()  # 导出用的是自己那组

    assert w.render_png("TestFig_a", 400).read_bytes() == png_before, "export 污染了热会话状态"


@needs_workerd
def test_workerd_keeps_every_session_the_python_pool_keeps(workerd_figs, tmp_path, monkeypatch):
    """池上限（ADR 0159，自适应到 5 张）之内的会话，workerd 一条都不许自己杀。

    一份用户反馈：9 张图的项目、池上限 5，workerd 却按它自己的默认 3 条淘汰——池以为还活着的
    第一张图在 workerd 里早没了，导出要用已建好的那张图（`require_built`）时报「会话过期」整批失败。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 5)
    workers = []
    for i in range(5):
        name = f"fig_cap_{i}.py"
        (workerd_figs / name).write_text(FIG_SCRIPT, encoding="utf-8")
        w = pool.get(name, str(workerd_figs), "main")
        assert isinstance(w, pool.WorkerdWorker), "应当走 workerd 控制面"
        w.ensure_built()
        workers.append(w)
    first = workers[0]
    pdf = tmp_path / "first_still_alive.pdf"
    first.export("TestFig_a", [], str(pdf), "pdf", 200, require_built=True)
    assert pdf.exists()


@needs_workerd
def test_workerd_export_keeps_vector_text(workerd_figs, tmp_path):
    w = pool.get("fig_test.py", str(workerd_figs), "main")
    w.ensure_built()
    gid = _title_gid(w)
    patch = [{"gid": gid, "prop": "text", "value": "Vector Title"}]
    pdf = tmp_path / "workerd_export.pdf"
    w.export("TestFig_a", patch, str(pdf), "pdf", 300)
    with pymupdf.open(pdf) as doc:
        text = doc[0].get_text()
    assert "Vector Title" in text and "series-a" in text


@needs_workerd
def test_workerd_unknown_stem_is_structured_and_the_session_survives(workerd_figs):
    """业务错误不该把会话打死（只有状态未知的失败才 kill）。"""
    w = pool.get("fig_test.py", str(workerd_figs), "main")
    w.ensure_built()
    with pytest.raises(pool.WorkerError) as e:
        w.override("nope", [])
    assert e.value.code == "unknown_stem"
    assert w.alive(), "普通业务错误不该把会话标死"
    assert "manifest" in w.override("TestFig_a", [])


@needs_workerd
def test_workerd_timeout_kills_and_rebuilds(tmp_path, monkeypatch):
    """死循环脚本必须以超时收场，且下一次 get() 能拿到一条新会话。

    对照 Python 池的 `test_request_timeout_kills_and_rebuilds_worker`：
    报 code=worker_timeout、`alive()` 转 False、`get()` 原地重建。
    """
    from tavotto.engine import workerd_client

    if WORKERD_EXE is None:
        pytest.skip("没有 tavotto-workerd 产物")
    monkeypatch.setenv("TAVOTTO_WORKERD", WORKERD_EXE)
    workerd_client.reset_client()
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_hang.py").write_text(HANG_SCRIPT, encoding="utf-8")
    monkeypatch.setattr(pool, "BUILD_IDLE_TIMEOUT", 3.0)  # 静默看门狗，ADR 0050
    monkeypatch.setattr(pool, "BUILD_HARD_TIMEOUT", 30.0)
    try:
        w = pool.get("fig_hang.py", str(figs), "main")
        assert isinstance(w, pool.WorkerdWorker)
        with pytest.raises(pool.WorkerError) as e:
            w.ensure_built()
        assert e.value.code == pool.BUILD_TIMEOUT_CODE
        # workerd 那侧同一条判据（`session.rs` 的 `await_response`）
        assert "没有任何输出" in str(e.value)
        assert not w.alive()

        w2 = pool.get("fig_hang.py", str(figs), "main")
        assert w2 is not w and w2.alive()
    finally:
        pool.shutdown_all(figures_dir=str(figs), wait=True)
        workerd_client.reset_client()


@needs_workerd
@pytest.mark.parametrize("stale_op", ["draw", "close"])
def test_workerd_restart_never_routes_an_old_handle_into_another_project(
    workerd_figs, tmp_path, stale_op
):
    """workerd 崩溃重启后，**先恢复的是另一个项目**：旧句柄绝不能落进它的会话。

    两个项目有同名的图时，会话号一旦被新进程重用，A 的渲染与导出就静默变成 B 的图、
    A 的强关会杀掉 B 的会话，全程没有任何报错。
    """
    from tavotto.engine import workerd_client

    other = tmp_path / "other"
    other.mkdir()
    (other / "paper_style.py").write_text(PAPER_STYLE_STUB, encoding="utf-8")
    assert "Original Title" in FIG_SCRIPT
    (other / "fig_test.py").write_text(
        FIG_SCRIPT.replace("Original Title", "Other Project"), encoding="utf-8"
    )

    def titles(resp):
        text = json.dumps(resp["manifest"], ensure_ascii=False)
        return {t for t in ("Original Title", "Other Project") if t in text}

    try:
        a = pool.get("fig_test.py", str(workerd_figs), "main")
        a.ensure_built()
        b = pool.get("fig_test.py", str(other), "main")
        b.ensure_built()
        assert isinstance(a, pool.WorkerdWorker) and isinstance(b, pool.WorkerdWorker)
        assert titles(a.override("TestFig_a", [])) == {"Original Title"}
        before = tmp_path / "before.svg"
        a.export("TestFig_a", [], str(before), fmt="svg", dpi=100)

        proc = workerd_client.client()._proc
        proc.kill()
        proc.wait(timeout=10)

        assert titles(b.override("TestFig_a", [])) == {"Other Project"}
        b_sid, b_pid = b._session_id, b.child_pid
        if stale_op == "draw":
            after = tmp_path / "after.svg"
            a.export("TestFig_a", [], str(after), fmt="svg", dpi=100)
            foreign = tmp_path / "foreign.svg"
            b.export("TestFig_a", [], str(foreign), fmt="svg", dpi=100)
            assert _svg_ink(after) == _svg_ink(before)
            assert _svg_ink(after) != _svg_ink(foreign)
            assert titles(a.override("TestFig_a", [])) == {"Original Title"}
        else:
            a.force_kill()
        # B 没被 A 的旧句柄碰过：仍是同一条会话、同一个子进程
        assert titles(b.override("TestFig_a", [])) == {"Other Project"}
        assert (b._session_id, b.child_pid) == (b_sid, b_pid)
    finally:
        pool.shutdown_all(figures_dir=str(other), wait=True)


def _svg_ink(path: Path) -> list[str]:
    """SVG 里全部路径数据与变换：不含日期、随机 id 这类每次都变的东西。"""
    return re.findall(r'\s(?:d|transform)="([^"]+)"', path.read_text(encoding="utf-8"))


# ================== 写回事务全链路（真 matplotlib + Flask） ==================
# 上面测的是 worker 协议本身。这一节走**产品路径**：Flask 的
# `/api/engine/update_source` → 一次性 worker 干净重放 → 与热态 manifest 比几何
# → 原子替换磁盘上的原件。看护的是 ADR 里那条不变式：
#   热态所见 == 写进文件的 == 重开后重放出来的。
# 假 worker 测不到这条——那里 manifest 是我们自己造的，重放与热态天然一致。

REGISTRY = json.dumps(
    {
        "version": 1,
        "scripts": {
            "fig_test.py": {
                "entry": "main",
                "cost": "light",
                "notes": "",
                "stems": ["TestFig_a", "TestFig_3d", "TestFig_sc"],
            },
        },
    }
)


def _write_back_project(tmp_path, monkeypatch):
    """真图库 + 真渲染的 Flask test client。返回 (app 模块, client, figs)。"""
    from tavotto import app as m

    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")

    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "paper_style.py").write_text(PAPER_STYLE_STUB, encoding="utf-8")
    (figs / "fig_test.py").write_text(FIG_SCRIPT, encoding="utf-8")
    (figs / "tavotto_registry.json").write_text(REGISTRY, encoding="utf-8")
    # 写回覆盖的是磁盘上**已有**的原件（真实图库里它由脚本跑出来），先放一张
    doc = pymupdf.open()
    doc.new_page(width=200, height=100)
    doc.save(figs / "TestFig_a.pdf")
    doc.close()
    m.open_project(str(figs))
    return m, m.app.test_client(), figs


@pytest.fixture
def write_back(tmp_path, monkeypatch):
    from tavotto import app as m

    ctx = _write_back_project(tmp_path, monkeypatch)
    try:
        yield ctx
    finally:
        m.reset_projects()
        pool.shutdown_all(figures_dir=str(ctx[2]), wait=True)
        project_watch.stop()


@pytest.fixture
def replay_bases(monkeypatch):
    """记下**本次用例**经 `pool.one_shot()` 建出来的每一个 replay 目录。

    以前这些用例断言的是 `not list(pool.ENGINE_CACHE.glob("_replay-*"))`——
    「整个 pytest 进程史上从未留下过任何 replay 目录」。ENGINE_CACHE 由
    conftest 的 session 级 `TAVOTTO_DATA_DIR` 决定，**全进程共用一个**：
    按文件名排在前面的 `test_colorbar_orientation.py` 泄漏一个，账就记到这里
    （run 32937999297 的 `_replay-…-fig_cbar.py` 正是如此——目录名里的脚本名
    就是它的出身证明）。测试隔离只能让归因准确，不能替代产品清理，所以这里
    只收窄**归属**：本次写回自己建的目录，一个都不许剩。
    """
    real = pool.one_shot
    created: list[Path] = []

    def spy(*args, **kwargs):
        w = real(*args, **kwargs)
        created.append(Path(w.base))
        return w

    monkeypatch.setattr(pool, "one_shot", spy)
    return created


def _assert_this_write_back_leaked_nothing(created: list[Path]) -> None:
    """本次写回创建的一次性目录全部消失，且都已从 `_oneshot_bases` 注销。

    `created` 非空这一条不是凑数：写回哪天不再起干净重放了（或选路走偏），
    「泄漏清单为空」会恒真——那就是一道空门禁，比没有门禁更坏。
    """
    assert created, "这次写回本该经 one_shot() 起过至少一条干净重放会话"
    leaked = [p for p in created if p.exists()]
    assert not leaked, f"本次写回创建的一次性 worker 目录泄漏了: {leaked}"
    still_busy = [p for p in created if str(p) in pool._oneshot_bases]
    assert not still_busy, f"删干净了却还占着 prune 豁免名额: {still_busy}"


# ---------------- 同一 stem 的多个变体（Phase F，真渲染） ----------------


def _http_title_gid(client) -> str:
    resp = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    return next(
        el["gid"]
        for el in resp.get_json()["manifest"]["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )


def test_variants_take_turns_on_one_live_figure(write_back):
    """画布上两个同文件不同 override 的面板：各自的 SVG 与 manifest 必须配对。

    live figure 一个 stem 只有一份，两个变体轮流全量重放。**响应里内联的 SVG
    才是这一次的**——分两跳去 GET 磁盘上的 stem.svg，中间插进来的那次渲染
    会把它换掉（用户看到的是另一个面板的图，元素框却是自己的）。
    """
    _m, client, _figs = write_back
    gid = _http_title_gid(client)

    def render(title):
        resp = client.post(
            "/api/engine/render",
            json={
                "id": "TestFig_a.pdf",
                "inline_svg": True,
                "patches": [{"gid": gid, "prop": "text", "value": title}],
            },
        )
        assert resp.status_code == 200, resp.get_json()
        return resp.get_json()

    a1 = render("Variant AAA")
    b1 = render("Variant BBB")
    a2 = render("Variant AAA")

    for body, want in ((a1, "AAA"), (b1, "BBB"), (a2, "AAA")):
        assert want in body["svg"], body["svg"][:400]
        assert any(
            f["value"] == f"Variant {want}"
            for el in body["manifest"]["elements"]
            for f in el.get("editable", [])
            if f["prop"] == "text"
        )
    # 谁也没沾上谁：每份 SVG 里只有自己那个标题
    # （逐字节比 SVG 没有意义——matplotlib 每次给 defs 的 id 都不一样）
    assert "BBB" not in a1["svg"] and "BBB" not in a2["svg"]
    assert "AAA" not in b1["svg"]


def test_preview_png_is_state_neutral_across_variants(write_back):
    """`/api/engine/preview_png` 按 patches 出图，与热会话当前是哪个变体无关。

    这是 `/api/engine/png` 做不到的：它从 live figure 直接 savefig，谁最后渲染
    谁说了算——复制面板于是显示了另一个面板的像素。
    """
    _m, client, _figs = write_back
    gid = _http_title_gid(client)
    a = [{"gid": gid, "prop": "text", "value": "PNG Variant AAA"}]
    b = [{"gid": gid, "prop": "text", "value": "PNG Variant BBB"}]

    def png(patches):
        resp = client.post(
            "/api/engine/preview_png", json={"id": "TestFig_a.pdf", "patches": patches, "w": 400}
        )
        assert resp.status_code == 200, resp.get_json()
        assert resp.headers["Cache-Control"] == "no-store"
        return resp.data

    client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": a})
    b_while_hot_is_a = png(b)
    client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": b})
    b_while_hot_is_b = png(b)
    a_while_hot_is_b = png(a)

    assert b_while_hot_is_a == b_while_hot_is_b, "同一组 patches 必须得到同一张图"
    assert a_while_hot_is_b != b_while_hot_is_b, "不同变体不能出同一张图"

    # 出图不许污染热会话：随后一次 render 的 manifest 仍是最后设定的那个变体
    man = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": b}).get_json()[
        "manifest"
    ]
    assert any(
        f["value"] == "PNG Variant BBB"
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text"
    )


def _figs3_patches(client) -> tuple[list, str]:
    """FigS3 型的一组 patch：几何（子图 position）+ figure 锚定的文字位置。

    这正是当年出事的组合——几何一变，pos_frac 这类锚在 figure 分数上的属性
    必须被重放，否则热会话的状态与全量重放对不上。
    """
    resp = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    man = resp.get_json()["manifest"]
    title_gid = next(
        el["gid"]
        for el in man["elements"]
        for f in el.get("editable", [])
        if f["prop"] == "text" and f["value"] == "Original Title"
    )
    return [
        {"gid": "axes_0", "prop": "position", "value": [0.22, 0.20, 0.60, 0.62]},
        {"gid": title_gid, "prop": "text", "value": "Vector Title"},
        {"gid": title_gid, "prop": "pos_frac", "value": [0.46, 0.10]},
    ], title_gid


def _run_write_back(client, figs, paired_preview=False):
    """热会话应用 patches → 写回；返回 (响应体, patches)。"""
    from tavotto.engine import patchspec as ps

    patches, _gid = _figs3_patches(client)
    r = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": patches})
    assert r.status_code == 200, r.get_json()

    if paired_preview:
        preview = client.post(
            "/api/engine/preview_png",
            json={"id": "TestFig_a.pdf", "patches": patches, "w": 400, "with_manifest": True},
        )
        assert preview.status_code == 200, preview.get_json()

    resp = client.post(
        "/api/engine/update_source",
        json={
            "id": "TestFig_a.pdf",
            "patches": patches,
            "expected_mtime": int((figs / "TestFig_a.pdf").stat().st_mtime),
        },
    )
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["patch_hash"] == ps.patch_hash(patches)
    return body, patches


def test_drag_font_and_figure_size_write_back_and_reopen(write_back, tmp_path):
    """Compare the edited session, the actual written PDF, and a reopened session."""
    from tavotto import pdfbackend

    m, client, figs = write_back
    original = figs / "TestFig_a.pdf"
    original_bytes = original.read_bytes()
    script_bytes = (figs / "fig_test.py").read_bytes()
    edits = [
        {"gid": "axes_0.legend", "prop": "loc_frac", "value": [0.3, 0.4]},
        {"gid": "axes_0.xlabel", "prop": "fontsize", "value": 18},
        {"gid": "axes_0.ylabel", "prop": "fontsize", "value": 18},
        {"gid": "figure", "prop": "size_mm", "value": [120, 80]},
    ]
    base = client.post("/api/engine/render", json={"id": original.name, "patches": []})
    assert base.status_code == 200, base.get_json()
    for end in (1, 3, 4):
        rendered = client.post(
            "/api/engine/render", json={"id": original.name, "patches": edits[:end]}
        )
        assert rendered.status_code == 200, rendered.get_json()
        assert not rendered.get_json().get("warnings"), rendered.get_json()
    hot = rendered.get_json()["manifest"]
    assert hot["size_mm"] == pytest.approx([120, 80], abs=0.01)
    assert _bbox_of(hot, "axes_0.legend") != pytest.approx(
        _bbox_of(base.get_json()["manifest"], "axes_0.legend"), abs=0.005
    )

    worker, stem = m._engine_worker(original.name, safe_only=True)
    hot_png = worker.render_png(stem, 800).read_bytes()
    hot_pdf = tmp_path / "hot.pdf"
    assert not worker.export(stem, edits, str(hot_pdf), fmt="pdf", dpi=600).get("warnings")
    response = client.post(
        "/api/engine/update_source",
        json={
            "id": original.name,
            "patches": edits,
            "expected_mtime": int(original.stat().st_mtime),
        },
    )
    assert response.status_code == 200, response.get_json()
    receipt = response.get_json()
    assert receipt["verification"]["replay"] == "ok"
    assert receipt["verification"]["pixels"] == "ok"
    assert receipt["verification"]["elements"] > 0
    assert receipt["warnings"] == [] and "post_check" not in receipt
    assert original.read_bytes() != original_bytes
    assert (Path(receipt["backup_dir"]) / original.name).read_bytes() == original_bytes
    assert (figs / "fig_test.py").read_bytes() == script_bytes

    # PDFium independently reopens the written PDF and the hot export at the same resolution.
    hot_pdf_png, written_png = tmp_path / "hot-pdf.png", tmp_path / "written-pdf.png"
    pdfbackend.render_preview_png(hot_pdf, 800, hot_pdf_png)
    pdfbackend.render_preview_png(original, 800, written_png)
    extent = pdfbackend.compare_png_extent(hot_pdf_png, written_png)
    assert extent["ok"] and extent["total_pixels"] > 0 and extent["differing_pixels"] == 0
    size = pdfbackend.probe_asset(original, "pdf")
    assert [size["w_pt"] * 25.4 / 72, size["h_pt"] * 25.4 / 72] == pytest.approx(
        [120, 80], abs=0.05
    )

    # A new project and worker inherit the saved baseline from the written file.
    pool.shutdown_all(figures_dir=str(figs), wait=True)
    m.reset_projects()
    m.open_project(str(figs))
    panels = client.get("/api/panels").get_json()["panels"]
    reopened = next(p for p in panels if p["id"] == original.name)
    assert reopened["baked_current"] is True and reopened["baked_overrides"] == edits
    again = client.post(
        "/api/engine/render", json={"id": original.name, "patches": reopened["baked_overrides"]}
    )
    assert again.status_code == 200, again.get_json()
    diffs, compared = m._compare_manifests(hot, again.get_json()["manifest"])
    assert compared > 0 and not diffs, diffs
    cold, stem = m._engine_worker(original.name, safe_only=True)
    assert cold.render_png(stem, 800).read_bytes() == hot_png


@pytest.mark.parametrize("paired_preview", [False, True])
def test_write_back_verifies_a_clean_replay_and_keeps_vector_text(
    write_back, replay_bases, paired_preview
):
    """真链路：热态拖过文字、挪过子图 → 写回通过干净重放校验，产物仍是矢量。"""
    m, client, figs = write_back
    body, patches = _run_write_back(client, figs, paired_preview)

    assert body["verification"]["replay"] == "ok", body["verification"]
    assert body["verification"]["elements"] > 0
    # 纯几何修改（挪子图 / 拖文字）不许被像素门误伤——热态与重放本来就一致
    assert body["verification"]["pixels"] == "ok", body["verification"]
    assert body["updated"] == ["TestFig_a.pdf"]  # 图库里只有 PDF 这一份
    assert body["warnings"] == []
    assert "post_check" not in body, "落盘后的页面尺寸该与重放 manifest 一致"
    assert body["source_sha1"]["TestFig_a.pdf"] == m._sha1_of(figs / "TestFig_a.pdf")

    # 导出保真：写回的 PDF 里文字仍是矢量（不是栅格化的一张图）
    with pymupdf.open(figs / "TestFig_a.pdf") as doc:
        text = doc[0].get_text()
    assert "Vector Title" in text and "series-a" in text
    assert "x label" in text

    # 事务收尾：图库无半成品，**本次写回**建的一次性会话目录已经删干净
    assert not list(figs.glob(".*updating"))
    _assert_this_write_back_leaked_nothing(replay_bases)

    # 版本历史带上权威 patch_hash，热会话照常可用（重放没有动它）
    ctx = m.PROJECTS[m._project_id(figs.resolve())]
    assert m.load_baked(ctx)["TestFig_a"]["versions"][-1]["patch_hash"] == body["patch_hash"]
    again = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": patches})
    assert again.status_code == 200, again.get_json()


def test_write_back_blocks_when_the_script_changed_mid_session(write_back):
    """脚本在会话背后被改（watcher 的 2 秒轮询窗口）→ 阻断，原件零改动。"""
    _m, client, figs = write_back
    patches, _gid = _figs3_patches(client)
    client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": patches})
    before = (figs / "TestFig_a.pdf").read_bytes()

    (figs / "fig_test.py").write_text(FIG_SCRIPT + "\n# touched\n", encoding="utf-8")
    resp = client.post(
        "/api/engine/update_source", json={"id": "TestFig_a.pdf", "patches": patches}
    )
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "script_changed"
    assert (figs / "TestFig_a.pdf").read_bytes() == before
    assert not list(figs.glob(".*updating"))


# ---------------- 写回的像素门（issue #81，真链路） ----------------


def _series_line_gid(client) -> str:
    """TestFig_a 里那条 series-a 曲线的 gid（color / linestyle / alpha 都可改）。"""
    resp = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    return next(
        el["gid"]
        for el in resp.get_json()["manifest"]["elements"]
        if {"color", "linestyle", "alpha"} <= {f["prop"] for f in el.get("editable", [])}
    )


@pytest.mark.parametrize(
    "prop,value",
    [
        ("color", "#ff2222"),  # 颜色：几何一个字节不动
        ("linestyle", "--"),  # 线型：bbox 仍由数据范围决定，不变
        ("alpha", 0.25),  # 透明度：同上
    ],
)
def test_write_back_blocks_attribute_only_divergence(write_back, replay_bases, prop, value):
    """几何完全一致、只有纯属性不同的热态 → 写回必须 409（issue #81 的封口）。

    模拟的是 FigS3 / PR #49 那一类热态漂移：一条**绕过 pool 记账**的 override
    直接落在 worker 上（增量应用 / 还原的 bug 留下的残留状态，账本还以为热态
    就是这组 patches）。bbox / anchor 一项都没动，旧的 `_compare_manifests`
    报 0 处分歧——把它放行就是把错误颜色静默烙进用户原件。像素门必须接住。
    """
    _m, client, figs = write_back
    gid = _series_line_gid(client)
    before = (figs / "TestFig_a.pdf").read_bytes()

    worker = pool.get("fig_test.py", str(figs), "main")
    resp = worker.request(
        {
            "cmd": "override",
            "stem": "TestFig_a",
            "patches": [{"gid": gid, "prop": prop, "value": value}],
        }
    )
    assert resp.get("ok"), resp
    assert not resp.get("warnings"), resp

    r = client.post("/api/engine/update_source", json={"id": "TestFig_a.pdf", "patches": []})
    assert r.status_code == 409, (prop, r.get_json())
    body = r.get_json()
    assert body["code"] == "replay_divergence"
    pixel = next((d for d in body["diffs"] if d["field"] == "pixels"), None)
    assert pixel is not None, body["diffs"]
    assert pixel["metrics"]["total_pixels"] > 0

    # 原件零改动，图库无半成品，**本次**写回的一次性会话不泄漏
    assert (figs / "TestFig_a.pdf").read_bytes() == before
    assert not list(figs.glob(".*updating"))
    _assert_this_write_back_leaked_nothing(replay_bases)


def test_write_back_without_overrides_passes_the_pixel_gate(write_back):
    """无 override 的正常写回照常通过，且响应里如实报告像素门跑过了。"""
    _m, client, figs = write_back
    client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": []})
    resp = client.post("/api/engine/update_source", json={"id": "TestFig_a.pdf", "patches": []})
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    assert body["verification"]["replay"] == "ok"
    assert body["verification"]["pixels"] == "ok"


def test_write_back_with_attribute_patches_passes_the_pixel_gate(write_back):
    """走正门的属性修改（颜色）热态 == 重放，像素门不许误伤。"""
    _m, client, figs = write_back
    gid = _series_line_gid(client)
    patches = [{"gid": gid, "prop": "color", "value": "#ff2222"}]
    r = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": patches})
    assert r.status_code == 200, r.get_json()
    resp = client.post(
        "/api/engine/update_source", json={"id": "TestFig_a.pdf", "patches": patches}
    )
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["verification"]["pixels"] == "ok"


@needs_workerd
@pytest.mark.parametrize("paired_preview", [False, True])
def test_workerd_write_back_replays_without_leaking_a_session(
    tmp_path, monkeypatch, replay_bases, paired_preview
):
    """workerd 路径同语义，且**一次性会话不泄漏**。

    workerd 按 spawn 规格哈希复用会话（引用计数，ADR 0004）：重放会话靠独立的
    out_dir + 一次性 salt env 拿到自己的那条。写完之后 supervisor 手里只该剩下
    热会话——泄漏的话每写回一次就多端一份整套 Figure 的内存。
    """
    from tavotto import app as m
    from tavotto.engine import workerd_client

    monkeypatch.setenv("TAVOTTO_WORKERD", WORKERD_EXE or "0")
    workerd_client.reset_client()
    _m, client, figs = _write_back_project(tmp_path, monkeypatch)
    try:
        worker = pool.get("fig_test.py", str(figs), "main")
        assert isinstance(worker, pool.WorkerdWorker), "应当走 workerd 控制面"

        body, _patches = _run_write_back(client, figs, paired_preview)
        assert body["verification"]["replay"] == "ok", body["verification"]
        with pymupdf.open(figs / "TestFig_a.pdf") as doc:
            assert "Vector Title" in doc[0].get_text()

        sessions = workerd_client.client().call("sessions", timeout=10.0)["sessions"]
        assert len(sessions) == 1, f"重放会话没被回收: {sessions}"
        _assert_this_write_back_leaked_nothing(replay_bases)
    finally:
        m.reset_projects()
        pool.shutdown_all(figures_dir=str(figs), wait=True)
        project_watch.stop()
        workerd_client.reset_client()


FOLLOW_SCRIPT = """\
import matplotlib.pyplot as plt
import numpy as np


def main():
    # 1) 带色条的子图：色条是 fig.colorbar 造出来的**独立 axes**
    fig, ax = plt.subplots(figsize=(3, 2))
    im = ax.imshow(np.arange(9).reshape(3, 3))
    fig.colorbar(im, ax=ax)
    fig.savefig("FollowCbar.pdf")

    # 2) twinx：叠在同一块地方的第二套刻度
    fig2, ax2 = plt.subplots(figsize=(3, 2))
    ax2.plot([0, 1], [0, 1])
    ax2.twinx().plot([0, 1], [1, 0])
    fig2.savefig("FollowTwin.pdf")

    # 3) sharex 的上下两个子图：**共享轴但不是孪生轴**，落点完全不同
    fig3, axes3 = plt.subplots(2, 1, figsize=(3, 3), sharex=True)
    axes3[0].plot([0, 1], [0, 1])
    axes3[1].plot([0, 1], [1, 0])
    fig3.savefig("FollowShare.pdf")
"""


def _follow_of(manifest, gid):
    el = next(e for e in manifest["elements"] if e["gid"] == gid)
    return el.get("follow_gids")


def test_axes_follow_gids_cover_colorbar_and_twin_but_not_shared(tmp_path):
    """manifest 要说清「拖这个子图时谁跟着走」——色条轴与孪生轴跟，共享轴不跟。

    子图的标题 / 轴标签是 Axes 的孩子，set_position 一挪天然跟着走；跟不动的
    是视觉上一体、artist 树上却平级的那些 axes。判据不能只看「共享 x 轴」：
    `subplots(sharex=True)` 的上下两个子图同样共享 x，把它们连起来的话拖一个
    子图会把整列一起拖走，所以还要求 position 基本重合。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_follow.py").write_text(FOLLOW_SCRIPT, encoding="utf-8")
    proc = _spawn(figs / "fig_follow.py", figs, tmp_path)
    try:
        _rpc(proc, {"cmd": "build"})

        # 色条：宿主点名色条轴，色条轴自己不反过来点名宿主
        man = _rpc(proc, {"cmd": "override", "stem": "FollowCbar", "patches": []})["manifest"]
        cbar_gid = next(
            e["gid"] for e in man["elements"] if e["role"] == "axes" and e.get("is_colorbar")
        )
        host_gid = next(
            e["gid"] for e in man["elements"] if e["role"] == "axes" and not e.get("is_colorbar")
        )
        assert _follow_of(man, host_gid) == [cbar_gid]
        assert _follow_of(man, cbar_gid) is None

        # twinx：两边互相点名（拖哪个都该带上另一个）
        man = _rpc(proc, {"cmd": "override", "stem": "FollowTwin", "patches": []})["manifest"]
        twins = [e["gid"] for e in man["elements"] if e["role"] == "axes"]
        assert len(twins) == 2, twins
        assert _follow_of(man, twins[0]) == [twins[1]]
        assert _follow_of(man, twins[1]) == [twins[0]]

        # sharex 的并排子图：共享轴 ≠ 孪生轴，一条联动都不能有
        man = _rpc(proc, {"cmd": "override", "stem": "FollowShare", "patches": []})["manifest"]
        for e in man["elements"]:
            if e["role"] == "axes":
                assert e.get("follow_gids") is None, e
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


# ---------------------------------------------------------------------------
# Collection 的包围盒兜底（CompatBench minimum 档抓到的）
# ---------------------------------------------------------------------------
FILL_LIB = """\
import numpy as np
import matplotlib.pyplot as plt


def main():
    t = np.linspace(0.0, 6.0, 40)
    a = np.sin(t) + 1.5
    fig, ax = plt.subplots(figsize=(3.6, 2.4))
    ax.plot(t, a, label="mean")
    ax.fill_between(t, a - 0.3, a + 0.3, alpha=0.35, label="band")
    ax.set_title("Error band")
    ax.legend()
    fig.savefig("FillBand.pdf")

    fig2, bx = plt.subplots(figsize=(3.2, 2.8))
    bx.pcolor(np.arange(64, dtype="float64").reshape(8, 8), cmap="viridis")
    bx.set_title("Mesh")
    fig2.savefig("FillMesh.pdf")
"""


def test_fill_between_area_is_editable(tmp_path):
    """`fill_between` 的填充区必须进 manifest 并且真的能改。

    **matplotlib 3.8 上 `PolyCollection.get_window_extent()` 回的是 `-inf`**
    （3.10+ 换成 FillBetweenPolyCollection 才自带可用的框），于是整片填充区
    在界面上不存在——而 pyproject 宣称的下界正是 3.8。CompatBench 的
    minimum 档把它抓了出来（`art_fill_between` 是 Tier 1）。修法与散点当年
    同一条：artist 给不出框时用数据范围换算。
    """
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_fill.py").write_text(FILL_LIB, encoding="utf-8")
    w = pool.one_shot("fig_fill.py", str(figs), "main")
    try:
        w.ensure_built()
        man = w.override("FillBand", [])["manifest"]
        fills = [e for e in man["elements"] if e["role"] == "fill"]
        assert fills, "fill_between 的填充区没有进 manifest"
        gid = fills[0]["gid"]
        resp = w.override("FillBand", [{"gid": gid, "prop": "facecolor", "value": "#AA5533"}])
        assert not (resp.get("warnings") or []), resp["warnings"]
        got = next(
            f["value"]
            for e in resp["manifest"]["elements"]
            if e["gid"] == gid
            for f in e["editable"]
            if f["prop"] == "facecolor"
        )
        assert got.lower() == "#aa5533"
    finally:
        pool.discard(w)


def test_scalar_mapped_meshes_never_advertise_facecolor(tmp_path):
    """标量映射的网格（pcolor / pcolormesh / hexbin）**进 manifest，但不给
    facecolor**。

    钉住的取舍没变，只是判据变准了：它们的 facecolors 每次 draw 由
    `update_scalarmappable()` 从数组重算，`set_facecolor` 在屏幕上一个像素
    都不会变——「设了下一帧被顶回去」比不支持更坏。2026-08-21 之前这条靠
    「整个不登记」实现，代价是用户连改色图、改 clim、加网格线都做不到，而
    那三件事**是真的生效的**。现在由 `overrides.collection_caps()` 按真实
    getter 实况裁决：`facecolor` 不给，`cmap` / `vmin` / `vmax` 与描边照给。

    换句话说这条用例现在守的是**能力探针**，不是元素表的黑名单；
    `tests/test_artist_families.py::test_color_mapped_collections_do_not_advertise_facecolor`
    从另一头（散点 + QuadMesh）守着同一条判据。
    """
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_fill.py").write_text(FILL_LIB, encoding="utf-8")
    w = pool.one_shot("fig_fill.py", str(figs), "main")
    try:
        w.ensure_built()
        man = w.override("FillMesh", [])["manifest"]
        meshes = [e for e in man["elements"] if e["role"] in ("fill", "collection")]
        assert meshes, "标量映射的网格整个没进 manifest——它的色图与描边是真改得动的"
        props = {f["prop"] for e in meshes for f in e["editable"]}
        assert "facecolor" not in props, "映射中的网格给了 facecolor——它的编辑会被 colormap 顶回去"
        assert {"cmap", "vmin", "vmax"} <= props, "映射中的网格连色图都改不了"
        assert [e for e in man["elements"] if e["role"] == "title"], (
            "整张图都没进 manifest，兜底判据写反了"
        )
    finally:
        pool.discard(w)


# ---------------------------------------------------------------------------
# 别名组：广播型 prop 与它管着的窄 prop（overrides.ALIAS_GROUPS）
# ---------------------------------------------------------------------------
ALIAS_LIB = """\
import numpy as np
import matplotlib.pyplot as plt


def main():
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(5.4, 2.4))
    ax.bar(["a", "b", "c"], [3.0, 5.0, 2.0], label="counts")
    ax.plot([0, 1, 2], [4.0, 2.0, 5.0], label="trend")
    ax.legend(title="series")
    ax.set_title("Bars")
    im = bx.imshow(np.arange(36).reshape(6, 6), cmap="viridis")
    fig.colorbar(im, ax=bx).set_label("intensity")
    bx.set_title("Map")
    fig.tight_layout()
    fig.savefig("Alias.pdf")
"""

#: (广播 gid, 广播 prop, 广播值, 窄 gid, 窄 prop, 窄值)。三族别名各取一条。
#: 窄端一律避开成员 0——整组字段报的是成员 0（图例 2026-09-25 起改报 `_fontsize`，
#: 其余族照旧），覆盖它会让「广播落没落」在 manifest 上分不出来（同
#: test_equivalence_matrix 里那条说明）。
ALIAS_CASES = [
    ("axes_0.legend", "fontsize", 7.5, "axes_0.legend.texts_1", "fontsize", 9.5),
    ("axes_0.legend", "title_fontsize", 7.0, "axes_0.legend.title", "fontsize", 11.0),
    (
        "axes_0.barseries_0",
        "facecolor",
        "#775599",
        "axes_0.barseries_0.bar_1",
        "facecolor",
        "#22aa44",
    ),
    ("axes_2.colorbar", "tick_fontsize", 6.0, "axes_2.yticks", "fontsize", 9.0),
]


def _alias_worker(tmp_path):
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_alias.py").write_text(ALIAS_LIB, encoding="utf-8")
    w = pool.one_shot("fig_alias.py", str(figs), "main")
    w.ensure_built()
    return w


def _same_val(a, b) -> bool:
    if isinstance(a, str) or isinstance(b, str):
        return str(a).lower() == str(b).lower()
    return a == pytest.approx(b, rel=1e-6, abs=1e-6)


@pytest.mark.parametrize(
    "bgid,bprop,bval,ngid,nprop,nval",
    ALIAS_CASES,
    ids=[f"{c[0].split('.')[-1]}-{c[1]}" for c in ALIAS_CASES],
)
def test_overlapping_override_undo_returns_to_the_script_original(
    tmp_path, bgid, bprop, bval, ngid, nprop, nval
):
    """广播 → 窄 → 撤销窄 → 撤销广播，每一步都核对，最后必须回到脚本原样。

    坏掉的样子：`originals` 存的是「第一次碰到这个 key 时的当前值」，所以窄
    prop 记下的「原样」已经是被广播改过的值。撤销之后字号/颜色停在广播值，
    **回不到脚本原样**，而且全程零 warning。

    **等价性矩阵看不到这一条**：`_three_ways` 的「清空 → 重放同一份全量」会
    立刻把同样的值再设回去，坏掉的清空被下一步盖住了。撤销语义只能在这里钉。

    步骤顺序是**刻意**的：③ 必须从「两条都在」**直接**回到空列表。中间先撤
    窄的再撤广播的话，窄那次的还原（写的是被广播改过的值）恰好把状态摆成
    对的，第二次还原就看不出问题了——这条用例最早正是这么写的，修复前照样
    全绿。一条在 bug 面前也绿的用例，比没有更坏。
    """
    w = _alias_worker(tmp_path)
    try:
        base = w.override("Alias", [])["manifest"]
        b0 = _field_value(base, bgid, bprop)
        n0 = _field_value(base, ngid, nprop)
        bpatch = {"gid": bgid, "prop": bprop, "value": bval}
        npatch = {"gid": ngid, "prop": nprop, "value": nval}

        # ① 只有广播：窄端跟着走（这条 case 的前提）
        r = w.override("Alias", [bpatch])
        assert not (r.get("warnings") or []), r["warnings"]
        assert _same_val(_field_value(r["manifest"], ngid, nprop), bval), (
            "广播 prop 没有作用到窄端——这条 case 的前提就不成立"
        )

        # ② 加上窄端：窄端听自己的
        r = w.override("Alias", [bpatch, npatch])
        assert not (r.get("warnings") or []), r["warnings"]
        assert _same_val(_field_value(r["manifest"], ngid, nprop), nval)

        # ③ **两条 → 空**，一步到位。这一步才是原 bug 的现场。
        r = w.override("Alias", [])
        assert not (r.get("warnings") or []), r["warnings"]
        got = _field_value(r["manifest"], ngid, nprop)
        assert _same_val(got, n0), f"{ngid}.{nprop} 没回到脚本原样：{n0!r} → {got!r}"
        assert _same_val(_field_value(r["manifest"], bgid, bprop), b0)

        # ④ 再摆一次，这次只撤窄的：**回落到广播那一档**，不是脚本原样
        w.override("Alias", [bpatch, npatch])
        r = w.override("Alias", [bpatch])
        assert not (r.get("warnings") or []), r["warnings"]
        assert _same_val(_field_value(r["manifest"], ngid, nprop), bval), (
            "撤销窄 override 应当回落到广播那一档，而不是脚本原样"
        )

        # ⑤ 收尾：广播也撤掉，仍然回得到脚本原样
        r = w.override("Alias", [])
        assert not (r.get("warnings") or []), r["warnings"]
        assert _same_val(_field_value(r["manifest"], ngid, nprop), n0)
    finally:
        pool.discard(w)


def test_overlapping_override_undo_of_the_broadcast_keeps_the_narrow_one(tmp_path):
    """反过来：撤销**广播**、留着窄的。窄的那一条必须活着，其余回原样。

    还原广播写的是整组，会把窄 prop 一起冲掉——不重放的话用户会看到
    「我只取消了整体设置，单条的也跟着没了」。
    """
    w = _alias_worker(tmp_path)
    try:
        base = w.override("Alias", [])["manifest"]
        n0_other = _field_value(base, "axes_0.legend.texts_0", "fontsize")

        w.override(
            "Alias",
            [
                {"gid": "axes_0.legend", "prop": "fontsize", "value": 7.5},
                {"gid": "axes_0.legend.texts_1", "prop": "fontsize", "value": 9.5},
            ],
        )
        r = w.override(
            "Alias", [{"gid": "axes_0.legend.texts_1", "prop": "fontsize", "value": 9.5}]
        )
        assert not (r.get("warnings") or []), r["warnings"]
        man = r["manifest"]
        assert _same_val(_field_value(man, "axes_0.legend.texts_1", "fontsize"), 9.5), (
            "撤销广播把窄 override 一起冲掉了"
        )
        assert _same_val(_field_value(man, "axes_0.legend.texts_0", "fontsize"), n0_other), (
            "没被单独 override 的那一条应当回到脚本原样"
        )
    finally:
        pool.discard(w)


def test_overlapping_override_is_independent_of_patch_list_order(tmp_path):
    """`apply` 是**全量列表**语义：同一组 patch 无论列表序如何都落成同一张图。

    广播必须先于它管着的窄 prop。顺序一乱，同一份文档在热会话与全量重放里
    会画出两张图——而那正是写回自检 409 的成因。
    """
    w = _alias_worker(tmp_path)
    try:
        b = {"gid": "axes_0.legend", "prop": "fontsize", "value": 8.0}
        n = {"gid": "axes_0.legend.texts_1", "prop": "fontsize", "value": 12.0}
        forward = w.override("Alias", [b, n])["manifest"]
        got_f = [_field_value(forward, f"axes_0.legend.texts_{i}", "fontsize") for i in (0, 1)]
        w.override("Alias", [])
        reverse = w.override("Alias", [n, b])["manifest"]
        got_r = [_field_value(reverse, f"axes_0.legend.texts_{i}", "fontsize") for i in (0, 1)]
        assert got_f == got_r == [8.0, 12.0], (got_f, got_r)
    finally:
        pool.discard(w)


# ---------------------------------------------------------------------------
# 线组 LineCollection（CompatBench artist 普查里权重最高的缺口）
# ---------------------------------------------------------------------------
LINECOLL_LIB = """\
import numpy as np
import matplotlib.pyplot as plt


def main():
    # hlines / vlines：两条独立的 LineCollection
    fig, ax = plt.subplots(figsize=(3.6, 2.4))
    ax.plot([0, 1, 2, 3], [1, 3, 2, 4])
    ax.hlines([1.5, 2.5], xmin=0, xmax=3, colors="#B4473C", linestyles="--")
    ax.vlines([1.0, 2.0], ymin=1, ymax=4, colors="#5B8C5A")
    ax.set_title("Reference lines")
    fig.savefig("LcLines.pdf")

    # eventplot：EventCollection 是 LineCollection 的子类，而且 get_color()
    # 回的是**一维**数组（hlines 回二维）——两种形状都要认
    fig2, bx = plt.subplots(figsize=(3.6, 2.4))
    bx.eventplot([np.linspace(0, 1, 12)], colors=["#2F6FB2"])
    bx.set_title("Events")
    fig2.savefig("LcEvents.pdf")

    # contour：**必须仍然不被登记**（QuadContourSet 是标量映射的，而且不是
    # LineCollection 子类）。它是这条改动最容易误伤的东西。
    x = np.linspace(-2.0, 2.0, 30)
    xx, yy = np.meshgrid(x, x)
    fig3, cx = plt.subplots(figsize=(3.2, 2.8))
    cx.contour(xx, yy, np.exp(-(xx ** 2 + yy ** 2)), levels=6, cmap="viridis")
    cx.set_title("Contour")
    fig3.savefig("LcContour.pdf")
"""


def _lc_worker(tmp_path):
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_lc.py").write_text(LINECOLL_LIB, encoding="utf-8")
    w = pool.one_shot("fig_lc.py", str(figs), "main")
    w.ensure_built()
    return w


def _lc_field(man, gid, prop):
    for el in man["elements"]:
        if el["gid"] == gid:
            for f in el.get("editable", []):
                if f["prop"] == prop:
                    return f["value"]
    return None


def test_line_collections_are_registered_and_editable(tmp_path):
    """`hlines`/`vlines` 的参考线必须进 manifest 且样式改得动。

    它们是 LineCollection，2026-08-21 之前整族不被识别——artist 普查里
    未识别 8/10、涉及 5 个 case，是当时权重最高的缺口。
    """
    w = _lc_worker(tmp_path)
    try:
        man = w.override("LcLines", [])["manifest"]
        lcs = [e for e in man["elements"] if e["role"] == "linecoll"]
        assert len(lcs) == 2, f"hlines + vlines 应是两条线组，实际 {len(lcs)}"
        gid = lcs[0]["gid"]
        assert _lc_field(man, gid, "color").lower() == "#b4473c"
        assert _lc_field(man, gid, "linestyle") == "--"

        resp = w.override(
            "LcLines",
            [
                {"gid": gid, "prop": "color", "value": "#118844"},
                {"gid": gid, "prop": "linewidth", "value": 3.0},
                {"gid": gid, "prop": "linestyle", "value": ":"},
            ],
        )
        assert not (resp.get("warnings") or []), resp["warnings"]
        got = resp["manifest"]
        assert _lc_field(got, gid, "color").lower() == "#118844"
        assert _lc_field(got, gid, "linewidth") == pytest.approx(3.0)
        assert _lc_field(got, gid, "linestyle") == ":"
    finally:
        pool.discard(w)


def test_line_collection_edits_undo_exactly(tmp_path):
    """撤销必须回到**脚本原样**，一个字节不差。

    `linestyle` 是这里的雷：`get_linestyle()` 回的是按线宽缩放过的 dash
    序列，而 `set_linestyle()` 会把喂进去的值再缩放一遍——拿它当 originals
    存，撤销之后线型不是原来那条，而且每撤一次再放大一次（实测 `--` 在
    lw=1.5 下 5.55 → 回灌成 8.325）。所以 getter 存的是未缩放规格。
    """
    w = _lc_worker(tmp_path)
    try:
        base = w.override("LcLines", [])["manifest"]
        gid = next(e["gid"] for e in base["elements"] if e["role"] == "linecoll")
        before = {
            p: _lc_field(base, gid, p)
            for p in ("color", "linewidth", "linestyle", "alpha", "visible")
        }

        w.override(
            "LcLines",
            [
                {"gid": gid, "prop": "color", "value": "#118844"},
                {"gid": gid, "prop": "linewidth", "value": 3.0},
                {"gid": gid, "prop": "linestyle", "value": ":"},
            ],
        )
        restored = w.override("LcLines", [])
        assert not (restored.get("warnings") or []), restored["warnings"]
        after = {p: _lc_field(restored["manifest"], gid, p) for p in before}
        assert after == before, f"撤销没回到原样：{before} → {after}"
    finally:
        pool.discard(w)


def test_event_collection_color_survives_the_one_dimensional_array(tmp_path):
    """EventCollection 的 `get_color()` 回**一维** RGBA（hlines 回二维）。

    不做形状归一的话 `colors[0]` 取到的是一个浮点数，界面上那个颜色就是
    从 0.18 编出来的一串垃圾。
    """
    w = _lc_worker(tmp_path)
    try:
        man = w.override("LcEvents", [])["manifest"]
        gid = next(e["gid"] for e in man["elements"] if e["role"] == "linecoll")
        assert _lc_field(man, gid, "color").lower() == "#2f6fb2"
    finally:
        pool.discard(w)


def test_contour_is_still_not_registered_as_line_collections(tmp_path):
    """等值线**必须仍然不被登记**——这是线组那条改动最容易误伤的东西。

    `contour` / `contourf` 在 3.8 与 3.11 上都只产出**一个**
    `QuadContourSet`：它既不是 LineCollection 子类、又是标量映射的
    （颜色由 colormap 每帧重算），两条判据各自都挡得住。放它进来的话
    `art_contour` 会从「一个干净的已知缺口」变成一堆改了不生效的条目。
    """
    w = _lc_worker(tmp_path)
    try:
        man = w.override("LcContour", [])["manifest"]
        assert not [e for e in man["elements"] if e["role"] == "linecoll"], (
            "等值线被当成线组登记了——它的 color 编辑会被 colormap 顶回去"
        )
        assert [e for e in man["elements"] if e["role"] == "title"], (
            "整张图都没进 manifest，判据写反了"
        )
    finally:
        pool.discard(w)


def test_line_collections_expose_style_only_never_data(tmp_path):
    """线组**只开样式**。「几条线、落在哪」是脚本的数据，改它该回代码——
    与 3D 盒内属性、散点数据同一条产品边界。这条钉住边界不被顺手放宽。"""
    w = _lc_worker(tmp_path)
    try:
        man = w.override("LcLines", [])["manifest"]
        el = next(e for e in man["elements"] if e["role"] == "linecoll")
        props = {f["prop"] for f in el["editable"]}
        assert props == {"color", "linewidth", "linestyle", "alpha", "visible", "zorder"}, props
        # 路径几何**要给**（2026-09-11 第三批 a0a96a12：pathgeom 会按 N 条子路径出
        # `multi_path`）——线组的 bbox 常常就是整个子图，只给 bbox 会把底下热力图 /
        # 位图的点击偷走。给几何不等于开数据：上面那行 props 才是这条边界。
        geom = el.get("geometry")
        assert geom, "线组没有路径几何，命中区退回整块 bbox 会偷走底下元素的点击"
        assert geom["kind"] in ("multi_path", "polyline"), geom["kind"]
        assert geom["stroke"] and not geom["fill"], geom
        assert el.get("bbox"), "线组连 bbox 都没有，前端选不中它"
    finally:
        pool.discard(w)


# ---------------------------------------------------------------------------
# 子 axes（inset_axes / secondary_[xy]axis）
# CompatBench 的 ax_inset / ax_secondary_x / ax_secondary_y 抓到的缺口
# ---------------------------------------------------------------------------
CHILD_AXES_LIB = """\
import numpy as np
import matplotlib.pyplot as plt


def main():
    x = np.linspace(1.0, 10.0, 40)

    fig, ax = plt.subplots(figsize=(3.8, 2.6))
    ax.plot(x, np.log(x))
    ax.set_title("Host")
    inset = ax.inset_axes([0.55, 0.14, 0.4, 0.36])
    inset.plot(x[:12], np.log(x[:12]), color="#B4473C")
    inset.set_title("Zoom")
    fig.savefig("ChildInset.pdf")

    fig2, bx = plt.subplots(figsize=(3.8, 2.6))
    bx.plot(x, 1.0 / x)
    bx.set_xlabel("wavelength (nm)")
    sec = bx.secondary_xaxis("top", functions=(lambda v: 1000.0 / v,
                                               lambda v: 1000.0 / v))
    sec.set_xlabel("wavenumber")
    fig2.savefig("ChildSecondary.pdf")

    # 对照组：一张**没有**子 axes 的图，用来钉住存量 gid 编号不变
    fig3, (c1, c2) = plt.subplots(1, 2, figsize=(4.6, 2.2))
    c1.plot(x, x)
    c2.plot(x, -x)
    c2.twinx().plot(x, x ** 2)
    fig3.savefig("ChildNone.pdf")

    # 双生轴全家福：twiny（上）、twinx（右）、同侧第二条 twinx（右 2）
    fig4, dx = plt.subplots(figsize=(3.8, 2.6))
    dx.plot(x, x)
    ty = dx.twiny()
    ty.plot(x * 2.0, x)
    t1 = dx.twinx()
    t1.plot(x, x ** 1.5)
    t2 = dx.twinx()
    t2.plot(x, np.sqrt(x))
    t2.spines["right"].set_position(("outward", 28))
    fig4.savefig("ChildTwins.pdf")
"""


def _child_axes_worker(tmp_path):
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_child.py").write_text(CHILD_AXES_LIB, encoding="utf-8")
    w = pool.one_shot("fig_child.py", str(figs), "main")
    w.ensure_built()
    return w


def _el_of(man: dict, gid: str) -> dict:
    return next(e for e in man["elements"] if e["gid"] == gid)


def _props_of(man: dict, gid: str) -> list[str]:
    return [f["prop"] for f in _el_of(man, gid).get("editable", [])]


def _field_of(man: dict, gid: str, prop: str):
    return next(f["value"] for f in _el_of(man, gid)["editable"] if f["prop"] == prop)


def test_inset_axes_contents_are_registered_and_editable(tmp_path):
    """`ax.inset_axes(...)` 建出来的插图挂在 `ax.child_axes` 上、**不在
    `fig.axes` 里**，instrument 以前压根不遍历它——插图里的曲线选不中。

    CompatBench 的 `ax_inset` 一度全绿，正因为它的期望只写了宿主 axes 的
    元素：宿主那条曲线满足了期望，而插图整个不存在这件事被盖住了。
    """
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildInset", [])["manifest"]
        gids = [e["gid"] for e in man["elements"]]
        assert "axes_1" in gids, f"插图没进元素表：{gids}"
        assert _el_of(man, "axes_1")["label"] == "插图 1"
        assert "axes_1.lines_0" in gids, "插图里的曲线选不中"
        assert "axes_1.title" in gids, "插图的标题选不中"

        before = _field_of(man, "axes_1.title", "fontsize")
        resp = w.override("ChildInset", [{"gid": "axes_1.title", "prop": "fontsize", "value": 7.5}])
        assert not (resp.get("warnings") or []), resp["warnings"]
        assert _field_of(resp["manifest"], "axes_1.title", "fontsize") == pytest.approx(7.5)
        back = w.override("ChildInset", [])
        assert not (back.get("warnings") or [])
        assert _field_of(back["manifest"], "axes_1.title", "fontsize") == pytest.approx(before)
    finally:
        pool.discard(w)


def test_secondary_axis_label_is_editable(tmp_path):
    """`secondary_xaxis()` 的轴标签必须改得动——它是这类轴上最常改的东西。"""
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildSecondary", [])["manifest"]
        gids = [e["gid"] for e in man["elements"]]
        assert "axes_1" in gids and _el_of(man, "axes_1")["label"] == "次坐标轴 1"
        assert "axes_1.xlabel" in gids, f"次坐标轴的标签选不中：{gids}"

        resp = w.override(
            "ChildSecondary", [{"gid": "axes_1.xlabel", "prop": "text", "value": "波数"}]
        )
        assert not (resp.get("warnings") or []), resp["warnings"]
        assert _field_of(resp["manifest"], "axes_1.xlabel", "text") == "波数"
        back = w.override("ChildSecondary", [])
        assert _field_of(back["manifest"], "axes_1.xlabel", "text") == "wavenumber"
    finally:
        pool.discard(w)


def test_secondary_axis_never_exposes_position(tmp_path):
    """**反向断言**：次坐标轴的落位由父级 `_axes_locator` 按 `set_location` 每帧重算
    ——「贴在父轴哪一边」是它的语义，不是排版位置，不给这个字段。

    插图（`ax.inset_axes`）从前也在这里：`set_position` 一 draw 就被定位器顶回去。
    ADR 0100 起 `overrides._set_axes_position` 落位时把定位器摘下来，插图的
    position 钉得住，于是放开——见下一条用例。
    """
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildSecondary", [])["manifest"]
        assert "position" not in _props_of(man, "axes_1"), "次坐标轴出了 position 字段"
        assert _el_of(man, "axes_1")["resizable"] is False, (
            "resizable 与 position 字段不一致，前端会拿着一个后端不认的 prop 发 override"
        )
        assert "position" in _props_of(man, "axes_0")
        assert _el_of(man, "axes_0")["resizable"] is True
    finally:
        pool.discard(w)


def test_inset_axes_position_holds_and_undoes(tmp_path):
    """插图宣称 position，写下的位置就是画出来的位置（不被定位器顶回去）；撤销逐位回原样，
    插图重新跟着定位器走。manifest 点名宿主（`inset_of`）：前端拖宿主时带着挪过的插图。"""
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildInset", [])["manifest"]
        el = _el_of(man, "axes_1")
        assert el["resizable"] is True and el.get("inset_of") == "axes_0", el
        x0, y0, pw, ph = _field_of(man, "axes_1", "position")
        want = [round(x0 - 0.1, 4), round(y0 + 0.05, 4), pw, ph]
        resp = w.override("ChildInset", [{"gid": "axes_1", "prop": "position", "value": want}])
        assert not (resp.get("warnings") or []), resp["warnings"]
        got = _field_of(resp["manifest"], "axes_1", "position")
        assert got == pytest.approx(want, abs=1e-4), f"插图被定位器顶回去了：{got}"
        back = w.override("ChildInset", [])["manifest"]
        assert _field_of(back, "axes_1", "position") == pytest.approx([x0, y0, pw, ph], abs=1e-9)
    finally:
        pool.discard(w)


def test_secondary_axis_hides_the_slaved_data_range(tmp_path):
    """次坐标轴的数据范围由父轴经换算函数每帧重算，整组不出。

    实测（mpl 3.11.1）：`set_xlim` 与 `invert_xaxis` 被顶回去、`set_aspect`
    被 matplotlib 自己拒绝并 warning、`get_xscale()` 回的是 `'function'`
    （`scale_options` 给不出合理选项）。

    **插图不在此列**——它的 xlim / scale 是真能改的。两者的落位都锁着，
    但数据范围只有次坐标轴是从的，所以是两条独立的标记而不是一条。
    """
    w = _child_axes_worker(tmp_path)
    try:
        sec = _props_of(w.override("ChildSecondary", [])["manifest"], "axes_1")
        for prop in ("xlim", "ylim", "xscale", "yscale", "invert_x", "invert_y", "aspect"):
            assert prop not in sec, f"次坐标轴不该出 {prop}"
        # 断言写成「有的话不能是那几个」而不是「必须有 visible」：
        # `SecondaryAxis` **不是 `Axes` 子类**（直接从 `_AxesBase` 派生），
        # `overrides._cls_key()` 现在对它回 None，所以它自身一个字段都出不来。
        # 那是另一处的一行修复（见本文件下面那条 xfail-style 说明用例）。
        # 这条用例在修好前后都成立——它钉的是「从的那几个字段永远不出现」。
        if sec:
            assert "visible" in sec, "字段回来了就该带上 visible"

        ins = _props_of(w.override("ChildInset", [])["manifest"], "axes_1")
        assert "xlim" in ins and "yscale" in ins, (
            "插图的数据范围是真能改的，不该跟着次坐标轴一起被关掉"
        )
        assert "visible" in ins, "插图是正经 Axes 子类，字段该齐"
    finally:
        pool.discard(w)


def test_secondary_axis_container_props_are_editable(tmp_path):
    """`SecondaryAxis` 自身的容器属性（visible / grid / spines）可编辑。

    这条曾经是反向的「已知缺口」断言：`SecondaryAxis` 直接从 `_AxesBase`
    派生、**不是 `Axes` 的子类**（实测 mro = [SecondaryAxis, _AxesBase,
    Artist]），于是 `overrides._cls_key()` 对它回 `None`，容器级字段一个都
    出不来——而它的轴标签与刻度是独立元素、照常可编辑，界面上就成了
    「这条轴的字能改、轴本身点了没反应」。`_cls_key` 放宽到 `_AxesBase`
    之后这条翻成了正向断言。

    **数据范围那组仍然不出**（`limits_slaved`），那是另一条边界：
    次坐标轴的 xlim/invert/aspect 由主轴的函数映射决定，设了会被 draw
    顶回去，见 test_secondary_axis_limits_are_not_offered。
    """
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildSecondary", [])["manifest"]
        props = _props_of(man, "axes_1")
        assert props, "次坐标轴自身一个可编辑字段都没有——_cls_key 那条回退了？"
        for want in ("visible", "grid_x", "spine_color"):
            assert want in props, f"{want} 不在次坐标轴的可编辑字段里：{props}"
        # 改得动 + 撤得回，才算真的支持
        r = w.override("ChildSecondary", [{"gid": "axes_1", "prop": "visible", "value": False}])
        assert not (r.get("warnings") or []), r["warnings"]
        back = w.override("ChildSecondary", [])
        assert not (back.get("warnings") or []), back["warnings"]
        assert _field_of(back["manifest"], "axes_1", "visible") is True
        # 子元素照旧是活的
        gids = [e["gid"] for e in back["manifest"]["elements"]]
        assert "axes_1.xlabel" in gids and "axes_1.xticks" in gids
    finally:
        pool.discard(w)


def test_existing_gid_numbering_is_untouched(tmp_path):
    """**存量文档的 axes 编号一个字节不能变。**

    子 axes 一律排在所有 `fig.axes` 之后，所以没有子 axes 的图（这里是
    2 个子图 + 一个 twinx）编号与改动前逐位相同。插在中间的话，「同一张图、
    同一个 gid」在升级前后会指向不同的 axes——那是数据级的错位。
    """
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildNone", [])["manifest"]
        axes_gids = [e["gid"] for e in man["elements"] if e["role"] == "axes"]
        assert axes_gids == ["axes_0", "axes_1", "axes_2"], axes_gids
        # twinx 的 twin 改的是**显示名**（宿主序号 + 轴侧，元素树里才分得清
        # 左右两条纵轴），gid 照旧是遍历序的 axes_2——标签不是身份。
        assert [_el_of(man, g)["label"] for g in axes_gids] == [
            "子图 1",
            "子图 2",
            "子图 2（右轴）",
        ], "没有子 axes 的图不该出现插图/次坐标轴标签；twin 轴按宿主序号 + 轴侧构词"
        for g in axes_gids:
            assert "position" in _props_of(man, g)
            assert _el_of(man, g)["resizable"] is True
    finally:
        pool.discard(w)


def test_twin_axes_get_side_labels(tmp_path):
    """twinx/twiny 的 twin 在元素树里必须**分得清是谁的哪一侧**。

    改造前它按遍历序叫「子图 4」——六宫格图上第 2 格的右轴叫「子图 7」，
    与宿主毫不相干，用户根本猜不到该点哪一条（用户实测材料 figure2 的
    axes_6 就是这么丢的）。现在按「宿主序号 + 轴侧」构词，轴侧读 twin
    自己的实况（`get_label_position`），同侧第二条带序号。

    亲缘判据与 follow_map 的「拖动时一起走」共用同一份
    （`overrides.coincident_shared_axes_pairs`，公开 API：共享 x/y +
    position 基本重合）——标着（右轴）的与跟着宿主走的必须是同一批。
    """
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildTwins", [])["manifest"]
        labels = {e["gid"]: e["label"] for e in man["elements"] if e["role"] == "axes"}
        assert labels == {
            "axes_0": "子图 1",
            "axes_1": "子图 1（上轴）",
            "axes_2": "子图 1（右轴）",
            "axes_3": "子图 1（右轴 2）",
        }, labels
    finally:
        pool.discard(w)


def test_twin_hidden_axis_emits_no_phantom_ticks(tmp_path):
    """twinx 会把 twin 的 x 轴整个设成不可见（`ax2.xaxis.set_visible(False)`），
    但 `get_xticklabels()` 照样回一整排带文字的 Text——不过滤的话 manifest 里
    会多出一套与宿主逐像素重叠的幽灵 X 刻度：可点、可改、图上却什么都不变。
    「画没画」的判据只有 `drawn_tick_label_entries` 一份。
    """
    w = _child_axes_worker(tmp_path)
    try:
        man = w.override("ChildNone", [])["manifest"]
        gids = [e["gid"] for e in man["elements"]]
        assert "axes_2.yticks" in gids, "twin 自己的 Y 刻度组必须在"
        phantoms = [g for g in gids if g.startswith("axes_2.xtick")]
        assert not phantoms, f"twin 的隐形 x 轴登记出了幽灵刻度：{phantoms}"
    finally:
        pool.discard(w)


def test_secondary_axis_detection_still_works():
    """看护那条私有依赖：`matplotlib.axes._secondary_axes.SecondaryAxis`。

    它**不是公开名字**（3.8 上 `from matplotlib.axes import SecondaryAxis`
    可用、3.11 上不可用），所以走私有模块路径。matplotlib 升版把它挪走时
    这条会当场红，而不是安静地让次坐标轴多出一组会被顶回去的字段。
    """
    engine_dir = Path(__file__).resolve().parent.parent / "src" / "tavotto" / "engine"
    probe = (
        "import matplotlib; matplotlib.use('Agg');"
        "import sys; sys.path.insert(0, %r);"
        "import matplotlib.pyplot as plt, manifest as M;"
        "fig, ax = plt.subplots();"
        "s = ax.secondary_xaxis('top', functions=(lambda v: v, lambda v: v));"
        "ins = ax.inset_axes([0.1, 0.1, 0.2, 0.2]);"
        "print(M._is_secondary_axis(s), M._is_secondary_axis(ax),"
        " M._is_secondary_axis(ins))" % str(engine_dir)
    )
    out = subprocess.run(
        [WORKER_PY, "-c", probe],
        capture_output=True,
        text=True,
        timeout=180,
        encoding="utf-8",
        errors="replace",
    )
    assert out.returncode == 0, out.stderr[-800:]
    assert out.stdout.split() == ["True", "False", "False"], out.stdout


# ---------------------------------------------------------------------------
# 非有限几何：两条控制面必须一致
# ---------------------------------------------------------------------------
NONFINITE_LIB = '''\
import numpy as np
import matplotlib.pyplot as plt


def main():
    """`secondary_xaxis` 的函数映射在 v=0 处给出 inf。

    刻度标签的包围盒因此是 `[inf, nan, nan, nan]`——真实用户会写的图
    （波数 = 1000/波长 是光谱学的标准副轴）。
    """
    x = np.linspace(1.0, 10.0, 40)
    fig, ax = plt.subplots(figsize=(3.8, 2.6))
    ax.plot(x, 1.0 / x)
    ax.secondary_xaxis("top", functions=(lambda v: 1000.0 / v,
                                         lambda v: 1000.0 / v)).set_xlabel("wn")
    ax.set_title("Secondary")
    fig.savefig("NonFinite.pdf")
'''


def test_non_finite_geometry_never_reaches_the_protocol(tmp_path):
    """**NaN / Infinity 不是 JSON**，一个都不许进协议帧。

    Python 的 `json.dumps` 默认把它们当字面量写出去、`json.loads` 也照收，
    所以 Python 渲染池一路绿灯；workerd（Rust serde_json）按 RFC 8259
    严格拒收整帧，报「往协议管道里写了非 JSON 的内容」并重启会话。
    **同一份 manifest，两条控制面两个结果**——而报出来的症状是「协议错乱」，
    与真实原因（某个刻度标签的包围盒是 inf）毫不相干。

    CompatBench 的 `ax_secondary_x` 抓到的就是这条：`secondary_xaxis` 的
    `1000/v` 在 v=0 处给出 inf，而 ticklabel 分支的守卫是 `bb.width <= 0`
    ——**`nan <= 0` 为假**，NaN 大摇大摆地过去了。
    """
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "fig_nonfinite.py").write_text(NONFINITE_LIB, encoding="utf-8")
    w = pool.one_shot("fig_nonfinite.py", str(figs), "main")
    try:
        w.ensure_built()
        man = w.override("NonFinite", [])["manifest"]
    finally:
        pool.discard(w)

    assert man["elements"], "整张图都没进 manifest"
    bad = []
    for el in man["elements"]:
        for field in ("bbox", "anchor", "arrow_endpoints", "geometry"):
            for v in _numbers(el.get(field)):
                if not math.isfinite(v):
                    bad.append(f"{el['gid']}.{field}")
    assert not bad, f"这些元素的几何不是有限值，会毒死 workerd 那条控制面：{bad}"
    # 序列化成协议帧时也必须是合法 JSON（allow_nan=False 是 worker 那道底线）
    json.dumps(man, allow_nan=False)


def _numbers(v):
    if isinstance(v, dict):
        v = list(v.values())
    if isinstance(v, (list, tuple)):
        for item in v:
            yield from _numbers(item)
    elif isinstance(v, (int, float)) and not isinstance(v, bool):
        yield float(v)


# ---------------- 一次性 worker 的关停闭环（run 32937999297 的产品面）--------

REPLAY_LIFECYCLE_SCRIPT = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(2, 1.5))
    ax.plot([0, 1, 2], [2, 0, 1])
    ax.set_title("Lifecycle")
    fig.savefig("Lifecycle.pdf")
"""


def test_discarding_a_real_one_shot_worker_reaps_it_and_removes_its_exact_base(
    tmp_path, monkeypatch
):
    """真 worker：`discard()` 返回的**那一刻**，进程已退出、exact base 已消失。

    与 `tests/test_windows_regressions.py` 里那条确定性用例互补：那条用假
    Popen 把 Windows 的锁窗口钉死，这条用真子进程（真 matplotlib、真 out/、
    真 worker.log）证明关停闭环在真实时序下也成立。

    **只问 Python 控制面**：开发机上 `cargo build` 过之后 workerd 就在那儿，
    不强制选路的话这条用例会在不知不觉间换一条控制面跑，而 `proc` 这个断言
    对象只有 EngineWorker 才有。

    跑 3 轮：一次通过可能是运气，Windows 上那个窗口本来就是偶发的。
    """
    from tavotto.engine import workerd_client

    monkeypatch.setenv("TAVOTTO_WORKERD", "0")
    workerd_client.reset_client()
    monkeypatch.setattr(pool, "ENGINE_CACHE", tmp_path / "cache" / "engine")

    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig_lifecycle.py").write_text(REPLAY_LIFECYCLE_SCRIPT, encoding="utf-8")

    for round_no in range(3):
        w = pool.one_shot("fig_lifecycle.py", str(figs), "main")
        assert isinstance(w, pool.EngineWorker), (
            f"第 {round_no} 轮走到了 workerd 控制面，这条用例问的是 Python 池"
        )
        try:
            w.ensure_built()  # 子进程真的起来了、真的打开了输出与日志
        except BaseException:
            pool.discard(w)
            raise
        base, proc = w.base, w.proc
        assert base.is_dir(), base
        assert (base / "worker.log").is_file(), "日志句柄都没开，这一轮没测到东西"
        assert proc.poll() is None, "worker 还没关就已经退出了？"
        assert str(base) in pool._oneshot_bases

        pool.discard(w)

        assert proc.poll() is not None, (
            f"第 {round_no} 轮：discard() 返回了，子进程还没被 wait 回收"
        )
        assert not base.exists(), f"第 {round_no} 轮：exact base 没删掉：{base}"
        assert str(base) not in pool._oneshot_bases, (
            f"第 {round_no} 轮：base 删了却还占着 prune 豁免名额"
        )

    assert not list(pool.ENGINE_CACHE.glob("_replay-*")), "本用例自己建的 replay 目录一个都不该剩下"


# ============================ ADR 0046：EPS 与 TIFF ==========================
def test_export_eps_and_tiff_are_real_matplotlib_files(worker):
    """worker 的 `export` 对 eps / tiff 直接交给 `savefig`：EPS 是带 DSC 头、
    Type 42 字体的真 PostScript；TIFF 是 Deflate 压缩、带 dpi 标签的位图。"""
    import struct
    import zlib

    proc, _out, tmp = worker
    _rpc(proc, {"cmd": "build"})

    eps = tmp / "fig.eps"
    resp = _rpc(
        proc,
        {"cmd": "export", "stem": "TestFig_a", "patches": [], "path": str(eps), "format": "eps"},
    )
    assert Path(resp["path"]) == eps and eps.is_file()
    data = eps.read_bytes()
    assert data.startswith(b"%!PS-Adobe-3.0 EPSF-3.0"), data[:40]
    assert b"%%BoundingBox: 0 0 216 144" in data, "3 in × 2 in 的图 = 216 × 144 pt"
    assert b"/FontType 42" in data, "EPS 的文字要按 Type 42 嵌入（T-122 的 fonttype 纪律）"
    # matplotlib 的 PS 后端以 `showpage` 收尾（不写 %%EOF）；文字按 Type 42 字体的
    # 字形逐个 `glyphshow`，所以文件里没有字面的 "Original Title"
    assert data.rstrip().endswith(b"showpage"), data[-60:]
    assert b"glyphshow" in data, "文字该以嵌入字体的字形画出"

    tiff = tmp / "fig.tiff"
    _rpc(
        proc,
        {
            "cmd": "export",
            "stem": "TestFig_a",
            "patches": [],
            "path": str(tiff),
            "format": "tiff",
            "dpi": 200,
        },
    )
    raw = tiff.read_bytes()
    assert raw[:4] in (b"II*\x00", b"MM\x00*")
    # 独立解析第一个 IFD（不借 Pillow：本进程未必装了它）
    endian = "<" if raw[:2] == b"II" else ">"
    (ifd,) = struct.unpack(endian + "I", raw[4:8])
    (n,) = struct.unpack(endian + "H", raw[ifd : ifd + 2])
    tags = {}
    for i in range(n):
        base = ifd + 2 + 12 * i
        tag, typ, count, val = struct.unpack(endian + "HHII", raw[base : base + 12])
        if typ == 3 and count == 1:
            val = struct.unpack(endian + "HH", raw[base + 8 : base + 12])[0]
        elif typ == 5:
            num, den = struct.unpack(endian + "II", raw[val : val + 8])
            val = num / den
        elif typ == 4 and count > 1:  # 值区里的数组，取第一个元素
            val = struct.unpack(endian + "I", raw[val : val + 4])[0]
        tags[tag] = val
    assert tags[256] == 600 and tags[257] == 400, "3 in × 2 in @ 200 dpi"
    assert tags[259] == 8, "Deflate（无损），不是 Pillow 缺省的不压缩"
    assert tags[282] == 200 and tags[283] == 200 and tags[296] == 2, "dpi 标签"
    # 第一条 strip 真的能用 zlib 解开（压缩方式说的是真话）
    assert zlib.decompress(raw[tags[273] : tags[273] + tags[279]])


DOTTED_NAME_SCRIPT = """\
import matplotlib.pyplot as plt

def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1], [1, 0])
    ax.set_title(__name__)
    fig.savefig("DottedFig.pdf")
"""


@pytest.mark.parametrize("name", ["4-51.example_slope_20261101.py", "fig.v2.final.py"])
def test_build_dotted_script_filename(tmp_path, name):
    """文件名里带点号（`4-51.名称.py` / `fig.v2.final.py`）的脚本照常导入出图（TVD-6ZMX）。

    `importlib.import_module(stem)` 把点号当包分隔符，先去找名为 `4-51` 的包 → ModuleNotFoundError；
    这类名字 `python 脚本.py` 跑得好好的，入口函数形态（entry != "__main__"）也必须能跑。
    """
    figs = tmp_path / "figures"
    figs.mkdir()
    script = figs / name
    script.write_text(DOTTED_NAME_SCRIPT, encoding="utf-8")
    proc = _spawn(script, figs, tmp_path)
    try:
        resp = _rpc(proc, {"cmd": "build"})
        assert "DottedFig" in resp["stems"]
        man = json.loads(preview_file(tmp_path / "out", "DottedFig", ".json").read_text("utf-8"))
        titles = [
            f["value"]
            for el in man["elements"]
            for f in el.get("editable", [])
            if f["prop"] == "text"
        ]
        assert Path(name).stem in titles  # `__name__` 与无点号的入口脚本同一口径：就是 stem
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


# ---------------- 隔离重放：脚本对写回目标的写不落到原件（Codex #1697 P1 ×2） ----------------
_SELF_WRITE_HEAD = """\
import os
import pathlib
import time
import matplotlib.pyplot as plt

HERE = pathlib.Path(__file__).parent

def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [1, 0, 2])
    ax.set_title("Original Title")
    fig.savefig("TestFig_a.pdf")  # 路径式保存：被拦截捕获，不落盘
"""

#: 文件对象式保存直通真写；句柄指向项目里的写回目标——每次脚本执行（含一次性重放）都会重写它
SAVE_VIA_HANDLE = """\
    with open(HERE / "TestFig_a.png", "wb") as handle:
        fig.savefig(handle, format="png")
"""
SAVE_VIA_OS_REPLACE = """\
    part = HERE / "TestFig_a.png.part"
    with open(part, "wb") as handle:
        fig.savefig(handle, format="png")
    os.replace(part, HERE / "TestFig_a.png")
"""
SAVE_VIA_OS_OPEN = """\
    fd = os.open(str(HERE / "TestFig_a.png"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
    with os.fdopen(fd, "wb") as handle:
        fig.savefig(handle, format="png")
"""
SAVE_VIA_PATH_WRITE = """\
    import io
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    (HERE / "TestFig_a.png").write_bytes(buf.getvalue())
"""
OLD_PNG = b"\x89PNG\r\n\x1a\nOLD"


def _install_script(figs: Path, save_body: str, tail: str = "") -> None:
    (figs / "fig_test.py").write_text(_SELF_WRITE_HEAD + save_body + tail, encoding="utf-8")
    (figs / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "fig_test.py": {
                        "entry": "main",
                        "cost": "light",
                        "notes": "",
                        "stems": ["TestFig_a"],
                    }
                },
            }
        ),
        encoding="utf-8",
    )


def _run_self_writing_write_back(client, figs: Path, on_rendered=None):
    base = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": []})
    assert base.status_code == 200, base.get_json()
    if on_rendered is not None:
        on_rendered()  # 热态 build 自己已经跑过一遍脚本（它不隔离）；重放前的原件以此刻为准
    return client.post(
        "/api/engine/update_source",
        json={
            "id": "TestFig_a.pdf",
            "patches": [],
            "expected_mtime": int((figs / "TestFig_a.pdf").stat().st_mtime),
        },
    )


def _snapshot_png_after_replay(monkeypatch, png: Path) -> list[bytes]:
    """重放（一次性 worker）导出完成时原 PNG 的字节：此刻重放脚本早已跑完，替换也还没开始。"""
    seen: list[bytes] = []

    def wrap(real_export):
        def export(self, stem, patches, path, fmt="pdf", dpi=600):
            r = real_export(self, stem, patches, path, fmt=fmt, dpi=dpi)
            if fmt == "pdf":
                seen.append(png.read_bytes())
            return r

        return export

    for cls in (pool.EngineWorker, pool.WorkerdWorker):
        monkeypatch.setattr(cls, "export", wrap(cls.export))
    return seen


@pytest.mark.parametrize(
    "save_body",
    [SAVE_VIA_HANDLE, SAVE_VIA_OS_REPLACE, SAVE_VIA_OS_OPEN, SAVE_VIA_PATH_WRITE],
    ids=["file_handle", "os_replace", "os_open", "path_write_bytes"],
)
def test_replay_writes_to_a_target_are_isolated_from_the_original(
    write_back, monkeypatch, save_body
):
    """脚本无论经文件句柄 / os.replace / os.open / Path.write_bytes 写项目里的写回目标：
    无外部改动时写回 200；重放结束（替换之前）原 PNG 逐字节没变；最终内容是写回结果。"""
    _m, client, figs = write_back
    _install_script(figs, save_body)
    png = figs / "TestFig_a.png"
    png.write_bytes(OLD_PNG)
    seen = _snapshot_png_after_replay(monkeypatch, png)
    before: list[bytes] = []
    resp = _run_self_writing_write_back(
        client, figs, on_rendered=lambda: before.append(png.read_bytes())
    )
    assert resp.status_code == 200, resp.get_json()
    assert sorted(resp.get_json()["updated"]) == ["TestFig_a.pdf", "TestFig_a.png"]
    assert before and before[0].startswith(b"\x89PNG")
    assert seen == before, "重放期间原件被脚本改写了"
    assert png.read_bytes().startswith(b"\x89PNG")
    assert [p.name for p in figs.iterdir() if ".tavotto" in p.name or p.suffix == ".tmp"] == []


def test_external_swap_after_the_script_wrote_the_target_still_409s(write_back):
    """Codex #1697 P1（rebase 方案的洞）：脚本写完该目标之后、重放返回之前外部换了原件。
    基线始终是 prepare 时的指纹，所以 409 source_changed，原件保持外部那一版，无 tmp 残留。"""
    import threading

    _m, client, figs = write_back
    marker = figs.parent / "script-wrote-target.flag"
    go = figs.parent / "go.flag"
    tail = (
        f"    pathlib.Path({str(marker)!r}).write_text('x')\n"
        f"    for _ in range(300):\n"
        f"        if pathlib.Path({str(go)!r}).exists():\n"
        f"            break\n"
        f"        time.sleep(0.05)\n"
    )
    _install_script(figs, SAVE_VIA_HANDLE, tail)
    png = figs / "TestFig_a.png"
    png.write_bytes(OLD_PNG)
    external = b"EXTERNAL-NEW-PNG"

    # 热态 build（render）：先放行 go，让它不卡；重放时 go 被清掉，swapper 在脚本写完目标后换原件再放行
    go.write_text("go")
    base = client.post("/api/engine/render", json={"id": "TestFig_a.pdf", "patches": []})
    assert base.status_code == 200, base.get_json()
    go.unlink()
    marker.unlink(missing_ok=True)
    mtime = int((figs / "TestFig_a.pdf").stat().st_mtime)
    png_mtime_before = png.stat().st_mtime_ns

    def swap_during_replay():
        for _ in range(600):
            if marker.exists():
                break
            time.sleep(0.05)
        else:
            return
        st = png.stat()
        png.write_bytes(external)
        os.utime(png, ns=(st.st_atime_ns, png_mtime_before + 5_000_000_000))
        go.write_text("go")

    t = threading.Thread(target=swap_during_replay, daemon=True)
    t.start()
    resp = client.post(
        "/api/engine/update_source",
        json={"id": "TestFig_a.pdf", "patches": [], "expected_mtime": mtime},
    )
    t.join(timeout=30)
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "source_changed"
    assert png.read_bytes() == external
    assert [p.name for p in figs.iterdir() if ".tavotto" in p.name or p.suffix == ".tmp"] == []


def test_external_swap_of_an_untouched_target_still_409s_when_the_replay_self_writes(
    write_back, monkeypatch
):
    """脚本不碰的那份（PDF）被外部换了仍然 409、零改动。"""
    _m, client, figs = write_back
    _install_script(figs, SAVE_VIA_HANDLE)
    png = figs / "TestFig_a.png"
    png.write_bytes(OLD_PNG)
    pdf_path = figs / "TestFig_a.pdf"
    swapped: list[bool] = []

    def swap_after_pdf_export(real_export):
        def export(self, stem, patches, path, fmt="pdf", dpi=600):
            r = real_export(self, stem, patches, path, fmt=fmt, dpi=dpi)
            if fmt == "pdf" and not swapped:
                swapped.append(True)
                st = pdf_path.stat()
                pdf_path.write_bytes(b"EXTERNAL")
                os.utime(pdf_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            return r

        return export

    for cls in (pool.EngineWorker, pool.WorkerdWorker):
        monkeypatch.setattr(cls, "export", swap_after_pdf_export(cls.export))
    resp = _run_self_writing_write_back(client, figs)
    assert swapped, "重放的导出没被走到"
    assert resp.status_code == 409, resp.get_json()
    assert resp.get_json()["code"] == "source_changed"
    assert pdf_path.read_bytes() == b"EXTERNAL"


@pytest.mark.parametrize(
    "bundled, args",
    [(True, ["--wait-argv"]), (False, ["--wait-argv"]), (True, ["--script", "test.py"])],
)
def test_startup_import_order_is_limited_to_bundled_mac_handoff(tmp_path, bundled, args):
    """Stop the actual worker at its first request for either native dependency."""
    import sys

    from tavotto.engine import runtime

    probe = """
import runpy, sys
class Observe:
    def find_spec(self, fullname, path, target=None):
        if fullname in ("PIL.Image", "matplotlib"):
            print(fullname)
            raise SystemExit(0)

sys.meta_path.insert(0, Observe())
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
raise RuntimeError("worker never requested either dependency")
"""
    flags = runtime.worker_args(bundled=bundled)
    proc = subprocess.run(
        [WORKER_PY, *flags, "-c", probe, str(pool.WORKER_PY), *args],
        cwd=tmp_path,
        capture_output=True,
        check=True,
        timeout=60,
    )
    preload = sys.platform == "darwin" and bundled and args == ["--wait-argv"]
    assert proc.stdout.strip() == (b"PIL.Image" if preload else b"matplotlib")


def test_startup_argv_keeps_following_ping_and_defers_build_to_request(tmp_path):
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "paper_style.py").write_text(PAPER_STYLE_STUB, encoding="utf-8")
    script = figs / "测试 1.py"
    script.write_text(FIG_SCRIPT, encoding="utf-8")
    log = tmp_path / "worker 日志.log"
    out = tmp_path / "out"
    proc = subprocess.Popen(
        [WORKER_PY, "-B", str(pool.WORKER_PY), "--wait-argv"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    proc.stderr_drain = StderrDrain(proc)
    try:
        argv = [
            "--script",
            str(script),
            "--figures-dir",
            str(figs),
            "--out-dir",
            str(out),
            "--sandbox",
            str(tmp_path / "sandbox"),
        ]
        # Buffer an activation and ping back to back, as in the supervisor.
        proc.stdin.write(
            json.dumps({"argv": argv, "log_path": str(log)}, ensure_ascii=False) + "\n"
        )
        assert _rpc(proc, {"cmd": "ping"})["ok"]
        assert log.exists() and not list(out.glob("**/*.json"))
        assert "TestFig_a" in _rpc(proc, {"cmd": "build"})["stems"]
        assert preview_file(out, "TestFig_a", ".svg").exists()
        assert not list(figs.rglob("*.pyc"))
        assert not list(figs.glob("*.pdf"))
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


@pytest.mark.parametrize(
    "header",
    [b"", b'{"argv":["--task","chart"]}\n', b" " * 1_048_576 + b"\n"],
    ids=["eof", "task", "too-long"],
)
def test_startup_argv_rejects_eof_invalid_or_overlong_input(header, tmp_path):
    proc = subprocess.run(
        [WORKER_PY, "-B", str(pool.WORKER_PY), "--wait-argv"],
        input=header,
        capture_output=True,
        timeout=120,
        cwd=tmp_path,
        check=False,
    )
    assert proc.returncode == 2 and not proc.stdout
