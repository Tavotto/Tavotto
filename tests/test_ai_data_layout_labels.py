"""数据出图的两处版面：纵轴标题不截断、类别刻度不重叠（ADR 0178 修订 2026-12-03）。

判据的主语（量的是谁、什么时候量）：

* **量的对象**：生成脚本**跑完之后**图上的文字——纵轴标题的外接框是否整个在画布里（竖排的字不伸出上 / 下边），
  横轴类别名两两之间是否相交、是否在画布里。**不是**脚本文本里有没有某个函数（那种断言恒真）。
  斜放 / 竖放的名字外接框天然相交，所以相交按**文字本身那一条斜着的矩形**判（分离轴法，`_RECT_SAT`），不按外接框。
* **量的时刻**：脚本自己的最后一步（`fit_fonts`）之后；用例用真 matplotlib（Agg）真画，不 sleep。
* **「不相碰就不动」**：4 个短名字的图，刻度名一个字不转、字号不变、`(n = k)` 两行保持；脚本本身（公共模块之外）不带任何版面代码。
* 反证：撤回 `fit_ylabels` / `fit_category_ticks`（让它们直接 `return False`）后，① ② ③ ④ 变红（见 `test_counter_proof_*`，它们把这两个函数打成空操作再量）。
"""

from __future__ import annotations

import csv
import json
import os
import random
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_template as tpl

# 在子进程里量：跑生成的脚本、取最后那张图、量纵轴标题与横轴类别名。
# 刻度名斜放 / 竖放时（右对齐、竖直居中、绕锚点转），每个名字是一条斜着的矩形：锚点在刻度处，沿字的方向向后长 w（未转时的宽），横跨 h（未转时的高）
_RECT_SAT = r"""
import json, math, runpy, sys
import matplotlib.pyplot as plt
runpy.run_path(sys.argv[1], run_name="__main__")
fig = plt.gcf(); fig.draw_without_rendering()
W, H = fig.bbox.width, fig.bbox.height
ax = fig.axes[0]

def rect(t):
    rot = t.get_rotation()
    box = t.get_window_extent()
    if abs(rot) < 1e-6:
        return [(box.x0, box.y0), (box.x1, box.y0), (box.x1, box.y1), (box.x0, box.y1)]
    t.set_rotation(0); flat = t.get_window_extent(); t.set_rotation(rot)
    w, h = flat.width, flat.height
    ax_px = t.get_transform().transform(t.get_position())
    th = math.radians(rot); u = (math.cos(th), math.sin(th)); v = (-math.sin(th), math.cos(th))
    pts = []
    lo, hi = (-h / 2, h / 2) if abs(rot) == 90 else (-h, 0.0)  # 竖放：竖直居中；斜放：顶端贴锚点
    for s in (0.0, -w):
        for k in (lo, hi):
            pts.append((ax_px[0] + s * u[0] + k * v[0], ax_px[1] + s * u[1] + k * v[1]))
    return [pts[0], pts[2], pts[3], pts[1]]

def axes_of(poly):
    out = []
    for i in range(len(poly)):
        x1, y1 = poly[i]; x2, y2 = poly[(i + 1) % len(poly)]
        out.append((-(y2 - y1), x2 - x1))
    return out

def apart(a, b):
    for nx, ny in axes_of(a) + axes_of(b):
        pa = [nx * x + ny * y for x, y in a]; pb = [nx * x + ny * y for x, y in b]
        if max(pa) < min(pb) - 0.5 or max(pb) < min(pa) - 0.5:
            return True
    return False

ticks = [t for t in ax.get_xticklabels() if t.get_text()]
polys = [rect(t) for t in ticks]
clash = any(not apart(polys[i], polys[j]) for i in range(len(polys)) for j in range(i + 1, len(polys)))
# 模型自检：转过的名字，斜矩形的外接框要和 matplotlib 量到的外接框吻合（差不超过 3 px），否则上面的相交判断不可信
model_err = 0.0
for t, p in zip(ticks, polys):
    b = t.get_window_extent()
    xs = [q[0] for q in p]; ys = [q[1] for q in p]
    model_err = max(model_err, abs(min(xs) - b.x0), abs(max(xs) - b.x1), abs(min(ys) - b.y0), abs(max(ys) - b.y1))
inside_ticks = all(t.get_window_extent().x0 >= -1 and t.get_window_extent().x1 <= W + 1 and t.get_window_extent().y0 >= -1 and t.get_window_extent().y1 <= H + 1 for t in ticks)
lab = ax.yaxis.label; lb = lab.get_window_extent()
xb = ax.xaxis.label.get_window_extent()
clear = min([(ax.bbox.y0 - t.get_window_extent().y1) * 72 / fig.dpi for t in ticks] or [99.0])
print(json.dumps({
    "xlabel_inside": bool(xb.x0 >= -1 and xb.y0 >= -1 and xb.x1 <= W + 1 and xb.y1 <= H + 1),
    "axes_h": ax.bbox.height, "ylabel_spacing": getattr(lab, "get_linespacing", lambda: lab._linespacing)(), "clear_pt": clear,
    "ylabel": lab.get_text(), "ylabel_size": lab.get_fontsize(), "ylabel_box": [lb.x0, lb.y0, lb.x1, lb.y1], "canvas": [W, H],
    "ticks": [t.get_text() for t in ticks], "rotation": sorted({t.get_rotation() for t in ticks}), "tick_size": sorted({t.get_fontsize() for t in ticks}),
    "clash": clash, "inside_ticks": inside_ticks, "model_err": model_err,
}))
"""


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


