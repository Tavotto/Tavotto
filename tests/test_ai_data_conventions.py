# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""领域画法惯例（ADR 0178 修订 2026-12-23，`engine/ai_data_conventions.py`）：名字明确才认，每条都带长得像的反例；提交后逐点核对得上。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_conventions as C
from tests.test_ai_data_err_column import candidates, codes as picked
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401


@pytest.mark.parametrize(
    ("x", "ys", "want"),
    [
        ("Binding Energy (eV)", ["Counts"], True),
        ("结合能 (eV)", ["强度"], True),
        ("Kinetic Energy (eV)", ["Counts"], False),
        ("Energy (eV)", ["mu(E)"], False),
        ("Chemical shift (ppm)", ["Intensity"], True),
        ("ppm", ["Intensity"], False),  # 也可能是浓度
        ("Wavenumber (cm^-1)", ["Transmittance (%)"], True),
        ("波数 (cm-1)", ["吸光度"], True),
        ("Wavenumber (cm-1)", ["Intensity"], False),  # 说不清是红外还是拉曼
        ("Raman shift (cm-1)", ["Intensity"], False),
        ("Wavelength (nm)", ["Absorbance"], False),
    ],
)
def test_reversed_axis_needs_a_clear_name(x, ys, want):
    assert C.reversed_x(x, ys) is want


@pytest.mark.parametrize(
    ("x", "y", "want"),
    [
        ("Zreal (ohm)", "Zimag (ohm)", True),
        ("Z' (Ω)", "Z'' (Ω)", True),
        ("Z' (Ω)", "-Z'' (Ω)", True),
        ("Re(Z)", "-Im(Z)", True),
        ("Z''", "Z'", False),
        ("Zone", "Zinc", False),
        ("Real time (s)", "Image count", False),
    ],
)
def test_nyquist_names(x, y, want):
    assert C.nyquist(x, [y]) is want


def test_the_sign_is_only_flipped_when_it_is_missing():
    assert C.negated_imag("Zreal", ["Zimag"], [-1.0, -2.0, None])
    assert not C.negated_imag("Zreal", ["Zimag"], [1.0, 2.0])  # 多半已经取过负
    assert not C.negated_imag("Zreal", ["-Zimag"], [-1.0, -2.0])


def test_side_columns():
    assert C.not_curves(
        "Wavelength (nm)", ["Absorbance", "Photon energy (eV)", "Tauc value", "Band gap (eV)"]
    ) == ("Photon energy (eV)", "Tauc value", "Band gap (eV)")
    assert C.not_curves("Photon energy (eV)", ["Tauc value", "Tauc fit"]) == ()
    assert C.not_curves("Predicted probability", ["Observed fraction", "Bin count"]) == (
        "Bin count",
    )
    assert C.not_curves("Time (h)", ["Observed", "Count"]) == ()


def table(figs, header, rows):
    (figs / "data").mkdir(exist_ok=True)
    text = "\n".join([",".join(header), *(",".join(f"{v:.6g}" for v in r) for r in rows)]) + "\n"
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")


def drawn(client, figs):
    """出备选 → 提交首选 → (备选码, 画的列, 脚本文本)；提交必须逐点核对得上。"""
    out = propose(client, table="t.csv", render="lazy", understand=False).get_json()
    assert out["kind"] == "candidates", out
    item = out["items"][0]
    done = commit(client, out["session"], item["id"]).get_json()
    assert done["data_check"] == "verified", done
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    return [i["title_code"] for i in out["items"]], out["roles"]["y"], script.read_text("utf-8")


def test_a_binding_energy_axis_runs_high_to_low(project):
    _m, client, figs, _s = project
    rows = [(280 + i / 5, 100 + 500 * math.exp(-(((i / 5) - 5) ** 2))) for i in range(60)]
    table(figs, ["Binding Energy (eV)", "Counts"], rows)
    _codes, _y, script = drawn(client, figs)
    assert "invert_xaxis" in script


def test_an_ordinary_curve_gets_none_of_it(project):
    _m, client, figs, _s = project
    table(figs, ["time_h", "signal_mV"], [(i, 5 + i * 0.5) for i in range(20)])
    _codes, _y, script = drawn(client, figs)
    for word in ("invert_xaxis", "set_aspect", "identity_line", "negate", "set_ylim"):
        assert word not in script


