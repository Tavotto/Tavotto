"""「一键排版」预览动画（ADR 0199 修订「示意预览」）用的示例科研图：matplotlib 生成、作为静态资源随前端打包，
用户机器上不跑任何脚本。

每张图出两版，忠实对应 Pro 一键排版真正会做的事：
  messy  乱放版：四张图「出自不同脚本」——图幅各不相同、字体 / 字号各不相同、绘图框（坐标轴框）在图幅里的位置各不相同
  tidy   排好版：统一图幅、统一字号 / 字体、统一的 axes.position（同行绘图框下边、同列左边自然对齐）、色条让在右侧留白里
输出 `web/src/components/hints/quickLayoutPreview/`：`<id>-messy.svg` / `<id>-tidy.svg` 与 `manifest.json`
（前端 `lib/layoutSketchScene.ts` 读 manifest 取尺寸与绘图框位置，所以这里是几何的唯一出处）。

SVG 里的文字一律转成路径（`svg.fonttype = path`）：浏览器里不依赖本机字体，浅 / 深色都画在白纸上。
数据是固定种子的合成数据，不含任何真实数据。

用法（可重跑；同一 matplotlib 版本下结果逐字节一致，不同版本字形路径可能有细微差别，不进 CI 比对）：
  python scripts/gen_quick_layout_preview_assets.py          # 写资源
  python scripts/gen_quick_layout_preview_assets.py --check  # 只核对：资源与重新生成的一致就退出 0
"""

from __future__ import annotations

import io
import json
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
PX = 72.0  # 1 个设计像素 = 1 pt：字号（pt）≈ 舞台里的屏幕像素

# 排好版：统一图幅（设计 px）、统一字号、统一的绘图框位置（图幅分数 left, bottom, width, height）。
# 右侧留白（1 - 0.17 - 0.66 = 0.17）给热图的色条，其它图空着——绘图框仍一致。
TIDY_CELL = (130.0, 69.0)
TIDY_FONT = 6.0
TIDY_AXES = (0.17, 0.25, 0.66, 0.62)

BLUE, ORANGE, GREEN, GREY, RED = "#2f6db5", "#d9603b", "#3a8f6b", "#8a8a85", "#b2403a"
INK = "#1b1b18"


def _base(font: str, size: float) -> None:
    plt.rcParams.update(
        {
            "font.family": font,
            "font.size": size,
            "axes.labelsize": size,
            "xtick.labelsize": size * 0.92,
            "ytick.labelsize": size * 0.92,
            "legend.fontsize": size * 0.88,
            "axes.titlesize": size,
            "axes.edgecolor": INK,
            "axes.labelcolor": INK,
            "xtick.color": INK,
            "ytick.color": INK,
            "text.color": INK,
            "axes.linewidth": 0.6,
            "xtick.major.width": 0.5,
            "ytick.major.width": 0.5,
            "xtick.major.size": 2.0,
            "ytick.major.size": 2.0,
            "xtick.major.pad": 1.5,
            "ytick.major.pad": 1.5,
            "axes.labelpad": 1.5,
            "lines.linewidth": 1.0,
            "svg.fonttype": "path",
            "svg.hashsalt": "tavotto-quick-layout-preview",
            "figure.facecolor": "white",
            "savefig.facecolor": "white",
        }
    )


# ---------------------------------------------------------------- 四张图的内容（两版共用同一份数据）


def _data():
    rng = np.random.default_rng(20261210)
    t = np.linspace(0, 60, 13)
    a1 = 100 * (1 - np.exp(-t / 14))
    a2 = 100 * (1 - np.exp(-t / 32))
    e1 = 2 + 3 * np.sin(t / 9) ** 2
    x = rng.uniform(0.5, 9.5, 34)
    y = 1.6 * x + 2 + rng.normal(0, 1.7, x.size)
    slope, icpt = np.polyfit(x, y, 1)
    cats = ["Ctrl", "A", "B", "C"]
    b1 = np.array([1.0, 2.4, 3.3, 2.1])
    b2 = np.array([1.1, 1.8, 2.5, 3.6])
    heat = np.corrcoef(
        rng.normal(size=(5, 40)) + np.linspace(0, 1.2, 5)[:, None] * rng.normal(size=40)
    )
    # 相关矩阵带正负：用发散色板，色条的对称范围才名副其实
    n = heat.shape[0]
    sign = np.array(
        [[-1.0 if (i != j and (i + j) % 3 == 0) else 1.0 for j in range(n)] for i in range(n)]
    )
    heat = np.clip(heat * sign * 1.4 + (sign < 0) * -0.1, -1, 1)
    np.fill_diagonal(heat, 1.0)
    return dict(
        t=t, a1=a1, a2=a2, e1=e1, x=x, y=y, fit=(slope, icpt), cats=cats, b1=b1, b2=b2, heat=heat
    )


D = _data()


def fig_a(ax, small: bool):
    ax.fill_between(D["t"], D["a1"] - D["e1"], D["a1"] + D["e1"], color=BLUE, alpha=0.22, lw=0)
    ax.fill_between(D["t"], D["a2"] - D["e1"], D["a2"] + D["e1"], color=ORANGE, alpha=0.22, lw=0)
    ax.plot(D["t"], D["a1"], color=BLUE, label="Catalyst")
    ax.plot(D["t"], D["a2"], color=ORANGE, ls="--", label="Blank")
    ax.set_xlabel("Time (min)")
    ax.set_ylabel("Conversion (%)")
    ax.set_xlim(0, 60)
    ax.set_ylim(0, 110)
    ax.legend(frameon=False, loc="lower right", handlelength=1.6, borderpad=0.2, labelspacing=0.25)


