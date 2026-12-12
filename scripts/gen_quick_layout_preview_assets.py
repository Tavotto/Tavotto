"""「一键排版」预览动画（ADR 0199 修订「示意预览」）用的示例科研图：matplotlib 生成、作为静态资源随前端打包，
用户机器上不跑任何脚本。

**排好版不是手调的，是我们自己的一键排版求解器真排出来的**（2026-12-10 维护者定）：
  1. 乱放版：四张「出自不同脚本」的图，真实会出现的那几种乱——图幅不一、字体与字号不一、绘图框位置与宽高各不相同、
     间距不均、有一点叠压或贴边；全部水平放正（真实用户的图不会是歪的）。
  2. 按宿主一键排版的流程（ADR 0199 §四–§六）问求解器两轮：第 1 轮定网格与图幅，随后按规范统一字号重渲并**量出**装饰
     （刻度标签、轴标题、色条占的位置），第 2 轮出每个坐标轴的 `axes.position`。请求只含数字与结构，与线上请求同口径。
  3. 照求解器给的图幅与 `axes.position` 重渲排好版。结果逐字落在 `plan.json`（请求 + 求解器原始回复）里。
求解器是闭源的高级版组件，所以「重新求解」需要本机有它的源码：`TAVOTTO_PRO_DIR=<tavotto-pro 检出目录>`；
没有也能重渲：`--replay` 直接读 `plan.json`（求解器当时的原始回复），资源一样。

输出 `web/src/components/hints/quickLayoutPreview/`：`<id>-messy.svg` / `<id>-tidy.svg`、`plan.json`、`manifest.json`
（单位 mm；前端 `lib/quickLayoutDemo.ts` 读它取摆放，所以这里是几何的唯一出处）。
SVG 里的文字转成路径：浏览器里不依赖本机字体，浅 / 深色都画在白纸上。数据是固定种子的合成数据。

用法（同一 matplotlib 版本下结果逐字节一致，不同版本字形路径可能有细微差别，不进 CI 比对）：
  TAVOTTO_PRO_DIR=/path/to/tavotto-pro python scripts/gen_quick_layout_preview_assets.py   # 重新求解并写资源
  python scripts/gen_quick_layout_preview_assets.py --replay   # 用 plan.json 重渲
  python scripts/gen_quick_layout_preview_assets.py --check    # 只核对：--replay 的结果与资源一致就退出 0
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

OUT = (
    Path(__file__).resolve().parent.parent
    / "web"
    / "src"
    / "components"
    / "hints"
    / "quickLayoutPreview"
)
MM = 25.4

BLUE, ORANGE, GREEN, RED = "#2f6db5", "#d9603b", "#3a8f6b", "#b2403a"
INK = "#1b1b18"
LABEL_PT = 8.0  # 序号 (a)(b)… 的字号
PAGE = {"w": 190.0, "h": 124.0, "margin": 4.0}
TARGET = {"width_mm": 174.0, "gap_mm": 6.0, "padding_mm": 2.0}
SPEC_PT = {"label": 7.0, "tick": 6.5, "legend": 6.5}  # 排好版统一的字号（按规范修）


def _style(font: str, label: float, tick: float, legend: float) -> None:
    plt.rcParams.update(
        {
            "font.family": font,
            "font.size": label,
            "axes.labelsize": label,
            "xtick.labelsize": tick,
            "ytick.labelsize": tick,
            "legend.fontsize": legend,
            "axes.edgecolor": INK,
            "axes.labelcolor": INK,
            "xtick.color": INK,
            "ytick.color": INK,
            "text.color": INK,
            "axes.linewidth": 0.6,
            "xtick.major.width": 0.5,
            "ytick.major.width": 0.5,
            "xtick.major.size": 2.2,
            "ytick.major.size": 2.2,
            "xtick.major.pad": 1.8,
            "ytick.major.pad": 1.8,
            "axes.labelpad": 2.0,
            "lines.linewidth": 1.1,
            "svg.fonttype": "path",
            "svg.hashsalt": "tavotto-quick-layout-preview",
            "figure.facecolor": "white",
            "savefig.facecolor": "white",
        }
    )


def _data():
    rng = np.random.default_rng(20261210)
    t = np.linspace(0, 60, 13)
    a1 = 100 * (1 - np.exp(-t / 14))
    a2 = 100 * (1 - np.exp(-t / 32))
    e1 = 2 + 3 * np.sin(t / 9) ** 2
    x = rng.uniform(0.5, 9.5, 34)
    y = 1.6 * x + 2 + rng.normal(0, 1.7, x.size)
    slope, icpt = np.polyfit(x, y, 1)
    heat = np.corrcoef(
        rng.normal(size=(5, 40)) + np.linspace(0, 1.2, 5)[:, None] * rng.normal(size=40)
    )
    n = heat.shape[0]
    sign = np.array(
        [[-1.0 if (i != j and (i + j) % 3 == 0) else 1.0 for j in range(n)] for i in range(n)]
    )
    heat = np.clip(heat * sign * 1.4 + (sign < 0) * -0.1, -1, 1)
    np.fill_diagonal(heat, 1.0)
    return dict(
        t=t, a1=a1, a2=a2, e1=e1, x=x, y=y, fit=(slope, icpt),
        cats=["Ctrl", "A", "B", "C"], b1=np.array([1.0, 2.4, 3.3, 2.1]), b2=np.array([1.1, 1.8, 2.5, 3.6]), heat=heat,
    )  # fmt: skip


D = _data()


def fig_a(ax, grid: bool = False):
    ax.fill_between(D["t"], D["a1"] - D["e1"], D["a1"] + D["e1"], color=BLUE, alpha=0.22, lw=0)
    ax.fill_between(D["t"], D["a2"] - D["e1"], D["a2"] + D["e1"], color=ORANGE, alpha=0.22, lw=0)
    ax.plot(D["t"], D["a1"], color=BLUE, label="Catalyst")
    ax.plot(D["t"], D["a2"], color=ORANGE, ls="--", label="Blank")
    ax.set_xlabel("Time (min)")
    ax.set_ylabel("Conversion (%)")
    ax.set_xlim(0, 60)
    ax.set_ylim(0, 110)
    ax.legend(frameon=False, loc="lower right", handlelength=1.6, borderpad=0.2, labelspacing=0.25)


def fig_b(ax, grid: bool = False):
    ax.scatter(D["x"], D["y"], s=7, color=GREEN, lw=0, alpha=0.85, label="Samples")
    xs = np.array([0.3, 9.7])
    ax.plot(xs, D["fit"][0] * xs + D["fit"][1], color=INK, lw=0.8, label="Fit")
    ax.set_xlabel("Load (kN)")
    ax.set_ylabel("Strain (%)")
    ax.set_xticks([0, 2, 4, 6, 8, 10])
    ax.set_ylim(-1, 24)
    ax.set_yticks([0, 5, 10, 15, 20])
    ax.legend(frameon=False, loc="upper left", handlelength=1.4, borderpad=0.2, labelspacing=0.25)


def fig_c(ax, grid: bool = False):
    x = np.arange(4)
    w = 0.36
    kw = {"lw": 0.6, "capsize": 1.2, "capthick": 0.6}
    ax.bar(x - w / 2, D["b1"], w, yerr=0.25, error_kw=kw, color=BLUE, label="2024")
    ax.bar(x + w / 2, D["b2"], w, yerr=0.3, error_kw=kw, color=ORANGE, label="2025")
    ax.set_xticks(x, D["cats"])
    ax.set_ylabel("Yield (g)")
    ax.set_ylim(0, 5.6)
    ax.legend(
        frameon=False, loc="upper left", ncol=2, handlelength=1.0, columnspacing=0.8, borderpad=0.2
    )


def fig_d(ax, grid: bool = False):
    im = ax.imshow(D["heat"], cmap="RdBu_r", vmin=-1, vmax=1, aspect="auto")
    n = D["heat"].shape[0]
    ax.set_xticks(range(n), [f"G{i + 1}" for i in range(n)])
    ax.set_yticks(range(n), [f"G{i + 1}" for i in range(n)])
    ax.set_xlabel("Gene")
    ax.set_ylabel("Gene")
    return im


FUNCS = {"a": fig_a, "b": fig_b, "c": fig_c, "d": fig_d}

# 乱放版：每张图出自「不同脚本」——图幅（mm）、字体、字号、绘图框（图幅分数 left, bottom, width, height）、画布上的位置（mm）
# 都不同；间距不均（有大有小）、有一点叠压或贴边；全部水平放正。
MESSY = {
    "a": dict(size=(80.0, 56.0), font="DejaVu Sans", pt=(8.5, 8.0, 7.5), axes=(0.17, 0.2, 0.78, 0.72), at=(4.0, 3.0), grid=True, box=True),
    "b": dict(size=(62.0, 62.0), font="DejaVu Serif", pt=(6.0, 5.5, 5.5), axes=(0.25, 0.17, 0.68, 0.74), at=(90.0, 0.0), grid=False, box=True),
    "c": dict(size=(92.0, 50.0), font="DejaVu Sans", pt=(7.0, 7.0, 6.5), axes=(0.10, 0.27, 0.87, 0.65), at=(5.0, 58.0), grid=False, box=False),
    "d": dict(size=(70.0, 60.0), font="DejaVu Serif", pt=(7.5, 7.0, 6.5), axes=(0.2, 0.2, 0.5, 0.69), at=(99.0, 60.0), grid=False, box=True, cbar=(0.04, 0.04)),
}  # fmt: skip
ORDER = ("a", "b", "c", "d")


def _render(fid, size_mm, font, pt, axes, cbar, messy_style):
    """渲一张图，回 (svg 文本, 量到的几何：主轴 / 色条 / 墨迹外框，都是图幅分数、y 向下)。"""
    _style(font, *pt)
    w, h = size_mm
    fig = plt.figure(figsize=(w / MM, h / MM), dpi=72)
    ax = fig.add_axes(axes)
    if messy_style and MESSY[fid].get("grid"):
        ax.grid(color="#d8d8d2", lw=0.4)
        ax.set_axisbelow(True)
    if messy_style and not MESSY[fid].get("box", True):
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    out = FUNCS[fid](ax)
    cax = None
    if fid == "d":
        if cbar and len(cbar) == 4:  # 求解器给的色条外框（y 向上）
            cax = fig.add_axes(cbar)
        else:  # 乱放版：贴在自己绘图框右边（间距、宽度各自的）
            gap, cw = cbar or (0.04, 0.04)
            left, b, aw, ah = axes
            cax = fig.add_axes([left + aw + gap, b, cw, ah])
        cb = fig.colorbar(out, cax=cax, ticks=[-1, 0, 1])
        cb.outline.set_linewidth(0.4)
        cb.ax.tick_params(length=1.6, width=0.4, pad=1.2, labelsize=pt[1])
    fig.canvas.draw()
    tb = fig.get_tightbbox(fig.canvas.get_renderer())

    def frac(box):  # (l, b, w, h) y 向上 → (x, y, w, h) y 向下
        return [round(box[0], 6), round(1 - box[1] - box[3], 6), round(box[2], 6), round(box[3], 6)]

    pos = ax.get_position()
    geo = {
        "axes": frac((pos.x0, pos.y0, pos.width, pos.height)),
        "ink": [
            round(max(0.0, tb.x0 / (w / MM)), 6),
            round(max(0.0, 1 - tb.y1 / (h / MM)), 6),
            round(min(1.0, tb.x1 / (w / MM)), 6),
            round(min(1.0, 1 - tb.y0 / (h / MM)), 6),
        ],
    }
    if cax is not None:
        cp = cax.get_position()
        geo["cbar"] = frac((cp.x0, cp.y0, cp.width, cp.height))
    buf = io.StringIO()
    fig.savefig(
        buf, format="svg", metadata={"Date": None, "Creator": "tavotto-quick-layout-preview"}
    )
    plt.close(fig)
    return buf.getvalue()[buf.getvalue().index("<svg") :], geo


def _y_up(box_down):
    x, y, w, h = box_down
    return (x, 1 - y - h, w, h)


def _panel_payload(ref, size, geo, at):
    elements = [{"ref": "e1", "role": "axes", "main": True, "bbox": geo["axes"]}]
    if "cbar" in geo:
        elements.append({"ref": "e2", "role": "colorbar", "main": False, "bbox": geo["cbar"]})
    return {
        "ref": ref, "kind": "figure", "box": [at[0], at[1], size[0], size[1]], "size_mm": list(size),
        "size_limits_mm": [[30.0, 25.0], [200.0, 160.0]], "aspect_locked": False, "equal_aspect": False,
        "ink_bbox": geo["ink"], "elements": elements,
    }  # fmt: skip


def solve():
    """走一遍宿主的两轮流程，回 plan（请求 + 求解器原始回复）。需要 TAVOTTO_PRO_DIR。"""
    pro = os.environ.get("TAVOTTO_PRO_DIR")
    if not pro or not (Path(pro) / "tavotto_pro" / "quicklayout.py").exists():
        sys.exit(
            "重新求解需要高级版组件源码：TAVOTTO_PRO_DIR=<tavotto-pro 检出目录>（或用 --replay 读 plan.json）"
        )
    sys.path.insert(0, pro)
    from tavotto_pro import quicklayout  # noqa: E402

    messy_geo, panels1 = {}, []
    for i, fid in enumerate(ORDER):
        m = MESSY[fid]
        _svg, geo = _render(fid, m["size"], m["font"], m["pt"], m["axes"], m.get("cbar"), True)
        messy_geo[fid] = geo
        panels1.append(_panel_payload(f"p{i + 1}", m["size"], geo, m["at"]))
    req1 = {
        "round": 1,
        "page": PAGE,
        "target": TARGET,
        "label": {"pt": LABEL_PT},
        "panels": panels1,
    }
    res1 = quicklayout.plan(req1)
    sizes = {o["ref"]: (o["w"], o["h"]) for o in res1["ops"] if o["op"] == "figure.size"}
    # 宿主接着按规范修：同一套字体与字号，按求解器给的图幅重渲，再量一遍装饰
    panels2 = []
    for i, fid in enumerate(ORDER):
        ref = f"p{i + 1}"
        size = sizes[ref]
        m = MESSY[fid]
        cb = m.get("cbar")
        _svg, geo = _render(fid, size, "DejaVu Sans", tuple(SPEC_PT.values()), m["axes"], cb, False)
        panels2.append(_panel_payload(ref, size, geo, m["at"]))
    req2 = {
        "round": 2,
        "page": PAGE,
        "target": TARGET,
        "label": {"pt": LABEL_PT},
        "panels": panels2,
    }
    res2 = quicklayout.plan(req2)
    return {
        "version": 1,
        "rounds": [{"request": req1, "result": res1}, {"request": req2, "result": res2}],
    }


def build(plan: dict) -> dict[str, str]:
    res2 = plan["rounds"][1]["result"]
    ops = {}
    for o in res2["ops"]:
        ops.setdefault(o["ref"], []).append(o)
    files: dict[str, str] = {}
    figures = []
    tidy_boxes = []
    for i, fid in enumerate(ORDER):
        ref = f"p{i + 1}"
        place = next(o for o in ops[ref] if o["op"] == "panel.place")
        label = next(o for o in ops[ref] if o["op"] == "label.place")
        axes_op = {o["element_ref"]: o for o in ops[ref] if o["op"] == "axes.position"}
        size = (place["w"], place["h"])

        def box(o):
            return (o["x"], 1 - o["y"] - o["h"], o["w"], o["h"])  # y 向下 → y 向上

        e1 = axes_op["e1"]
        cbar = box(axes_op["e2"]) if "e2" in axes_op else None
        svg_t, geo_t = _render(
            fid, size, "DejaVu Sans", tuple(SPEC_PT.values()), box(e1), cbar, False
        )
        m = MESSY[fid]
        svg_m, geo_m = _render(fid, m["size"], m["font"], m["pt"], m["axes"], m.get("cbar"), True)
        files[f"{fid}-messy.svg"] = svg_m
        files[f"{fid}-tidy.svg"] = svg_t
        figures.append(
            {
                "id": fid,
                "messy": {"file": f"{fid}-messy.svg", "x": m["at"][0], "y": m["at"][1], "w": m["size"][0], "h": m["size"][1], "axes": geo_m["axes"]},
                "tidy": {"file": f"{fid}-tidy.svg", "x": place["x"], "y": place["y"], "w": place["w"], "h": place["h"], "axes": geo_t["axes"], "label": [label["x"], label["y"]]},
            }
        )  # fmt: skip
        tidy_boxes.append((place["x"], place["y"], place["w"], place["h"]))
    tw = max(b[0] + b[2] for b in tidy_boxes) + TARGET["padding_mm"]
    th = max(b[1] + b[3] for b in tidy_boxes) + TARGET["padding_mm"]
    manifest = {
        "version": 1,
        "label_pt": LABEL_PT,
        "messy_canvas": [PAGE["w"], PAGE["h"]],
        "tidy_page": [round(tw, 4), round(th, 4)],
        "grid": res2.get("grid"),
        "figures": figures,
    }
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    files["plan.json"] = json.dumps(plan, ensure_ascii=False, indent=1) + "\n"
    return files


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):  # 中文输出在 Windows 控制台不乱码
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    replay = "--replay" in argv or "--check" in argv
    plan = json.loads((OUT / "plan.json").read_text(encoding="utf-8")) if replay else solve()
    files = build(plan)
    if "--check" in argv:
        bad = [
            n
            for n, c in files.items()
            if not (OUT / n).exists() or (OUT / n).read_text(encoding="utf-8") != c
        ]
        if bad:
            print("资源与重新生成的不一致：", ", ".join(bad), file=sys.stderr)
            return 1
        print("一键排版预览资源与生成脚本一致")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    total = 0
    for n, c in files.items():
        (OUT / n).write_text(c, encoding="utf-8")
        total += len(c.encode("utf-8"))
        print(f"{n}: {len(c.encode('utf-8'))} B")
    print(f"合计 {total} B")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
