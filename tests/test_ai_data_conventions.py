# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""领域画法惯例（ADR 0178 修订 2026-12-23，`engine/ai_data_conventions.py`）：名字明确才认，每条都带长得像的反例；提交后逐点核对得上。"""

from __future__ import annotations

import math

import pytest

from tavotto.engine import ai_data_conventions as C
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
    rows = [(300 + 5 * i, 1 - i / 40, 4 - i / 20, i**1.5) for i in range(30)]
    table(figs, ["Wavelength (nm)", "Absorbance", "Photon energy (eV)", "Tauc value"], rows)
    assert drawn(client, figs)[1] == ["Absorbance"]
    out = propose(
        client,
        table="t.csv",
        render="lazy",
        understand=False,
        answers={"x": "Photon energy (eV)", "y": "Tauc value"},
    ).get_json()
    assert out["roles"]["y"] == ["Tauc value"]
