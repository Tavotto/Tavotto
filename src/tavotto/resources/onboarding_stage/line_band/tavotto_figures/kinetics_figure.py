"""由 Tavotto 根据数据生成的图（data_to_figure v2：变化趋势）。之后就是一份普通的绘图脚本，可以随意修改。

读表、汇总、布局的函数在同目录的 tavotto_plot_8255cb1b.py 里（Tavotto 生成，别改它；它不含数据）。"""
# tavotto-source: {"data": "../kinetics.csv", "generator": "data_to_figure/v2", "recipe": {"coord": "cartesian", "facet": null, "family": "trend", "group": "group", "layers": [{"mark": "line", "role": "main", "summary": "mean_sd"}, {"mark": "band", "role": "overlay", "summary": "mean_sd"}, {"mark": "points", "role": "overlay", "summary": "none"}], "order": "as_given", "paired": false, "scale": "linear", "sheet": null, "table": "kinetics.csv", "unit": null, "x": "time_min", "y": ["conversion"]}, "sha256": "74692db1a93c85d2f0c88849a309e5915acb7ec4fa1c9d9985e53ea5f262d236"}
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch

import tavotto_plot_8255cb1b as tp

DATA = Path(__file__).resolve().parent / '../kinetics.csv'
X = 'time_min'
YS = ['conversion']
GROUP = 'group'
FACET = None
UNIT = None
X_IS_DATE = False
XLABEL = 'time (min)'
YLABEL = 'conversion'
YLABELS = ['conversion']
PALETTE = ['#0072B2', '#D55E00', '#009E73', '#E69F00', '#56B4E9', '#CC79A7', '#000000', '#7F7F7F']
LINESTYLES = ['-', '--', ':']


def main():
    header, rows = tp.read_delimited(DATA, ',')
    d = tp.trend_data(header, rows, X, YS, GROUP, FACET, UNIT, X_IS_DATE)
    groups, panels = d['groups'], d['panels']
    fonts = tp.pick_fonts(['Times New Roman', 'TimesNewRoman', 'TimesNewRomanPSMT', 'Times', 'Nimbus Roman', 'Liberation Serif', 'Tinos', 'STIXGeneral', 'serif'], ['方正小标宋简体', 'FZXiaoBiaoSong-B05S', 'Noto Sans CJK SC', 'Noto Serif CJK SC', 'Source Han Sans SC', 'Source Han Sans CN', 'Source Han Serif SC', 'Source Han Serif CN', 'Microsoft YaHei', 'SimSun', 'SimHei', 'DengXian', 'PingFang SC', 'Hiragino Sans GB', 'Heiti SC', 'STHeiti', 'Songti SC', 'STSong', 'WenQuanYi Zen Hei', 'WenQuanYi Micro Hei', 'Arial Unicode MS', 'Droid Sans Fallback'])
    plt.rcParams.update(
        {
            "font.family": fonts or ["serif"],
            "mathtext.fontset": "stix",
            "font.size": 9.0,
            "axes.labelsize": 9.0,
            "axes.labelweight": 'bold',
            "axes.titlesize": 9.0,
            "xtick.labelsize": 9.0,
            "ytick.labelsize": 9.0,
            "legend.fontsize": 8.0,
            "axes.linewidth": 0.75,
            "xtick.direction": 'in',
            "ytick.direction": 'in',
            "axes.spines.top": True,
            "axes.spines.right": True,
            "legend.frameon": False,
            "lines.linewidth": 1.0,
            "svg.fonttype": "none",
            "pdf.fonttype": 42,
        }
    )
    fig, axes = plt.subplots(1, len(panels), sharey=True, figsize=((3.1496062992125986, 2.362204724409449) if len(panels) == 1 else (5.905511811023622, 3.3218503937007875)), squeeze=False)
    pools = []
    for pi, (p, ax) in enumerate(zip(panels, axes[0])):
        for gi, g in enumerate(groups):
            for yi, y in enumerate(YS):
                color = PALETTE[(gi if GROUP else yi) % len(PALETTE)]
                ls = LINESTYLES[yi % len(LINESTYLES)] if GROUP else '-'
                ytag = y if len(YS) > 1 else ''
                pool = tp.trend_pool(d, p, g, y)
                pools.append(pool)
                cx, cc, _lo, _hi = tp.trend_centers(pool, 'mean_sd')
                ln = tp.line_xy(cx, cc)
                if ln:
                    iso = tp.isolated_idx(ln[1])
                    ax.plot(*ln, color=color, linestyle=ls, linewidth=1.5, marker='o' if iso else 'None', markersize=2.5, markevery=iso or None, label=tp.make_label('line', g, p, ytag))
                cx, cc, lo, hi = tp.trend_centers(pool, 'mean_sd')
                band = tp.band_xy(cx, lo, hi)
                if band:
                    ax.fill_between(*band, facecolor=color, alpha=0.25, linewidth=0, label=tp.make_label('band', g, p, ytag))
                xs, ys = tp.finite_pairs(*pool)
                if ys:
                    ax.scatter(xs, ys, s=9, color=color, linewidths=0, label=tp.make_label('points', g, p, ytag))
        ax.set_xlabel(XLABEL)
        if FACET:
            ax.set_title(p)
        if pi == 0:
            ax.set_ylabel(YLABEL)
    keys = groups if GROUP else (YLABELS if len(YS) > 1 else [])
    handles = [Patch(facecolor=PALETTE[i % len(PALETTE)], label=name) for i, name in enumerate(keys)]
    if GROUP and len(YS) > 1:  # 线型按 y 列区分：图例里补「线型 ↔ y 列」
        handles += [
            plt.Line2D([], [], color="#000000", linestyle=LINESTYLES[i % len(LINESTYLES)], label=name)
            for i, name in enumerate(YLABELS)
        ]
    if handles:
        axes[0][0].legend(handles=handles, frameon=False)
    fig.tight_layout()
    tp.fit_fonts(fig)
    fig.savefig(Path(__file__).resolve().parent / 'kinetics_figure.pdf')


if __name__ == "__main__":
    main()