def _write(tmp_path: Path, header, rows) -> Path:
    root = tmp_path / "proj"
    (root / "data").mkdir(parents=True, exist_ok=True)
    with open(root / "data" / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    return root


def _scripts(tmp_path, header, rows, *, answers=None, spec=None, font_range=None):
    """出备选（懒渲染：只出脚本不起 worker），返回 `{title_code: 脚本路径}`。"""
    root = _write(tmp_path, header, rows)
    kw = {"spec": spec, "font_range": font_range} if spec is not None else {}
    resp = P.propose(
        root, project="p", folder="data", render="lazy", understand=False, answers=answers, **kw
    )
    assert resp["kind"] == "candidates", resp
    out = {}
    for it in resp["items"]:
        sess, item = P.get_item("p", resp["session"], it["id"])
        out[it["title_code"]] = sess.dir / "tavotto_figures" / f"{item.stem}.py"
    return out


def _measure(script: Path, tmp_path: Path) -> dict:
    pytest.importorskip("matplotlib")
    proc = subprocess.run(
        [sys.executable, "-c", _RECT_SAT, str(script)],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _ylabel_fits(m) -> bool:
    """第二轮的口径：竖排标题不比坐标区高 5% 以上，或已退到字号下限（6 pt）；任何时候都不伸出画布。"""
    x0, y0, x1, y1 = m["ylabel_box"]
    return _ylabel_inside(m) and ((y1 - y0) <= 1.05 * m["axes_h"] or m["ylabel_size"] <= 6.0)


def _ylabel_inside(m) -> bool:
    x0, y0, x1, y1 = m["ylabel_box"]
    w, h = m["canvas"]
    return x0 >= -1 and y0 >= -1 and x1 <= w + 1 and y1 <= h + 1


SERIES = [round(300 + random.Random(i).random() * 50, 2) for i in range(40)]


def _trend_rows(ncols):
    return [[t * 100, *[SERIES[(t + 7 * k) % 40] for k in range(ncols)]] for t in range(40)]


# =========================================================================== A. 纵轴标题
SAME_UNIT = ["temperature_K", "carbon_temperature_K", "titanium_temperature_K"]
LONG_SAME = [
    "average_hydrogen_bond_lifetime_ns",
    "maximum_hydrogen_bond_lifetime_ns",
    "minimum_hydrogen_bond_lifetime_ns",
]


@pytest.mark.parametrize("names", [SAME_UNIT, LONG_SAME])
def test_same_unit_axes_get_one_shared_title_not_a_list_of_names(tmp_path, names):
    """① 同单位几条线：轴标题是「共同的量名 (单位)」，不罗列每条线的名字（图例里已有）；画出来整个在画布里。"""
    scripts = _scripts(
        tmp_path,
        ["time_fs", *names],
        _trend_rows(3),
        answers={"y": names, "x": "time_fs"},
    )
    m = _measure(scripts["line_points"], tmp_path)
    assert m["ylabel"].replace("\n", "") in {"temperature (K)", "hydrogen_bond_lifetime (ns)"}, m[
        "ylabel"
    ]
    assert not any(n.split("_")[0] in m["ylabel"] for n in ("carbon", "titanium", "average"))
    assert _ylabel_inside(m), m


UNITLESS = [
    "mean_squared_displacement_titanium",
    "mean_squared_displacement_carbon",
    "radial_distribution_peak_height",
]
NO_COMMON = [  # 同一个单位（ns），但没有共同的量名：退到逐列罗列
    "alpha_particle_residence_time_ns",
    "beta_particle_diffusion_lag_ns",
    "gamma_burst_recovery_interval_ns",
]


@pytest.mark.parametrize(
    ("cols", "spec"),
    [(UNITLESS, False), (UNITLESS, True), (NO_COMMON, False)],
    ids=["unitless", "unitless-with-journal-spec", "same-unit-no-common-name"],
)
def test_unshared_multi_y_axis_title_is_left_empty(tmp_path, cols, spec):
    """② 找不到共同量名（没有单位、或同单位但没有共同的词；不同单位的列画不到一根轴上，`multi_y_ok`）：纵轴标题留空，
    不再把列名罗列在竖着的标题上；各系列由图例命名。"""
    kw = {}
    if spec:
        from tests.test_ai_data_spec import NATURE_LIKE, journal_spec

        kw = {"spec": journal_spec(**NATURE_LIKE), "font_range": {"min_pt": 5, "max_pt": 7}}
    scripts = _scripts(
        tmp_path,
        ["time_fs", *cols],
        _trend_rows(3),
        answers={"y": cols, "x": "time_fs"},
        **kw,
    )
    m = _measure(scripts["line_points"], tmp_path)
    # 2026-12-08：找不到共同量名时纵轴标题留空（每个系列叫什么在图例里），不再逐列罗列；图例里三个列名一个不少
    assert m["ylabel"] == "", m
    assert _ylabel_inside(m), m


def test_a_single_very_long_column_name_is_wrapped_not_cut(tmp_path):
    """③ 单条纵轴、列名很长：在 `_` / 空格处折行，整个在画布里。"""
    name = "potential_energy_per_atom_in_the_titanium_carbide_slab_kcal_per_mol"
    scripts = _scripts(
        tmp_path, ["time_fs", name], _trend_rows(1), answers={"y": name, "x": "time_fs"}
    )
    m = _measure(scripts["line_points"], tmp_path)
    assert m["ylabel"].replace("\n", "") == name
    assert "\n" in m["ylabel"] and _ylabel_fits(m), m
    assert m["ylabel_spacing"] == 1.18
    lens = [len(x) for x in m["ylabel"].split("\n")]
    assert max(lens) - min(lens) <= 0.35 * max(lens), lens  # 各行长度均衡，不头轻脚重


def test_wrapping_keeps_the_spaces_between_words_on_the_same_line(tmp_path):
    """折行只改版面、不改列名：用空格分词的长列名折行后，同一行里的词之间仍有空格（不许粘成一个词）。"""
    name = "potential energy per atom in the titanium carbide slab at the interface"
    scripts = _scripts(
        tmp_path, ["time_fs", name], _trend_rows(1), answers={"y": name, "x": "time_fs"}
    )
    m = _measure(scripts["line_points"], tmp_path)
    assert "\n" in m["ylabel"], m
    assert " ".join(m["ylabel"].split()) == name  # 把换行当空格读回去就是原列名
    assert all(line == line.strip() for line in m["ylabel"].split("\n"))  # 行首行尾没有多余空白
    assert any(" " in line for line in m["ylabel"].split("\n"))  # 确实有一行放了不止一个词


def test_several_unshared_columns_leave_the_axis_title_empty_and_name_them_in_the_legend(tmp_path):
    """几列没有共同量名：纵轴标题留空（2026-12-08），列名全部写在图例里。"""
    cols = ["alpha_signal", "beta_signal", "gamma_signal", "delta_signal", "epsilon_signal"]
    scripts = _scripts(
        tmp_path,
        ["time_fs", *cols],
        _trend_rows(len(cols)),
        answers={"y": cols, "x": "time_fs"},
    )
    script = scripts["line_points"]
    assert "YLABEL = ''" in script.read_text(encoding="utf-8")
    text = script.read_text(encoding="utf-8")
    assert all(adf.axis_label(c) in text for c in cols)  # 列名在 YLABELS（图例）里
    assert _measure(script, tmp_path)["ylabel"] == ""


def test_a_label_that_fits_is_left_alone(tmp_path):
    """放得下的纵轴标题一个字不动：不折行、字号还是规范的字号。"""
    scripts = _scripts(
        tmp_path,
        ["time_fs", "temperature_K"],
        _trend_rows(1),
        answers={"y": "temperature_K", "x": "time_fs"},
    )
    m = _measure(scripts["line_points"], tmp_path)
    assert m["ylabel"] == "temperature (K)" and m["ylabel_size"] == 9.0
    assert m["ylabel_spacing"] != 1.18  # 单行不设行距：与改前一致


# =========================================================================== A 的纯函数：共同量名
@pytest.mark.parametrize(
    ("cols", "want"),
    [
        (SAME_UNIT, "temperature (K)"),
        (["Pressure_x_Pa", "Pressure_y_Pa"], "Pressure (Pa)"),
        (["mean_temperature_K", "sd_temperature_K"], "temperature (K)"),
        (["temp_K", "force_K"], None),  # 没有共同的词
        (["x_K", "y_K"], None),  # 没有共同的词
        (["a_mV", "b_V"], None),  # 单位不同
        (["voltage_mV", "current_mV"], None),  # 同单位但没有共同的量名：退到逐列罗列
        (["dose_mg_kg", "x_mg_kg"], None),  # 复合单位：轴标题本来就不拆
        (["temperature_K"], None),  # 只有一条：不是这一档
        (["run_1_K", "run_2_K"], "run (K)"),  # 没有共同的结尾词，退到共同的开头词
    ],
)
def test_shared_axis_label(cols, want):
    assert adf.shared_axis_label(cols) == want


# =========================================================================== B. 类别刻度
CATS12 = [f"interaction_{i:02d}" for i in range(12)]


def _cat_rows(names, lo, hi, seed=3):
    r = random.Random(seed)
    return [
        [c, round(r.gauss(i, 1), 3)] for i, c in enumerate(names) for _ in range(r.randint(lo, hi))
    ]


@pytest.mark.parametrize("lo_hi", [(5, 9), (3, 9)], ids=["n-5-9", "n-3-9"])
def test_twelve_uneven_categories_never_overlap_in_any_comparison_chart(tmp_path, lo_hi):
    """④ 12 个类别（比较类图的类别列至多 12 个水平；更多的只有排序图，见 ⑥）、各类 n 不同：每一种带类别刻度的比较图（points_mean / box_points…）
    相邻刻度名都不相交、都在画布里（斜放 / 竖放按文字本身的矩形判）。"""
    scripts = _scripts(
        tmp_path,
        ["group", "value"],
        _cat_rows(CATS12, *lo_hi),
        answers={"y": "value", "x": "none", "group": "group"},
    )
    checked = 0
    for code, script in scripts.items():
        if "category_labels" not in script.read_text(encoding="utf-8"):
            continue
        m = _measure(script, tmp_path)
        assert not m["clash"] and m["inside_ticks"], (code, m)
        assert m["model_err"] < 3.0, (
            code,
            m["model_err"],
        )  # 判相交用的几何模型与 matplotlib 量到的一致
        assert min(m["tick_size"]) >= 5.0, (code, m["tick_size"])
        assert m["rotation"] != [0.0], (code, m["rotation"])  # 12 个这么长的名字横着摆一定相碰
        checked += 1
    assert checked >= (2 if lo_hi[0] >= 5 else 1)  # n ≥ 5 时 points_mean 与 box_points 都在


def test_long_ranked_bar_labels_leave_room_for_the_axis_title(tmp_path):
    """长名字转过后即使相互不碰，也要量底边和横轴标题。"""
    names = [
        "Coastal regions including offshore stations",
        "High elevation mountain environments",
        "Continental lowland monitoring stations (north)",
        "Seasonally flooded grassland sites",
        "Inland catchment reference observations",
    ]
    names = [f"{text} (station {i:04d})" for i, text in enumerate(names)]
    rows = [[label, v] for label, v in zip(names, (52, 36, 24, 17, 8))]
    scripts = _scripts(tmp_path, ["Sampling locations by region", "Count"], rows)
    m = _measure(scripts["ranking_bar"], tmp_path)
    assert m["inside_ticks"] and m["xlabel_inside"] and not m["clash"], m
    assert [" ".join(name.split()) for name in m["ticks"]] == names
    assert min(m["tick_size"]) >= 5.0
    assert m["axes_h"] >= 0.44 * m["canvas"][1]


@pytest.mark.filterwarnings("ignore:Tight layout not applied")
def test_rotated_names_at_journal_floor_do_not_fall_off_the_canvas():
    names = [f"Instrument measurements from the reference site {i}" for i in range(5)]
    fig, ax = _fig(names, width=2.8, height=2.1, size=9)
    import matplotlib.pyplot as plt

    try:
        ax.set_xlabel("Measurement location")
        tpl.fit_fonts(fig, floor=8, max_width=2.8)
        fig.draw_without_rendering()
        labels = ax.get_xticklabels()
        assert [" ".join(t.get_text().split()) for t in labels] == names
        assert all(t.get_fontsize() >= 8 for t in labels)
        assert fig.get_figwidth() <= 2.8
        assert not tpl.ticks_touch(labels)
        for t in [*labels, ax.xaxis.label]:
            b = t.get_window_extent()
            assert b.y0 >= 0 and b.x0 >= 0 and b.x1 <= fig.bbox.width
    finally:
        plt.close(fig)


def test_twelve_uneven_categories_turn_and_keep_every_name(tmp_path):
    scripts = _scripts(
        tmp_path,
        ["group", "value"],
        _cat_rows(CATS12, 3, 9),
        answers={"y": "value", "x": "none", "group": "group"},
    )
    m = _measure(scripts["points_mean"], tmp_path)
    assert m["rotation"] != [0.0]
    assert all(n.replace("\n", " ").split(" (")[0] in "".join(CATS12) for n in m["ticks"])


def test_short_names_that_fit_are_not_touched_and_the_script_has_no_layout_code(tmp_path):
    """⑤ 4 个短名字：不转、字号不变、`(n = k)` 两行保持；脚本自己（公共模块之外）不带任何版面代码。"""
    names = ["ctrl", "drugA", "drugB", "drugC"]
    scripts = _scripts(
        tmp_path,
        ["group", "value"],
        _cat_rows(names, 5, 9),
        answers={"y": "value", "x": "none", "group": "group"},
    )
    text = scripts["points_mean"].read_text(encoding="utf-8")
    assert "tp.fit_fonts(fig)\n" in text
    for word in ("rotation", "ticks_touch", "fit_category_ticks", "fit_ylabels", "draw_without"):
        assert word not in text, word
    m = _measure(scripts["points_mean"], tmp_path)
    assert m["rotation"] == [0.0] and m["tick_size"] == [9.0]
    assert all("\n(n = " in t for t in m["ticks"]), m["ticks"]


def test_rotated_45_names_keep_clear_of_the_axis_and_the_axes_stay_tall(tmp_path):
    """斜放的名字顶端离轴线 ≥ 2.5 pt；坐标区高度 ≥ 图高 45%（或标签已退到字号下限）；≤ 12 个、旋转后不相碰时字号不动。"""
    scripts = _scripts(
        tmp_path,
        ["group", "value"],
        _cat_rows(CATS12, 5, 9),
        answers={"y": "value", "x": "none", "group": "group"},
    )
    m = _measure(scripts["points_mean"], tmp_path)
    assert m["rotation"] == [45.0] and m["clear_pt"] >= 2.5, m
    assert m["axes_h"] >= 0.45 * m["canvas"][1] or min(m["tick_size"]) <= 5.0, m
    rows = [[f"catalyst-{i:02d}", 10 + 3 * i] for i in range(8)]
    scripts = _scripts(tmp_path / "r", ["name", "value"], rows)
    m = _measure(scripts["ranking_points"], tmp_path)
    assert m["rotation"] == [45.0] and m["clear_pt"] >= 2.5, m
    assert m["tick_size"] == [9.0], m  # 转了不等于缩字号：不相碰就保持原字号


def test_ranked_charts_keep_their_own_two_lines_and_share_the_turning_code(tmp_path):
    """⑥ 排序图（#2413）：转 / 缩字不再有脚本里的第二份，走公共的 `fit_fonts`；排序图自己的两处（不画类别刻度线、点图留白）还在。
    8 个名字斜放 45°、20 个竖放并收字号（与 test_ai_data_rank 的行为表同一口径）。"""
    for n, name, turned in ((8, "catalyst-{:02d}", 45.0), (20, "样品 {:02d}", 90.0)):
        rows = [[name.format(i), 10 + 3 * i] for i in range(n)]
        scripts = _scripts(tmp_path / str(n), ["name", "value"], rows)
        for code in ("ranking_points", "ranking_bar"):
            text = scripts[code].read_text(encoding="utf-8")
            assert "tick_params(axis='x', length=0)" in text
            assert "draw_without_rendering" not in text and "plt.setp(ticks" not in text
            m = _measure(scripts[code], tmp_path)
            assert m["rotation"] == [turned] and not m["clash"] and min(m["tick_size"]) >= 5.0


# =========================================================================== 公共函数本身（合成图，不经脚本）
def _fig(names, width=3.4, height=2.4, size=9.0):
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with plt.rc_context({"font.size": size}):
        fig, ax = plt.subplots(figsize=(width, height))
        ax.set_xticks(range(len(names)))
        ax.set_xticklabels(names)
        fig.tight_layout()
    return fig, ax


@pytest.mark.parametrize("lines", [2, 3])
def test_slanted_tick_spacing_uses_the_rendered_lines_and_leaves_anchors_alone(lines):
    """字号乘行数能放下，但字体和行距让实际文字相交。正反例只改变刻度间距。"""
    import math

    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    names = ["\n".join([group, "(n = 23)", "sample"][:lines]) for group in ("Light", "Shade")]
    fig, ax = _fig(names, width=4.0, size=9.0)
    try:
        labels = ax.get_xticklabels()
        for tick in labels:
            tick.set_linespacing(1.6)
        fig.draw_without_rendering()
        flat = max(t.get_window_extent().height for t in labels)
        nominal = lines * labels[0].get_fontsize() * fig.dpi / 72
        assert flat > nominal
        for tick in labels:
            tick.set_rotation(45)
            tick.set_rotation_mode("anchor")
            tick.set_ha("right")
            tick.set_va("top")
        # 额外净空按单个字的高度计算，不随行数增大。
        em = nominal / lines
        for spacing, room, expected in (
            ((nominal + flat) / 2, 0, True),
            (flat + nominal, 0, False),
            (flat + 0.25 * em, 0.5, True),
            (flat + 0.75 * em, 0.5, False),
        ):
            step = spacing / math.sin(math.radians(45))
            ax.set_xlim(-1, ax.bbox.width / step - 1)
            fig.draw_without_rendering()
            assert bool(tpl.ticks_touch(labels, room=room)) is expected
            assert [t.get_text() for t in labels] == names
            assert all(t.get_rotation() == 45 and t.get_va() == "top" for t in labels)
    finally:
        plt.close(fig)


def test_seven_treatments_and_sample_counts_clear_one_another(tmp_path):
    names = ["Control", "Baseline", "No drug", "5 µM AB", "20 µM AB", "5 µM CD", "20 µM CD"]
    rows = [
        [group, round((j * (i + 1)) % 12 / 5, 1)]
        for i, group in enumerate(names)
        for j in range(20 + i)
    ]
    scripts = _scripts(
        tmp_path,
        ["Treatment", "Growth"],
        rows,
        answers={"y": "Growth", "x": "none", "group": "Treatment"},
    )
    m = _measure(scripts["points_mean"], tmp_path)
    assert m["model_err"] < 3.0 and m["inside_ticks"] and not m["clash"], m
    assert {" ".join(t.split()) for t in m["ticks"]} == {
        f"{group} (n = {20 + i})" for i, group in enumerate(names)
    }
    assert min(m["tick_size"]) >= 5.0


def test_sample_count_line_can_keep_medium_length_group_labels_legible(tmp_path):
    """把样本量拼到较长的组名后面会占掉一半以上的图高。量实际生成的图。"""
    names = [
        "Dry control",
        "Wet control",
        "Dry treated set A",
        "Wet treated set A",
        "Dry treated set B",
        "Wet treated set B",
    ]
    rows = [[name, (j * 7 + i * 5) % 121] for i, name in enumerate(names) for j in range(101 + i)]
    scripts = _scripts(
        tmp_path,
        ["Condition", "Weight"],
        rows,
        answers={"group": "Condition", "y": "Weight", "x": "none"},
    )
    m = _measure(scripts["points_mean"], tmp_path)
    assert m["inside_ticks"] and not m["clash"] and m["model_err"] < 3, m
    assert m["axes_h"] >= 0.45 * m["canvas"][1]
    assert {" ".join(s.split()) for s in m["ticks"]} == {
        f"{name} (n = {101 + i})" for i, name in enumerate(names)
    }
    assert min(m["tick_size"]) >= 8, m


def test_joining_sample_size_keeps_wrapped_names_when_they_still_fit():
    """多行的长名字只需并入样本量。并成一长行会逼着刻度降到小号字。"""
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    names = [f"Label {i} positive\nCells in field\nCentre\n(n = 4/7)" for i in range(6)]
    fig, ax = _fig(names, width=5.35, height=3.6)
    try:
        ax.set_xlim(-0.5, len(names) - 0.5)
        assert tpl.fit_category_ticks(fig)
        fig.draw_without_rendering()
        ticks = ax.get_xticklabels()
        assert not tpl.ticks_touch(ticks)
        assert [t.get_text().replace("\n", " ") for t in ticks] == [
            name.replace("\n", " ") for name in names
        ]
        assert all(t.get_text().count("\n") >= 2 and t.get_fontsize() >= 8 for t in ticks)
        assert all(
            fig.bbox.contains(*point) for t in ticks for point in t.get_window_extent().get_points()
        )
    finally:
        plt.close(fig)


def test_n_line_is_merged_into_the_name_when_turning_alone_is_not_enough():
    """旋转后相邻名字仍相碰、带第二行 `(n = k)` 时，把 n 并到名字同一行（不先缩字）。"""
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    names = [f"c{i}\n(n = {i + 10})" for i in range(14)]
    fig, ax = _fig(names, width=3.4, size=9.0)
    assert tpl.ticks_touch([t for t in ax.get_xticklabels() if t.get_text()])
    assert tpl.fit_category_ticks(fig, None) is True
    texts = [t.get_text() for t in ax.get_xticklabels()]
    assert all("\n" not in t for t in texts), texts  # 并成了一行
    assert not tpl.ticks_touch(list(ax.get_xticklabels()))
    plt.close(fig)


@pytest.mark.filterwarnings("ignore:Tight layout not applied")
def test_floor_is_respected_by_the_category_ticks():
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    names = [f"a_rather_long_category_name_{i:02d}" for i in range(30)]
    for floor, expect_min in ((None, 5.0), (7.0, 7.0)):
        fig, ax = _fig(names, width=2.0, height=2.0)
        tpl.fit_category_ticks(fig, floor)
        sizes = {t.get_fontsize() for t in ax.get_xticklabels()}
        assert min(sizes) >= expect_min, (floor, sizes)
        plt.close(fig)


def test_ticks_that_do_not_touch_cause_no_change_and_no_relayout():
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    fig, ax = _fig(["a", "b", "c"])
    before = (fig.get_size_inches().tolist(), [t.get_rotation() for t in ax.get_xticklabels()])
    assert tpl.fit_category_ticks(fig, 5.0) is False and tpl.fit_ylabels(fig, 5.0) is False
    assert before == (
        fig.get_size_inches().tolist(),
        [t.get_rotation() for t in ax.get_xticklabels()],
    )
    plt.close(fig)


def test_facets_are_turned_together_even_when_only_one_panel_touches():
    """分面时各格一起判、一起动：只有一格的名字相碰，所有格仍用同一个转角、同一个字号、同样并不并 n。"""
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(3.4, 2.4), sharey=True)
    tight = [f"cat{i}\n(n = {i * 100})" for i in range(7)]  # 这一格的 n 位数多，相碰
    loose = [f"cat{i}\n(n = 1)" for i in range(7)]
    for ax, names in zip(axes, (tight, loose)):
        ax.set_xticks(range(7))
        ax.set_xticklabels(names)
    fig.tight_layout()
    assert tpl.fit_category_ticks(fig, None) is True
    states = [
        (
            {t.get_rotation() for t in ax.get_xticklabels()},
            {t.get_fontsize() for t in ax.get_xticklabels()},
            {"\n" in t.get_text() for t in ax.get_xticklabels()},
        )
        for ax in axes
    ]
    assert states[0] == states[1] and states[0][0] != {0.0}, states
    plt.close(fig)


def test_blank_category_names_do_not_break_the_merge():
    """有空名字的类别（表里的空格）时，并 n 也不抛错、个数对得上。"""
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = [f"name_{i}\n(n = {i + 10})" if i != 3 else "" for i in range(14)]
    fig, ax = _fig(names)
    tpl.fit_category_ticks(fig, None)
    assert len(ax.get_xticklabels()) == 14
    plt.close(fig)


def test_axes_height_is_protected_when_labels_take_too_much_room():
    """给标签让位后坐标区高度 ≥ 图高 45%；做不到（已退到字号下限）才允许更矮。"""
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    names = [f"a_rather_long_category_name_{i:02d}" for i in range(11)]
    fig, ax = _fig(names, width=4.2, height=2.2)
    tpl.fit_category_ticks(fig, None)
    fig.draw_without_rendering()
    size = ax.get_xticklabels()[0].get_fontsize()
    assert ax.get_window_extent().height >= 0.45 * fig.bbox.height or size <= 5.0, (
        ax.get_window_extent().height,
        size,
    )
    plt.close(fig)


def test_numeric_axes_are_never_turned():
    """只认「固定文字」的刻度（类别名）；数值轴的刻度数字相碰由 `fit_fonts` 退字号处理，不在这里转。"""
    pytest.importorskip("matplotlib")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(0.8, 1.5))
    ax.plot(range(10), range(10))
    assert tpl.fit_category_ticks(fig, 5.0) is False
    plt.close(fig)