@pytest.mark.parametrize("sign", [1, -1])
def test_an_impedance_arc(project, sign):
    _m, client, figs, _s = project
    arc = [(12 - 10 * math.cos(a / 10), sign * 10 * math.sin(a / 10)) for a in range(1, 31)]
    table(figs, ["Zreal (ohm)", "Zimag (ohm)"], arc)
    codes, _y, script = drawn(client, figs)
    assert codes == ["line_points"]  # 弧线不配回归直线
    assert "set_aspect('equal'" in script
    assert ("negate=True" in script) is (sign < 0)
    assert ("'−Zimag (ohm)'" in script) is (sign < 0)


def test_roc_has_the_chance_line(project):
    _m, client, figs, _s = project
    fpr = [0, 0.05, 0.1, 0.2, 0.4, 0.7, 1]
    table(figs, ["FPR", "Model A", "Model B"], [(f, f**0.3, f**0.5) for f in fpr])
    assert "'identity_line'" in drawn(client, figs)[2]


def test_a_cumulative_share_is_not_a_roc(project):
    _m, client, figs, _s = project
    t = [i / 20 for i in range(21)]
    table(figs, ["Relative depth", "Model A", "Model B"], [(f, f**0.3, f**0.5) for f in t])
    assert "'identity_line'" not in drawn(client, figs)[2]


def test_calibration_leaves_the_bin_count_out(project):
    _m, client, figs, _s = project
    rows = [(i / 10, (i / 10) ** 1.1, 200 - 10 * i) for i in range(1, 10)]
    table(figs, ["Predicted probability", "Observed fraction", "Bin count"], rows)
    _codes, y, script = drawn(client, figs)
    assert y == ["Observed fraction"] and "'identity_line'" in script


def test_decision_curves_share_one_panel_and_keep_every_point(project):
    _m, client, figs, _s = project
    rows = [(p / 20, 0.25 - p / 90, 0.25 - p / 70, 0.25 - (p / 12) ** 2, 0) for p in range(16)]
    table(figs, ["Threshold", "Model A", "Model B", "Treat all", "Treat none"], rows)
    codes, y, script = drawn(client, figs)
    assert codes[0] == "line_points" and len(y) == 4 and "set_ylim" in script


def test_naming_a_side_column_still_draws_it(project):
    _m, client, figs, _s = project
    # 两列 Tauc 值：Tauc 图（`ai_data_special`）认不准，照旧只画对着波长的那一列
    rows = [(300 + 5 * i, 1 - i / 40, 4 - i / 20, i**1.5, i**1.4) for i in range(30)]
    header = ["Wavelength (nm)", "Absorbance", "Photon energy (eV)", "Tauc value", "Tauc value 2"]
    table(figs, header, rows)
    assert drawn(client, figs)[1] == ["Absorbance"]
    out = propose(
        client,
        table="t.csv",
        render="lazy",
        understand=False,
        answers={"x": "Photon energy (eV)", "y": "Tauc value"},
    ).get_json()
    assert out["roles"]["y"] == ["Tauc value"]


def test_picking_absorbance_leaves_the_tauc_figure(project):
    """认得出的表首选 Tauc 图（ADR 0178 修订 2026-12-23）；右栏改选波长与吸光度就回到常规画法。"""
    _m, client, figs, _s = project
    rows = [(300 + 5 * i, 1 - i / 40, 4 - i / 20, i**1.5) for i in range(30)]
    table(figs, ["Wavelength (nm)", "Absorbance", "Photon energy (eV)", "Tauc value"], rows)
    assert drawn(client, figs)[0] == ["tauc"]
    out = propose(
        client,
        table="t.csv",
        render="lazy",
        understand=False,
        answers={"x": "Wavelength (nm)", "y": "Absorbance"},
    ).get_json()
    assert out["roles"]["y"] == ["Absorbance"]
    assert "tauc" not in [i["title_code"] for i in out["items"]]


@pytest.mark.parametrize(
    ("ys", "want"),
    [
        (["A", "A Fit", "B", "B Fit"], {1: 0, 3: 2}),
        (["a_nm", "a_nm_fit"], {1: 0}),
        (["样品A", "样品A拟合"], {1: 0}),
        (["PL (96 ns)", "PL (96 ns) Fit"], {1: 0}),
        (["Raw Counts", "Fit Envelope"], {}),
        (["Pro", "Profit"], {}),
        (["Signal", "Fit"], {}),
    ],
)
def test_fit_pairs(ys, want):
    assert C.fit_pairs(ys) == want


