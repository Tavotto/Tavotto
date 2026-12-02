"""由 Tavotto 根据数据生成的图（data_to_figure v2：看两个量的关系）。之后就是一份普通的绘图脚本，可以随意修改。

读表、汇总、布局的函数在同目录的 tavotto_plot_8255cb1b.py 里（Tavotto 生成，别改它；它不含数据）。"""
# tavotto-source: {"data": "../kinetics.csv", "generator": "data_to_figure/v2", "recipe": {"coord": "cartesian", "facet": null, "family": "relationship", "group": "group", "layers": [{"mark": "points", "role": "main", "summary": "none"}, {"mark": "fit_line", "role": "overlay", "summary": "none"}], "order": "as_given", "paired": false, "scale": "linear", "sheet": null, "table": "kinetics.csv", "unit": null, "x": "time_min", "y": ["conversion"]}, "sha256": "74692db1a93c85d2f0c88849a309e5915acb7ec4fa1c9d9985e53ea5f262d236"}
# tavotto-fit: {"at": "generation", "fits": [{"group": "Blank", "intercept": 0.07782142857142857, "log_x": false, "log_y": false, "n": 21, "panel": null, "slope": 0.006477380952380952, "y": "conversion"}, {"group": "Catalyst A", "intercept": 0.20044047619047622, "log_x": false, "log_y": false, "n": 21, "panel": null, "slope": 0.012201190476190475, "y": "conversion"}], "method": "least_squares"}
from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import Patch

import tavotto_plot_8255cb1b as tp

DATA = Path(__file__).resolve().parent / '../kinetics.csv'
X = 'time_min'
Y = 'conversion'
GROUP = 'group'
FACET = None
XLABEL = 'time (min)'
YLABEL = 'conversion'
PALETTE = ['#0072B2', '#D55E00', '#009E73', '#E69F00', '#56B4E9', '#CC79A7', '#000000', '#7F7F7F']


def main():
    header, rows = tp.read_delimited(DATA, ',')
    d = tp.relationship_data(header, rows, X, Y, GROUP, FACET)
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
    fig, axes = plt.subplots(1, len(panels), sharex=True, sharey=True, figsize=((3.1496062992125986, 2.362204724409449) if len(panels) == 1 else (5.905511811023622, 3.3218503937007875)), squeeze=False)
    for pi, (p, ax) in enumerate(zip(panels, axes[0])):
        for gi, g in enumerate(groups):
            color = PALETTE[gi % len(PALETTE)]
            xs, ys = tp.relationship_pairs(d, p, g)
            if ys:
                ax.scatter(xs, ys, s=9, color=color, linewidths=0, label=tp.make_label('points', g, p))
            seg = tp.fit_segment((xs, ys), False, False)
            if seg:
                ax.plot(*seg, color=color, linestyle='-.', linewidth=0.75, label=tp.make_label('fit_line', g, p))
        ax.set_xlabel(XLABEL)
        if FACET:
            ax.set_title(p)
        if pi == 0:
            ax.set_ylabel(YLABEL)
    if GROUP:
        axes[0][0].legend(
            handles=[Patch(facecolor=PALETTE[i % len(PALETTE)], label=name) for i, name in enumerate(groups)],
            frameon=False,
        )
    fig.tight_layout()
    tp.fit_fonts(fig)
    fig.savefig(Path(__file__).resolve().parent / 'kinetics_figure.pdf')


if __name__ == "__main__":
    main()
