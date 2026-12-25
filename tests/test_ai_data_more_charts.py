# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""按证据换首选图（ADR 0178 修订 2026-12-23）：每条规则一个正例、几个「证据不够就不动」的反例。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tavotto.engine import ai_data_conventions as C
from tests.test_ai_data_forest import ask, codes
from tests.test_ai_data_propose import commit, project  # noqa: F401


def spread(base, n=12, step=0.013):
    """围着 `base` 上下散开、不排序的一组观测。"""
    return [round(base + step * ((i * 7) % 11 - 5), 4) for i in range(n)]


def columns(*cols):
    return [tuple(r) for r in zip(*cols)]


def drawn(client, figs, out):
    done = commit(client, out["session"], out["items"][0]["id"]).get_json()
    assert done["data_check"] == "verified", done
    (path,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    return path.read_text("utf-8")


# ---- 名字
@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("Control", True),
        ("Reference", True),
        ("Baseline U-Net", True),
        ("对照组", True),
        ("WT", True),
        ("Controller speed", False),
        ("Treatise", False),
        ("Time", False),
        ("Temperature", False),
        ("Dose", False),
    ],
)
def test_group_named(name, want):
    assert C.group_named(name) is want


@pytest.mark.parametrize(
    ("cols", "want"),
    [
        (
            ["A | WT", "A | KO", "B | WT", "B | KO"],
            (("A", "WT"), ("A", "KO"), ("B", "WT"), ("B", "KO")),
        ),
        (["A | WT", "A | KO", "B | WT"], None),  # 缺一格
        (["A | WT", "B | WT"], None),  # 只有一个组别
        (["A", "B | WT"], None),
        (["A | WT", "A | WT", "B | WT", "B | KO"], None),
    ],
)
def test_two_factors(cols, want):
    assert C.two_factors(cols) == want


@pytest.mark.parametrize(
    ("cols", "want"),
    [
        (["Subject 01", "Subject 02", "Subject 03", "Subject 04"], True),
        (["小鼠1", "小鼠2", "小鼠3", "小鼠4"], True),
        (["Subject 1", "Subject 2", "Subject 3"], False),
        (["Subject 1", "Mouse 2", "Subject 3", "Subject 4"], False),
        (["Sample 1", "Sample 2", "Sample 3", "Sample 4"], False),
    ],
)
def test_subjects(cols, want):
    assert C.subjects(cols) is want


# ---- 每列是一组
def test_named_columns_are_groups_first(project):
    _m, client, figs, _s = project
    out = ask(
        client,
        figs,
        ["Reference", "Treatment A", "Treatment B"],
        columns(spread(0.8), spread(1.0), spread(1.2)),
    )
    assert codes(out)[0] == "points_mean"
    assert out["roles"]["y"] == ["Reference", "Treatment A", "Treatment B"]
    script = drawn(client, figs, out)
    assert "YLABEL = ''" in script  # 合成的列名不写到图上


@pytest.mark.parametrize(
    ("header", "cols"),
    [
        (["Signal", "Treatment A", "Treatment B"], (0.8, 1.0, 1.2)),  # 第一列没说自己是组
        (["Reference", "Method"], (0.8, 0.82)),  # 两列：同一批样品的两种测法
    ],
)
def test_without_evidence_the_first_column_stays_the_axis(project, header, cols):
    _m, client, figs, _s = project
    out = ask(client, figs, header, columns(*(spread(c) for c in cols)))
    assert not (out["items"][0]["recipe"].get("stack") if "recipe" in out["items"][0] else None)
    assert out["roles"]["x"] == header[0]


def test_sorted_control_column_stays_the_axis(project):
    """名字像组，但整列单调（对照浓度当横轴）：照旧画曲线。"""
    _m, client, figs, _s = project
    xs = [round(0.5 + 0.05 * i, 3) for i in range(12)]
    out = ask(client, figs, ["Control", "A", "B"], columns(xs, spread(0.9), spread(1.0)))
    assert out["roles"]["x"] == "Control"


def test_two_factor_headers_become_grouped_boxes(project):
    _m, client, figs, _s = project
    header = ["None | WT", "None | KO", "LPS | WT", "LPS | KO"]
    out = ask(client, figs, header, columns(*(spread(b) for b in (0.9, 1.0, 1.1, 1.4))))
    assert codes(out)[0] == "box_points"
    script = drawn(client, figs, out)
    assert "STACK_FACTORS = ['None', 'None', 'LPS', 'LPS']" in script
    assert "X = 'condition'" in script and "XLABEL = ''" in script