@pytest.mark.parametrize(
    ("ys", "want"),
    [
        (["200 C PL", "150 C PL", "175 C PL"], [2, 0, 1]),
        (["0 mM", "10 mM", "2 mM"], [0, 2, 1]),
        (["150 C PL", "175 C PL"], None),  # 两条用不着渐变
        (["Sample 1", "Sample 2", "Sample 3"], None),
        (["Cycle 1 (mA)", "Cycle 2 (mA)", "Cycle 3 (mA)"], None),
        (["PL (96 ns)", "PL (54 ns)", "PL (31 ns)"], None),  # 括号里是拟合出的寿命，不是条件
        (["150 C PL", "175 C PL", "200 K PL"], None),
        (["150 C PL", "175 C Abs", "200 C PL"], None),
    ],
)
def test_ordered_series(ys, want):
    assert C.ordered_series(ys) == want


@pytest.mark.parametrize("n", range(2, 9))
def test_the_ramp_gets_lighter_step_by_step(n):
    def lum(h):
        c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    got = [lum(h) for h in C.ramp(n)]
    assert got == sorted(got) and len(set(got)) == n
    if n <= 5:
        assert 1.05 / (got[-1] + 0.05) >= 3


@pytest.mark.parametrize(
    ("ys", "want"),
    [
        (
            ["150 C PL Intensity (a.u.)", "175 C PL Intensity (a.u.)"],
            ("PL Intensity (a.u.)", ["150 C", "175 C"]),
        ),
        (["Reference Counts", "Modified A Counts"], ("Counts", ["Reference", "Modified A"])),
        (["Imaging model", "Clinical model"], None),  # model 不是量
        (["Sample A (mA cm-2)", "Sample B (mA cm-2)"], None),  # 只有单位相同，不写标题（#2944）
        (["Cycle 1 (mA)", "Cycle 2 (mA)"], None),
        (["A Intensity (a.u.)", "B Intensity (V)"], None),
        (["Intensity (a.u.)", "B Intensity (a.u.)"], ("Intensity (a.u.)", None)),  # 短名会变空
    ],
)
def test_shared_quantity(ys, want):
    got = C.shared_quantity(ys)
    assert got == (want and (want[0], want[1] or ys))


def test_measured_points_and_their_fit_are_drawn_and_verified(project):
    _m, client, figs, _s = project
    rows = [(t, math.exp(-t / 30) + 0.02 * (-1) ** t, math.exp(-t / 30)) for t in range(0, 60, 3)]
    table(figs, ["time_ns", "film A", "film A Fit"], rows)
    codes, y, script = drawn(client, figs)
    assert codes[0] == "line_points" and y == ["film A", "film A Fit"]
    assert "DRAW = ['points', 'line']" in script
    assert "PALETTE = ['#0072B2', '#0072B2']" in script


def test_a_temperature_series_is_coloured_in_order(project):
    _m, client, figs, _s = project
    rows = [
        (400 + 2 * i, *(math.exp(-(((i - 50) / 20) ** 2)) * k for k in (3, 2, 1)))
        for i in range(100)
    ]
    table(figs, ["Wavelength (nm)", *(f"{t} C Intensity (a.u.)" for t in (150, 175, 200))], rows)
    _codes, _y, script = drawn(client, figs)
    assert f"PALETTE = {C.ramp(3)!r}" in script
    assert (
        "YLABEL = 'Intensity (a.u.)'" in script
        and "YLABELS = ['150 C', '175 C', '200 C']" in script
    )


def test_an_impedance_table_judged_as_two_measurements_still_gets_a_scatter(tmp_path):
    """横轴判为测量值（`x_measure`）时折线拿掉；回归直线本来就不配阻抗谱——仍要留一张散点，不能零备选。"""
    arc = [(12 - 10 * math.cos(a / 10), 10 * math.sin(a / 10)) for a in range(1, 31)]
    rows = [["Zreal", "Zimag"], *([round(a, 3), round(b, 3)] for a, b in arc)]
    res = candidates(tmp_path, rows, picks={"y": "Zimag", "x_measure": "Zreal"})
    assert picked(res) == ["scatter"]


@pytest.mark.parametrize(
    "units, ylabel, names",
    [
        ("s,mA,mA", "Current (mA)", ["A", "B"]),
        ("s,mA,", "Current", ["A (mA)", "B"]),
    ],
)
def test_short_legend_names_keep_the_units_row(project, units, ylabel, names):
    _m, client, figs, _s = project
    (figs / "data").mkdir(exist_ok=True)
    lines = ["Time,A Current,B Current", units, *(f"{t},{t + 1},{2 * t + 3}" for t in range(12))]
    (figs / "data" / "t.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    _codes, _y, script = drawn(client, figs)
    assert f"YLABEL = {ylabel!r}" in script
    assert f"YLABELS = {names!r}" in script