def fig_b(ax, small: bool):
    ax.scatter(D["x"], D["y"], s=5 if small else 7, color=GREEN, lw=0, alpha=0.85, label="Samples")
    xs = np.array([0.3, 9.7])
    ax.plot(xs, D["fit"][0] * xs + D["fit"][1], color=INK, lw=0.8, label="Fit")
    ax.set_xlabel("Load (kN)")
    ax.set_xticks([0, 2, 4, 6, 8, 10])
    ax.set_ylim(-1, 22)
    ax.set_yticks([0, 5, 10, 15, 20])
    ax.set_ylabel("Strain (%)")
    ax.legend(frameon=False, loc="upper left", handlelength=1.4, borderpad=0.2, labelspacing=0.25)


def fig_c(ax, small: bool):
    x = np.arange(len(D["cats"]))
    w = 0.36
    ax.bar(
        x - w / 2,
        D["b1"],
        w,
        yerr=0.25,
        error_kw={"lw": 0.6, "capsize": 1.2, "capthick": 0.6},
        color=BLUE,
        label="2024",
    )
    ax.bar(
        x + w / 2,
        D["b2"],
        w,
        yerr=0.3,
        error_kw={"lw": 0.6, "capsize": 1.2, "capthick": 0.6},
        color=ORANGE,
        label="2025",
    )
    ax.set_xticks(x, D["cats"])
    ax.set_ylabel("Yield (g)")
    ax.set_ylim(0, 5.2)
    ax.legend(
        frameon=False, loc="upper left", ncol=2, handlelength=1.0, columnspacing=0.8, borderpad=0.2
    )


def fig_d(ax, small: bool):
    return ax.imshow(D["heat"], cmap="RdBu_r", vmin=-1, vmax=1, aspect="auto")


def _heat_axes(ax):
    n = D["heat"].shape[0]
    ax.set_xticks(range(n), [f"G{i + 1}" for i in range(n)])
    ax.set_yticks(range(n), [f"G{i + 1}" for i in range(n)])


# ---------------------------------------------------------------- 乱放版：各自的图幅 / 字体 / 字号 / 绘图框位置

MESSY = {
    # id: (宽, 高 设计 px, 字体, 字号, 绘图框 [l, b, w, h]（图幅分数）, 花样)
    "a": dict(
        size=(118.0, 84.0), font="DejaVu Sans", pt=6.9, axes=(0.25, 0.25, 0.69, 0.66), grid=True
    ),
    "b": dict(
        size=(96.0, 96.0), font="DejaVu Serif", pt=5.2, axes=(0.28, 0.2, 0.66, 0.66), box=True
    ),
    "c": dict(
        size=(150.0, 78.0), font="DejaVu Sans", pt=6.8, axes=(0.12, 0.3, 0.8, 0.58), grid=False
    ),
    "d": dict(
        size=(100.0, 84.0), font="DejaVu Serif", pt=6.0, axes=(0.24, 0.26, 0.5, 0.62), cbar=True
    ),
}
FUNCS = {"a": fig_a, "b": fig_b, "c": fig_c, "d": fig_d}


def _render(fid: str, version: str) -> tuple[str, dict]:
    tidy = version == "tidy"
    if tidy:
        w, h = TIDY_CELL
        font, pt, axes = "DejaVu Sans", TIDY_FONT, TIDY_AXES
    else:
        m = MESSY[fid]
        (w, h), font, pt, axes = m["size"], m["font"], m["pt"], m["axes"]
    _base(font, pt)
    fig = plt.figure(figsize=(w / PX, h / PX), dpi=PX)
    ax = fig.add_axes(axes)
    if not tidy and MESSY[fid].get("grid"):
        ax.grid(color="#d8d8d2", lw=0.4)
        ax.set_axisbelow(True)
    if not tidy and fid in ("a", "c"):
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    out = FUNCS[fid](ax, small=not tidy)
    if fid == "d":
        _heat_axes(ax)
        ax.set_xlabel("Gene")
        ax.set_ylabel("Gene")
        # 色条：乱放版贴在自己绘图框右边（各有各的位置）；排好版让在右侧统一的留白里
        left, b, aw, ah = axes
        cax = fig.add_axes([left + aw + (0.06 if tidy else 0.05), b, 0.035 if tidy else 0.05, ah])
        cb = fig.colorbar(out, cax=cax, ticks=[-1, 0, 1])
        cb.outline.set_linewidth(0.4)
        cb.ax.tick_params(length=1.5, width=0.4, pad=1)
    buf = io.StringIO()
    fig.savefig(
        buf, format="svg", metadata={"Date": None, "Creator": "tavotto-quick-layout-preview"}
    )
    plt.close(fig)
    return buf.getvalue(), {"w": w, "h": h, "axes": list(axes)}


def build() -> dict[str, str]:
    files: dict[str, str] = {}
    manifest: dict = {
        "version": 1,
        "tidy": {"cell": list(TIDY_CELL), "font": TIDY_FONT, "axes": list(TIDY_AXES)},
        "figures": [],
    }
    for fid in ("a", "b", "c", "d"):
        entry: dict = {"id": fid}
        for version in ("messy", "tidy"):
            svg, geo = _render(fid, version)
            # 去掉每张 SVG 里不影响显示、体积不小的头部（XML 声明 / 注释 / DOCTYPE）
            body = svg[svg.index("<svg") :]
            files[f"{fid}-{version}.svg"] = body
            entry[version] = {"file": f"{fid}-{version}.svg", **geo}
        manifest["figures"].append(entry)
    files["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    return files


def main(argv: list[str]) -> int:
    files = build()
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
