"""图内排版的列组（ADR 0199 2026-12-25 修订）：原图各行宽窄本来就不同的，不强行逐列对齐。"""

from tavotto.engine import quicklayout as ql, quicklayoutfig as qf


def _analysis(rects):
    mains = [qf.MainAxes(gid=f"axes_{i}", plot=list(r), ink=list(r), equal=False) for i, r in enumerate(rects)]  # fmt: skip
    return qf.Analysis(
        size=(180.0, 120.0),
        mains=mains,
        colorbars=[],
        shared=[],
        labels=[],
        obstacles=[],
        label_mode="canvas",
        group_of={m.gid: m.gid for m in mains},
    )


#: 上一行左宽右窄、下一行左窄右宽
MOSAIC = [[10, 10, 110, 50], [120, 10, 170, 50], [10, 60, 60, 110], [70, 60, 170, 110]]
#: 2×2，下一行手摆歪了 6 mm
SLOPPY = [[10, 10, 85, 50], [95, 10, 170, 50], [10, 60, 91, 110], [101, 60, 170, 110]]


def _refs(a):
    return {m.gid: m.gid for m in a.mains}


def test_rows_with_different_splits_get_their_own_class():
    c = qf.column_classes(_analysis(MOSAIC))
    assert c["axes_0"] == c["axes_1"] != c["axes_2"] == c["axes_3"]


def test_slightly_crooked_rows_are_still_meant_to_line_up():
    assert set(qf.column_classes(_analysis(SLOPPY)).values()) == {0}


def test_check_compares_columns_only_inside_a_class():
    a = _analysis(MOSAIC)
    kw = {"gap": 1.5, "padding": 2.0}
    assert [b["metric"] for b in qf.check(a, **kw)] == ["align_left"]  # 组件没回执：照旧逐列对齐
    assert qf.check(a, **kw, classes=qf.column_classes(a)) == []
    crooked = _analysis(SLOPPY)
    assert "align_left" in [
        b["metric"] for b in qf.check(crooked, **kw, classes=qf.column_classes(crooked))
    ]


def test_solver_input_carries_the_class_only_when_given():
    a = _analysis(MOSAIC)
    assert all("col_class" not in x for x in qf.solver_input(a, _refs(a)))
    sent = qf.solver_input(a, _refs(a), 0.0, qf.column_classes(a))
    assert [x["col_class"] for x in sent] == [0, 0, 1, 1]


def _m(*sizes):
    return {
        "elements": [
            {"gid": f"axes_{i}.xlabel", "role": "axis_label", "editable": [{"prop": "fontsize", "value": v}]}
            for i, v in enumerate(sizes)
        ]
    }  # fmt: skip


def test_downscale_stops_at_body_text_size_and_leaves_normal_figures_alone():
    assert ql._downscale_factor(_m(28, 24, 24), 686, 150) == 7 / 24
    assert ql._downscale_factor(_m(60, 60), 686, 150) == 150 / 686  # 字很大：缩到目标宽度为止
    assert ql._downscale_factor(_m(7, 7, 6), 183, 80) == 1.0  # 字号本来就正常：不缩
    assert ql._downscale_factor(_m(24), 140, 150) == 1.0  # 图幅本来就不大
    assert ql._downscale_factor({"elements": []}, 686, 150) == 1.0
