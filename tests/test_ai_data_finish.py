"""首选图的成图细节：同一个量的曲线一条不少、长名字横着排、单位上标、参照线、热图标注（ADR 0178 修订 2026-12-24）。"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as C,
    ai_data_figure as adf,
    ai_data_recipe as R,
    ai_data_template as T,
)
from tests.test_ai_data_first_choice import _items
from tests.test_ai_data_named_rows import _mess


def _script(tmp_path, header, rows, picks=None):
    p = tmp_path / "t.csv"
    lines = [",".join(map(str, r)) for r in [header, *rows]]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    s = adf.inspect_data_source(p, None, v2=True)
    entry = adf.TableEntry("t.csv", None, False, s)
    res = R.default_candidates(
        adf.FolderProfile((entry,), (), False, None),
        table="t.csv",
        confirmed=R.Confirmed(design="independent"),
        values=s,
        picks={"y": "unsure", **(picks or {})},
    )
    top = res.items[0].recipe
    return top, T.render_recipe_script(entry, top, data_rel="t.csv", stem="t").script


# --------------------------------------------------------------------------- 曲线一条不少
def _spectra(n, tail="Transmittance (%)", down=True):
    xs = [1800 - 20 * i if down else 600 + 20 * i for i in range(40)]
    header = ["Wavenumber (cm^-1)", *[f"{30 + 50 * k} C {tail}" for k in range(n)]]
    dip = [90 - 30 / (1 + ((i - 17.3) / 4) ** 2) for i in range(40)]
    return header, [[x, *[round(d - 0.37 * k, 3) for k in range(n)]] for x, d in zip(xs, dip)]


@pytest.mark.parametrize("down", [True, False])
@pytest.mark.parametrize("n", [4, 6, 8])
def test_every_curve_of_one_quantity_is_drawn(tmp_path, n, down):
    header, rows = _spectra(n, down=down)
    assert _items(tmp_path, header, rows)[0]["values"]["y"] == header[1:]


def test_curves_that_state_one_unit_are_all_drawn(tmp_path):
    """色谱图：每条曲线的名字不同，括号里写的是同一个单位。"""
    header, rows = _spectra(5, down=False)
    header = ["Time [min]", *[f"{n} (mAU)" for n in ("cA3", "WT+cA3", "R112A", "T13A", "H15A")]]
    assert _items(tmp_path, header, rows)[0]["values"]["y"] == header[1:]


def test_curves_that_state_different_units_are_not_piled_up(tmp_path):
    header, rows = _spectra(4, down=False)
    header = ["Time [min]", "UV (mAU)", "Pressure (bar)", "Flow (mL/min)", "Gradient (%B)"]
    assert _items(tmp_path, header, rows)[0]["values"]["y"] != header[1:]


def test_unrelated_columns_still_start_with_three(tmp_path):
    header, rows = _spectra(5)
    header[1:] = ["alpha", "beta", "gamma", "delta", "epsilon"]
    assert len(_items(tmp_path, header, rows)[0]["values"]["y"]) == R.DEFAULT_MULTI_Y


# --------------------------------------------------------------------------- 长名字横着排
LONG = ["Full model", "Without feature alignment", "Without consistency loss", "Single encoder"]


def test_long_names_are_read_line_by_line(tmp_path):
    rows = [[n, v, e] for n, v, e in zip(LONG, [0.9, 0.84, 0.81, 0.74], [0.01] * 4)]
    items = _items(tmp_path, ["Category", "Score", "Score SEM"], rows)
    assert items[0]["title_code"] == "points_err" and items[0]["values"]["orient"] == "h"
    assert all("orient" not in i["values"] for i in items if i["title_code"] == "bar_err")


def test_short_names_stay_upright(tmp_path):
    rows = [[n, v, 0.01] for n, v in zip(["WT", "KO", "Het", "Mock"], [0.9, 0.84, 0.81, 0.74])]
    assert "orient" not in _items(tmp_path, ["Category", "Score", "Score SEM"], rows)[0]["values"]


@pytest.mark.parametrize(
    ("names", "want"),
    [
        (["Cohort A", "Cohort B", "Cohort C", "Cohort D", "Cohort E", "Cohort F", "G", "H"], False),
        (["Without feature alignment", "Full model"], False),  # 两个名字横排放得下
        (["未经热处理的对照样品", "高温退火处理样品", "低温退火处理样品"], True),
    ],
)
def test_what_counts_as_a_long_name(names, want):
    assert R._long_names(names) is want


# --------------------------------------------------------------------------- 单位
@pytest.mark.parametrize(
    ("label", "want"),
    [
        ("Wavenumber (cm^-1)", "Wavenumber (cm$^{-1}$)"),
        ("Current density (mA cm-2)", "Current density (mA cm$^{-2}$)"),
        ("Density (g/cm3)", "Density (g/cm$^{3}$)"),
        ("2Theta (deg)", "2θ (deg)"),
        ("Time (h)", "Time (h)"),
        ("Response (PM2.5)", "Response (PM2.5)"),  # 不是单位
        ("Gene (CD4)", "Gene (CD4)"),
        ("Rate (min$^{-1}$)", "Rate (min$^{-1}$)"),
    ],
)
def test_unit_exponents_are_superscripts(label, want):
    assert T.typeset_units(label) == want


# --------------------------------------------------------------------------- 参照线与刻度
def test_reference_curves():
    assert C.reference_curves("Recall", ["Model A", "Prevalence"]) == {1: "--"}
    assert C.reference_curves("Threshold", ["M", "Treat all", "Treat none"]) == {1: "--", 2: ":"}
    assert C.reference_curves("Year", ["Incidence", "Prevalence"]) == {}  # 这里它就是数据
    assert C.reference_curves("Recall", ["Prevalence"]) == {}


def test_a_reference_curve_is_grey_and_dashed(tmp_path):
    rows = [[round(i / 10, 1), round(1 - (i / 13) ** 2, 3), 0.22] for i in range(11)]
    ys = {"y": ["Model", "Prevalence"]}
    top, script = _script(tmp_path, ["Recall", "Model", "Prevalence"], rows, ys)
    assert list(top.y) == ["Model", "Prevalence"]
    assert "REFS = {1: '--'}" in script and "'0.45'" in script


def test_whole_steps_get_whole_ticks(tmp_path):
    rows = [[i, round(0.4 + i / 30, 3)] for i in range(1, 13)]
    assert "integer=True" in _script(tmp_path, ["Step", "Value"], rows)[1]


# --------------------------------------------------------------------------- 图例与热图
def test_the_line_sample_of_a_legend_counts_as_covering_data():
    plt = pytest.importorskip("matplotlib.pyplot")
    fig, ax = plt.subplots()
    ax.set(xlim=(0, 1), ylim=(0, 1))
    leg = ax.legend(handles=[plt.Line2D([], [], label="curve")], loc="upper left", frameon=False)
    fig.draw_without_rendering()
    box = leg.legend_handles[0].get_window_extent()
    x = ax.transData.inverted().transform(((box.x0 + box.x1) / 2, 0))[0]
    assert not T.legend_hits_data(ax, leg)
    ax.plot([x, x], [0, 1])  # 只穿过线段示意，不碰文字
    fig.draw_without_rendering()
    assert T.legend_hits_data(ax, leg)
    plt.close(fig)


def test_the_heatmap_writes_values_only_when_there_are_few_cells(tmp_path):
    names = [f"Dataset {c}" for c in "ABCDEFGH"]
    rows = [[n, *_mess(5, 0.5, 0.9, i)] for i, n in enumerate(names)]
    header = ["Dataset", "Baseline", "Augmented", "Tuned", "Ensemble", "Proposed"]
    items = _items(tmp_path, header, rows)
    assert any(i["title_code"] == "heatmap" for i in items)


@pytest.mark.parametrize("name", ["Er+-", "Er±", "Err +/-", "error ±"])
def test_plus_minus_names_an_error_column(name):
    assert adf.error_kind(name, ["x", "signal"]) == "unknown"


@pytest.mark.parametrize("name", ["Er", "Er3+", "Per +-", "layer +-", "charge +/-"])
def test_other_plus_minus_names_are_not_errors(name):
    assert adf.error_kind(name, ["x", "signal"]) is None