# ---- 热图
def matrix(rows, cols, scale=lambda j: 1.0):
    return [
        (
            f"Gene {i}",
            *(round(scale(j) * (1 + 0.1 * ((i * 5 + j * 3) % 7)), 3) for j in range(cols)),
        )
        for i in range(rows)
    ]


def test_dense_matrix_is_a_heatmap_first(project):
    _m, client, figs, _s = project
    out = ask(client, figs, ["Gene", *(f"Line {chr(65 + j)}" for j in range(12))], matrix(30, 12))
    assert codes(out)[0] == "heatmap"
    assert "need > room" in drawn(client, figs, out)


@pytest.mark.parametrize(
    ("rows", "cols", "scale"),
    [
        (30, 5, lambda j: 1.0),  # 列不够多
        (8, 12, lambda j: 1.0),  # 行不够多
        (30, 12, lambda j: 1000.0 if j == 3 else 1.0),  # 不是同一种量
    ],
)
def test_smaller_or_mixed_tables_keep_their_first_choice(project, rows, cols, scale):
    _m, client, figs, _s = project
    out = ask(
        client,
        figs,
        ["Gene", *(f"Line {chr(65 + j)}" for j in range(cols))],
        matrix(rows, cols, scale),
    )
    assert codes(out)[0] != "heatmap"


# ---- 堆叠柱的合计误差
PARTS = [("S1", 18, 11, 7, 2.1), ("S2", 20, 14, 9, 2.4), ("S3", 16, 17, 12, 2.2)]


def test_total_error_makes_a_stacked_bar(project):
    _m, client, figs, _s = project
    out = ask(client, figs, ["Sample", "Phase A", "Phase B", "Phase C", "Total_SD"], PARTS)
    assert codes(out)[:2] == ["stacked_bar", "grouped_bar"]
    assert out["roles"]["y"] == ["Phase A", "Phase B", "Phase C"]
    assert "TOTAL_ERR = 'Total_SD'" in drawn(client, figs, out)


@pytest.mark.parametrize(
    ("last", "rows"),
    [
        ("SD", PARTS),  # 没说是合计的误差
        ("Total_SD", [("S1", -18, 11, 7, 2.1), *PARTS[1:]]),  # 有负数，叠不起来
    ],
)
def test_no_stack_without_a_total(project, last, rows):
    _m, client, figs, _s = project
    out = ask(client, figs, ["Sample", "Phase A", "Phase B", "Phase C", last], rows)
    assert "stacked_bar" not in codes(out)


STATS = [
    ("S1", 0.29, 0.24, 0.42, 0.03),
    ("S2", 0.35, 0.31, 0.53, 0.04),
    ("S3", 0.44, 0.39, 0.71, 0.05),
]


@pytest.mark.parametrize(
    ("cols", "stacks"),
    [
        (["Layer_A_nm", "Layer_B_nm", "Layer_C_nm"], True),
        (["Mean_Ra_nm", "Median_Ra_nm", "P95_Ra_nm"], False),  # 同一批数据的三个统计量
        (["Cu", "Ag", "Au"], False),  # 名字说不清是不是一个整体的几个部分
        (["Layer 1 roughness", "Layer 2 roughness", "Layer 3 roughness"], False),
    ],
)
def test_only_parts_of_one_whole_are_added_up(project, cols, stacks):
    """同单位、有 `Total_SD` 都不证明几列可以相加（外部 QA 2026-12-24）：说不清就并排画，也不把误差锚在虚构的合计上。"""
    _m, client, figs, _s = project
    out = ask(client, figs, ["Sample", *cols, "Total_SD"], STATS)
    assert codes(out) == (["stacked_bar", "grouped_bar"] if stacks else ["grouped_bar"])
    assert out["roles"]["y"] == cols
    assert ("TOTAL_ERR" in drawn(client, figs, out)) is stacks


def test_statistics_that_happen_to_sum_to_100_are_not_stacked(project):
    _m, client, figs, _s = project
    rows = [("S1", 50, 30, 20), ("S2", 40, 35, 25), ("S3", 45, 30, 25)]
    out = ask(client, figs, ["Sample", "Mean (%)", "Median (%)", "P95 (%)"], rows)
    assert "stacked_bar" not in codes(out)
    kept = ask(client, figs, ["Sample", "Q1 (%)", "Q2 (%)", "Q3 (%)"], rows)
    assert "stacked_bar" in codes(kept), "四个季度可以相加"