# =========================================================================== 反证：把两个函数打成空操作，①②③④ 就红
def test_counter_proof_disabling_the_fitters_makes_the_overflow_visible(tmp_path, monkeypatch):
    """反证：同样的数据，公共模块里这两个函数不做事时，纵轴标题伸出画布、类别名相碰——所以上面几条用例量的东西是真的。
    做法：把这两个函数在**子进程跑的公共模块源码**里换成 `return False`（改父进程里的函数没用，脚本 import 的是落盘的那份）。"""
    name = "potential_energy_per_atom_in_the_titanium_carbide_slab_kcal_per_mol"
    scripts = _scripts(
        tmp_path, ["time_fs", name], _trend_rows(1), answers={"y": name, "x": "time_fs"}
    )
    script = scripts["line_points"]
    assert _ylabel_inside(_measure(script, tmp_path))
    # 公共模块与脚本同目录（候选目录里已落盘）：打补丁后重跑
    runtime = next(script.parent.glob("tavotto_plot_*.py"))
    src = runtime.read_text(encoding="utf-8")
    for fn in ("fit_ylabels", "fit_category_ticks"):
        head = f"def {fn}(fig, floor=None):\n"
        assert head in src
        src = src.replace(head, head + "    return False\n", 1)
    runtime.write_text(src, encoding="utf-8")
    broken = _measure(script, tmp_path)
    assert not _ylabel_inside(broken)

    s2 = _scripts(
        tmp_path / "b",
        ["group", "value"],
        _cat_rows(CATS12, 5, 9),
        answers={"y": "value", "x": "none", "group": "group"},
    )["points_mean"]
    assert not _measure(s2, tmp_path)["clash"]
    rt2 = next(s2.parent.glob("tavotto_plot_*.py"))
    src2 = rt2.read_text(encoding="utf-8")
    head = "def fit_category_ticks(fig, floor=None):\n"
    rt2.write_text(src2.replace(head, head + "    return False\n", 1), encoding="utf-8")
    assert _measure(s2, tmp_path)["clash"]


