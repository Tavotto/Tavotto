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


GRID = [[15, 10, 80, 50], [100, 10, 165, 50], [15, 60, 80, 100], [100, 60, 165, 100]]


def _opposed(a, grades=(1, 5, 4, 2), widths=(75,) * 4):
    scores = {f"axes_{i}": level for i, level in enumerate(grades)}
    sizes = {f"axes_{i}": [w, 45] for i, w in enumerate(widths)}
    return qf.opposing_columns(a, sizes, scores)


def test_independent_diagonal_splits_stay_attached_to_the_same_data():
    a = _analysis(GRID)
    expected = {"axes_0": 1, "axes_1": 1, "axes_2": 0, "axes_3": 0}
    assert _opposed(a) == expected
    a.mains.reverse()
    assert _opposed(a) == expected
    a = _analysis([GRID[2], GRID[3], GRID[0], GRID[1]])
    assert _opposed(a) == expected
    assert _opposed(a, (5, 1, 1, 5)) == {k: 1 - v for k, v in expected.items()}
    assert _opposed(_analysis(MOSAIC), (5, 1, 1, 5)) == {k: 1 - v for k, v in expected.items()}


def test_no_automatic_split_of_authored_or_incomplete_comparisons():
    a = _analysis(GRID)
    for grades in ((), (1, 5, 5), (3, 4, 4, 3), (1, 5, 1, 5), (5, 5, 4, 1)):
        assert _opposed(a, grades) is None
    for widths in ((75, 75), (74, 20, 74, 20), (82, 68, 68, 82)):
        assert _opposed(a, widths=widths) is None
    assert _opposed(_analysis(GRID[:3])) is None
    for attr in ("equal", "projected", "twins", "row_peers"):
        a = _analysis(GRID)
        setattr(a.mains[1], attr, True)
        assert _opposed(a) is None
    for attr in ("shared", "obstacles", "colorbars", "insets", "locked"):
        a = _analysis(GRID)
        setattr(a, attr, True)
        assert _opposed(a) is None
    a = _analysis(GRID)
    a.group_of["axes_3"] = "axes_2"
    assert _opposed(a) is None


def test_diagonal_alignment_keeps_outside_edges_and_rejects_a_reversed_focus():
    a = _analysis([[15, 10, 89, 50], [108, 10, 165, 50], [15, 60, 72, 100], [91, 60, 165, 100]])
    kw = dict(gap=1.5, padding=2.0, classes=_opposed(a, (5, 1, 1, 5)), opposed=True)
    assert qf.check(a, **kw) == []
    # 强弱方向都对，但两列的分隔带已消失。原稿自己给定的分栏则不受此限。
    assert "row_focus" in [issue["metric"] for issue in qf.check(_analysis(MOSAIC), **kw)]
    assert qf.check(_analysis(MOSAIC), **(kw | {"opposed": False})) == []
    a.mains[-1].plot[2] -= 1
    assert "align_right" in [issue["metric"] for issue in qf.check(a, **kw)]
    kw.update(classes=_opposed(a))
    assert "row_focus" in [issue["metric"] for issue in qf.check(a, **kw)]
    assert qf.check(_analysis(GRID), **kw) == []


def _matplotlib_boxes(rects, scale=1):
    return {"figure": [0, 0, 180 * scale, 120 * scale]} | {
        f"axes_{i}": [
            x * scale,
            (120 - bottom) * scale,
            (right - x) * scale,
            (bottom - y) * scale,
        ]
        for i, (x, y, right, bottom) in enumerate(rects)
    }


def test_equal_aspect_repeat_does_not_merge_originally_distinct_columns():
    a = _analysis(SLOPPY)
    a.mains[0].equal = True
    # 第一行等比例轴用满高度后，相邻边界恰巧接近第二行。再排不能凭此改变组别。
    before = [(m.gid, tuple(m.plot)) for m in a.mains]
    for k in (0.25, 1, 3):
        sources = _matplotlib_boxes(MOSAIC, k)
        classes = qf.column_classes(a, sources)
        assert classes == qf.column_classes(_analysis(MOSAIC))
        assert [e["col_class"] for e in qf.solver_input(a, _refs(a), 0, classes)] == [0, 0, 1, 1]
    assert [(m.gid, tuple(m.plot)) for m in a.mains] == before


