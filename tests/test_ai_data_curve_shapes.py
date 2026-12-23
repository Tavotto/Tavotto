# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""三种曲线 / 平面数据的首选画法（ADR 0178 修订 2026-12-23）：来回扫描的横轴按行的先后连线（不排序、不取平均）；同一个单位的几条曲线不拆成上下两格；
铺满网格的「两个坐标 + 一个量」画成平面分布图。每条都带一个长得像、但不该被认成它的反例。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401


def table(figs, header, rows):
    (figs / "data").mkdir(exist_ok=True)
    text = "\n".join([",".join(header), *(",".join(f"{v:.6g}" for v in r) for r in rows)]) + "\n"
    (figs / "data" / "t.csv").write_text(text, encoding="utf-8")


def first(client):
    out = propose(client, table="t.csv", render="lazy", understand=False).get_json()
    assert out["kind"] == "candidates", out
    return out, out["items"][0]


def cv_rows(cycles=1):
    up = [i / 20 for i in range(-10, 17)]
    out = []
    for _ in range(cycles):
        out += [
            (x, math.exp(-((x - 0.3) ** 2) * 20), 0.9 * math.exp(-((x - 0.3) ** 2) * 20))
            for x in up
        ]
        out += [
            (x, -math.exp(-((x - 0.1) ** 2) * 20), -0.8 * math.exp(-((x - 0.1) ** 2) * 20))
            for x in up[-2::-1]
        ]
    return out


@pytest.mark.parametrize("cycles", [1, 3])
def test_a_sweep_is_joined_in_row_order_and_verified(project, cycles):
    _m, client, figs, _s = project
    table(figs, ["Potential (V)", "Cycle 1 (mA)", "Cycle 2 (mA)"], cv_rows(cycles))
    out, item = first(client)
    assert item["title_code"] == "line_points"
    assert "line_band" not in [i["title_code"] for i in out["items"]]  # 去程与回程平均会相互抵消
    done = commit(client, out["session"], item["id"]).get_json()
    assert done["data_check"] == "verified", done  # 图上的线与按行先后算出的期望逐点一致
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "by_row=True" in script.read_text(encoding="utf-8")


def test_repeats_and_joined_series_are_not_sweeps():
    one = [()] * 200
    assert not R.sweep_x(one, [1, 1, 1, 2, 2, 2, 3, 3, 3])  # 重复测量
    assert not R.sweep_x(one, [*range(24), *range(24)])  # 两条曲线首尾相接
    assert not R.sweep_x(one, [*range(24)])  # 单向
    assert not R.sweep_x(one, [3, 1, 4, 1, 5, 9, 2, 6, 5, 3, 5, 8])  # 乱序的观测
    assert R.sweep_x(one, [*range(10), *range(8, -1, -1)])


def test_a_named_row_matrix_is_not_a_sweep(tmp_path):
    """「名字 × 数值」的矩阵：某一列的数值碰巧先升后降，也不按行的先后连成闭环；去掉名字列，同样的数就是来回扫描。"""
    wave = [f"{math.sin(i / 6):.4f},{math.cos(i / 6):.4f}" for i in range(1, 27)]
    named = "\n".join(["Dataset,A,B", *(f"Dataset {i:02d},{w}" for i, w in enumerate(wave))])
    roles = SimpleNamespace(cats=[])
    for name, text, want in (("named", named, False), ("bare", "\n".join(["A,B", *wave]), True)):
        path = tmp_path / f"{name}.csv"
        path.write_text(text + "\n", encoding="utf-8")
        assert R._is_sweep(adf.inspect_data_source(path, v2=True), roles, "A") is want


def test_a_sorted_curve_keeps_the_old_script(project):
    _m, client, figs, _s = project
    table(figs, ["time_h", "a_K", "b_K"], [(i, 300 + i, 310 + 2 * i) for i in range(20)])
    out, item = first(client)
    assert commit(client, out["session"], item["id"]).status_code == 200
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    assert "by_row" not in script.read_text(encoding="utf-8")


def peak(x, top):
    return top * math.exp(-(((x - 520) / 40) ** 2))


@pytest.mark.parametrize(
    "names",
    [
        [
            "150 C PL (a.u.)",
            "175 C PL (a.u.)",
            "200 C PL (a.u.)",
            "225 C PL (a.u.)",
        ],  # 列名里写着同一个单位，峰高 1.6
        [
            "film A normalized",
            "film A fit",
            "film B normalized",
            "film B fit",
        ],  # 归一化带噪声，略超 1
    ],
)
def test_curves_of_one_quantity_share_an_axis(project, names):
    _m, client, figs, _s = project
    top = 1.6 if "(a.u.)" in names[0] else 1.04
    table(
        figs,
        ["Wavelength (nm)", *names],
        [(x, peak(x, top), peak(x, 0.9), peak(x, 0.7), peak(x, 0.5)) for x in range(430, 650, 2)],
    )
    out, item = first(client)
    assert item["title_code"] == "line_points"
    assert out["roles"]["y"] == names  # 不拆格，也一条不少


def test_loss_and_accuracy_still_split(project):
    _m, client, figs, _s = project
    table(
        figs,
        ["epoch", "loss", "accuracy"],
        [(i, 2.3 * 0.9**i, 1 - 0.8 * 0.9**i) for i in range(1, 30)],
    )
    _out, item = first(client)
    assert item["title_code"] == "trend_facets"


def grid_rows(nt, nf):
    return [
        (t / 10, 3 + f, math.sin(t / 5) * math.cos(f / 4)) for f in range(nf) for t in range(nt)
    ]


def test_a_full_grid_is_drawn_as_a_map(project):
    _m, client, figs, _s = project
    table(
        figs,
        ["Frequency (Hz)", "Time (s)", "Power (dB)"],
        [(f, t, p) for t, f, p in grid_rows(24, 18)],
    )
    out, item = first(client)
    assert item["title_code"] == "field_map"
    assert (out["roles"]["x"], out["roles"]["y"], out["roles"]["color"]) == (
        "Time (s)",
        ["Frequency (Hz)"],
        "Power (dB)",
    )
    assert commit(client, out["session"], item["id"]).get_json()["data_check"] == "verified"


def test_a_few_levels_or_a_hole_stay_curves(project):
    _m, client, figs, _s = project
    head = ["Time (s)", "Dose (uM)", "Signal"]
    table(figs, head, grid_rows(24, 4))  # 4 个剂量 × 24 个时间点：几条曲线
    assert first(client)[1]["title_code"] != "field_map"
    table(figs, head, grid_rows(24, 18)[:-1])  # 缺一格
    assert first(client)[1]["title_code"] != "field_map"