def test_the_common_module_carries_the_layout_functions():
    """公共模块（脚本唯一 import 的东西）里有这三个函数——脚本脱离 Tavotto 也能跑：它们只用标准库与传进来的 fig。"""
    _, data = tpl.runtime_module()
    text = data.decode("utf-8")
    for fn in ("ticks_touch", "fit_category_ticks", "fit_ylabels"):
        assert f"def {fn}(" in text
    assert "import tavotto" not in text and "from tavotto" not in text


@pytest.mark.parametrize("cap", [None, 4.8, 2.45])
def test_vertical_tick_boxes_at_the_font_floor_get_room_without_exceeding_the_cap(cap):
    names = [f"Station {i:02d}" for i in range(28)]
    fig, ax = _fig(names, width=2.4, height=2.8, size=8.0)
    import matplotlib.pyplot as plt

    try:
        tpl.fit_fonts(fig, floor=6.5, max_width=cap)
        fig.draw_without_rendering()
        labels = ax.get_xticklabels()
        assert [t.get_text() for t in labels] == names
        assert all(t.get_rotation() == 90 and t.get_fontsize() >= 6.5 for t in labels)
        assert 2.4 < fig.get_figwidth() <= (cap or 4.8)
        if cap != 2.45:
            boxes = [t.get_window_extent() for t in labels]
            assert not any(a.overlaps(b) for a, b in zip(boxes, boxes[1:]))
    finally:
        plt.close(fig)