@pytest.mark.parametrize(
    ("names", "want"),
    [
        (["Phase A", "Phase B"], True),
        (["Sand fraction (%)", "Silt fraction (%)", "Clay fraction (%)"], True),
        (["第一层厚度 (nm)", "第二层厚度 (nm)"], True),
        (["Mean phase A", "Mean phase B"], True),
        (["Phase A mean", "Phase A median"], False),
        (["Rep 1", "Rep 2"], False),
        (["p1 fraction", "p2 fraction", "p3 fraction"], True),
        (["相对湿度", "相关系数"], False),
        (["Phase A", "Lignin"], False),
    ],
)
def test_names_that_say_parts(names, want):
    assert C.additive_parts(names, ("nm", "pct")) is want


# ---- 对象轨迹、0 线、相量图
def test_every_subject_gets_a_line(project):
    _m, client, figs, _s = project
    header = ["Visit", *(f"Subject {i:02d}" for i in range(1, 15))]
    rows = [(v, *(round(0.5 + 0.02 * i + 0.06 * v, 3) for i in range(14))) for v in range(4)]
    out = ask(client, figs, header, rows)
    assert codes(out)[0] == "line_units"
    assert out["roles"]["y"] == header[1:]
    assert "keys = []" in drawn(client, figs, out)


@pytest.mark.parametrize(("low", "line"), [(-1.1, True), (0.1, False)])
def test_zero_line_only_when_signs_differ(project, low, line):
    _m, client, figs, _s = project
    rows = [("a", 1.2), ("b", 0.8), ("c", 0.5), ("d", 0.3), ("e", 0.2), ("f", low)]
    out = ask(client, figs, ["Pathway", "Score"], rows)
    assert codes(out)[0] == "ranking_points"
    assert ("label='_zero'" in drawn(client, figs, out)) is line


@pytest.mark.parametrize(("top", "phasor"), [(0.4, True), (3.0, False)])
def test_phasor_needs_values_inside_the_circle(project, top, phasor):
    _m, client, figs, _s = project
    rows = [
        (g, round(c + 0.01 * ((i * 7) % 5), 3), round(top - 0.01 * ((i * 3) % 7), 3))
        for g, c in (("A", 0.3), ("B", 0.6))
        for i in range(12)
    ]
    out = ask(client, figs, ["FLIM ROI", "G", "S"], rows)
    assert ("label='_semicircle'" in drawn(client, figs, out)) is phasor


def test_two_letters_alone_are_not_a_phasor_plot(project):
    """`G`、`S` 也可能是增长与存活评分（外部 QA 2026-12-24）：没有写明相量 / 荧光寿命就不画半圆，与写全名时同一种推荐。"""
    _m, client, figs, _s = project
    rows = [
        (g, round(c + 0.01 * ((i * 7) % 5), 3), round(0.4 - 0.01 * ((i * 3) % 7), 3))
        for g, c in (("A", 0.3), ("B", 0.6))
        for i in range(12)
    ]
    short = ask(client, figs, ["Group", "G", "S"], rows)
    assert "_semicircle" not in drawn(client, figs, short)
    assert codes(short) == codes(
        ask(client, figs, ["Group", "Growth_score", "Survival_score"], rows)
    )


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("cells_FLIM.csv", True),
        ("phasor", True),
        ("荧光寿命", True),
        ("film_scores.csv", False),
        (None, False),
    ],
)
def test_who_says_phasor(name, want):
    assert C.phasor("G", "S", ("Group", name)) is want


def test_phasor_keeps_points_above_the_semicircle_in_view(project):
    _m, client, figs, _s = project
    rows = [
        (g, round(c + 0.01 * (i % 5), 3), round(0.8 - 0.01 * (i % 7), 3))
        for g, c in (("A", 0.3), ("B", 0.6))
        for i in range(12)
    ]
    script = drawn(client, figs, ask(client, figs, ["FLIM ROI", "G", "S"], rows))
    assert "label='_semicircle'" in script and "ylim=(0, top)" in script
    ys = [r[2] for r in rows]
    pairs = lambda d, p, g: ([r[1] for r in rows], ys)  # noqa: E731
    scope = {"d": None, "panels": [None], "groups": ["A", "B"], "relationship_pairs": pairs}
    scope["tp"] = SimpleNamespace(relationship_pairs=pairs)  # 生成的脚本经辅助模块调用
    exec(next(ln.strip() for ln in script.splitlines() if ln.strip().startswith("top = ")), scope)
    assert scope["top"] > max(ys)


def test_a_chosen_wide_layout_is_not_reread_as_trajectories(project):
    _m, client, figs, _s = project
    header = ["Visit", *(f"Subject {i:02d}" for i in range(1, 5))]
    rows = [(v, *(round(1.0 + 0.1 * i + 0.3 * v, 3) for i in range(4))) for v in range(6)]
    out = ask(client, figs, header, rows, answers={"wide": "groups"})
    assert codes(out)[0] != "line_units"  # 备选里的那张可以留着，只是不抢首选