def test_column_history_requires_a_complete_matching_grid():
    a = _analysis(SLOPPY)
    sources = _matplotlib_boxes(MOSAIC)
    # 普通轴按眼前的摆放。少原值、原图顺序已变或用户移动过一格均不倒回去。
    assert qf.column_classes(a, sources) == qf.column_classes(a)
    a.mains[0].equal = True
    for missing in sources:
        incomplete = {k: v for k, v in sources.items() if k != missing}
        assert qf.column_classes(a, incomplete) == qf.column_classes(a)
    moved = dict(sources)
    moved["axes_2"], moved["axes_3"] = moved["axes_3"], moved["axes_2"]
    assert qf.column_classes(a, moved) == qf.column_classes(a)
    swapped = _matplotlib_boxes(MOSAIC[2:] + MOSAIC[:2])
    assert qf.column_classes(a, swapped) == qf.column_classes(a)


def test_do_not_use_history_to_force_an_authored_split_together():
    a = _analysis(MOSAIC)
    a.mains[0].equal = True
    assert qf.column_classes(a, _matplotlib_boxes(SLOPPY)) == qf.column_classes(a)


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


# ---------------------------------------------------------------------------
# 整图共用的标题、序号对齐、加重的重叠、避让固定的东西（2026-12-26 复核补的）
# ---------------------------------------------------------------------------
def _mains():
    return _analysis(GRID).mains


def test_a_short_title_between_two_columns_belongs_to_the_whole_figure():
    size = (180.0, 120.0)
    # 图中央的短标题只和左列重叠得上：按重叠猜会归给左列，排完就跑到左列底下
    r = [77.0, 110.0, 91.0, 113.0]
    assert qf._side_of(r, _mains()) == ("bottom", ["axes_0", "axes_2"])
    assert qf._whole_figure_side({"figure_label": "supxlabel"}, r, _mains(), size) == "bottom"
    centred = [83.0, 110.0, 97.0, 113.0]
    assert qf._whole_figure_side({}, centred, _mains(), size) == "bottom"  # 手写的 fig.text(0.5, …)
    assert qf._whole_figure_side({}, [40.0, 110.0, 54.0, 113.0], _mains(), size) is None  # 只管左列
    assert (
        qf._whole_figure_side({}, [83.0, 52.0, 97.0, 55.0], _mains(), size) is None
    )  # 夹在两行之间


def test_letters_in_one_column_or_row_must_line_up():
    def judged(xy, **kw):
        a = _analysis(GRID)
        a.label_mode = "move"
        a.labels = [
            qf.Label(gid=f"t{i}", rect=[x, y, x + 2, y + 3], anchor=(0, 0), letter=i, group=f"axes_{i}")
            for i, (x, y) in enumerate(xy)
        ]  # fmt: skip
        return [b["metric"] for b in qf.check(a, gap=1.5, padding=2.0, **kw)]

    even = [(8, 5), (92, 5), (8, 55), (92, 55)]
    assert judged(even, label_grid=True) == []
    # 第二列错开 4 mm：旧判据看不见，新判据要红
    crooked = [(8, 5), (92, 5), (8, 55), (96, 55)]
    assert judged(crooked) == [] and judged(crooked, label_grid=True) == ["label_offset"]
    assert judged([(8, 5), (92, 3.5), (8, 55), (92, 55)], label_grid=True) == ["label_offset"]


def test_an_overlap_that_gets_clearly_worse_counts_as_new():
    k = ("text-overlap", ("a", "b"))
    assert ql._fresh({k: 3.0}, {k: 0.1}) == {k}
    assert ql._fresh({k: 0.12}, {k: 0.1}) == set()  # 渲染取整的抖动
    assert ql._fresh({}, {k: 1.0}) == set()


def test_the_page_moves_down_until_nothing_fixed_is_covered():
    boxes = [[1.5, 1.5, 70, 50], [75, 1.5, 70, 50]]
    assert ql._clear_of(boxes, [], 3.0) == 0.0
    assert ql._clear_of(boxes, [[160, 0, 30, 30]], 3.0) == 0.0
    assert ql._clear_of(boxes, [[0, 0, 40, 30]], 3.0) == 31.5
    assert (
        ql._clear_of(boxes, [[0, 0, 40, 30], [80, 60, 20, 10]], 3.0) == 71.5
    )  # 让开第一个又撞上第二个
