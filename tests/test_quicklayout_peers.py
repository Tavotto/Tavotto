"""比较图按坐标轴身份和真实绘图区验收，不能拿短号的连续性代替几何。"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from tavotto.engine import (
    layoutdemand,
    layoutflow,
    layoutpeers,
    quicklayout as q,
    quicklayoutfig as fig,
)
from test_quicklayout_flow import ORIGINAL, H, W, paper
from test_quicklayout_fonts import _el
from test_quicklayout_frame import field
from test_quicklayout_script_labels import _panel
from test_quicklayout_trace_spacing import chart

GIDS = tuple(f"axes_{i}" for i in range(6))
SIZES = {g: (40.0, 40.0) for g in GIDS}
SENSE = (5, 4, 4, 5, 4, 5)
PROFILE = (4, 17, 21, 0, 20, 19, 1, 6)


def facts():
    return layoutdemand.Demand(
        5,
        readouts={g: [5, 0, 0, 0] for g in GIDS},
        comparison=dict(zip(GIDS, SENSE, strict=True)),
        patterns={g: PROFILE for g in GIDS},
        spacing={g: (0, 27, 9, 6) for g in GIDS},
    )


def labels(m, pairs):
    for g, (x, y) in zip(GIDS, pairs, strict=True):
        for d, title in zip("xy", (x, y), strict=True):
            m["elements"].append(
                dict(
                    role="axis_label",
                    gid=f"{g}.{d}label",
                    editable=[dict(prop="text", value=title)],
                )
            )
    return m


def measured(pairs):
    return labels(paper(), pairs)


def identify(m, d=None, sizes=SIZES):
    return layoutpeers.identify(fig.analyze(m), m, sizes, d or facts())


def test_comparisons_use_units_scales_and_direction_without_requiring_equal_series_counts():
    pairs = [
        ("Time (s)", "Signal (mV)"),
        (" Time   (s) ", "Signal (mV)"),
        ("Time (s)", "Signal (MV)"),
        ("Time (s)", "Signal (mV)"),
        ("Time (s)", "Signal (mV)"),
        ("Time (s)", "Signal (mV)"),
    ]
    m = measured(pairs)
    field(m["elements"][4], "xscale")["value"] = "log"
    field(m["elements"][5], "xlim")["value"] = [0, 8]
    field(m["elements"][5], "invert_x")["value"] = False
    d = facts()
    d.readouts[GIDS[1]] = [2, 0, 0, 0]
    d.readouts[GIDS[-1]] = [0, 0, 1, 0]
    assert identify(m, d) == ((GIDS[0], GIDS[1], GIDS[5]),)
    assert identify(m, layoutdemand.Demand()) == ()


def test_match_kind_and_units_when_names_differ_but_not_a_different_range_or_role():
    m = measured(
        [
            ("x", name)
            for name in (
                "Left (s)",
                "Right (s)",
                "Third (s)",
                "Fourth (s)",
                "Fifth (s)",
                "Sixth (ms)",
            )
        ]
    )
    field(m["elements"][3], "ylim")["value"] = [0.25, 2.0]
    d = facts()
    d.readouts[GIDS[3]] = [0, 2, 0, 0]
    d.comparison[GIDS[4]] = 1
    assert identify(m, d) == (GIDS[:2],)
    d.readouts[GIDS[1]] = [0, 0, 0, 0]
    assert identify(m, d) == ()


def test_fields_and_mutually_incompatible_locked_shapes_do_not_merge():
    m = measured([("x", "y")] * 6)
    for elt in m["elements"][1:7]:
        field(elt, "aspect")["value"] = "1.0"
    sizes = {g: (40.0, 40.0 if i < 4 else 20.0) for i, g in enumerate(GIDS)}
    d = facts()
    for g in GIDS[:2]:
        d.readouts[g] = [0, 0, 0, 1]
    assert identify(m, d, sizes) == (GIDS[:2], GIDS[2:4], GIDS[4:])


def test_same_measure_is_a_soft_link_between_groups_not_a_common_size():
    xy = [("Time (s)", "Signal (mV)")] * 3 + [("Frequency (Hz)", "Signal (mV)")] * 3
    m = measured(xy)
    d = facts()
    groups = identify(m, d)
    assert groups == (GIDS[:3], GIDS[3:])
    assert layoutpeers.related(groups, m, d) == (GIDS,)
    assert layoutpeers.neighbors(groups, d) == ()
    for g in (GIDS[0], GIDS[2]):
        del d.patterns[g]
        d.readouts[g] = [0, 0, 1, 0]
    assert layoutpeers.neighbors(groups, d) == ((GIDS[0], GIDS[2]),)
    other = measured(xy[:3] + [("Frequency (Hz)", "Power (mW)")] * 3)
    assert not layoutpeers.related(groups, other, d)


@pytest.mark.parametrize(
    "bad", [None, (), [4] * 7, [4] * 9, [4] * 7 + [True], [0] * 7 + [-1], [0] * 7 + [33], [0.0] * 8]
)
def test_bad_profile_does_not_drop_valid_spacing_or_change_old_mode(bad):
    m, hint = chart()
    hint["profile"] = bad
    axes = q._main_axes(m)
    d = layoutdemand.measure(m, axes, spacing=True, comparing=True)
    assert not d.patterns and d.spacing[GIDS[0]] == tuple(hint["spacing"])
    hint["profile"] = list(PROFILE)
    assert not layoutdemand.measure(m, axes, spacing=True, readouts=True).patterns
    assert not layoutdemand.measure(m, axes, spacing=True).comparison
    assert layoutdemand.measure(m, axes, spacing=True, comparing=True).patterns == {
        GIDS[0]: PROFILE
    }
    hint["members"][0] = "axes_9.other"
    assert not layoutdemand.measure(m, axes, spacing=True, comparing=True).patterns


def reordered(seq, m=None):
    a = fig.analyze(m or paper())
    selected = {}
    for slot, index in enumerate(seq):
        current = a.mains[index]
        selected[current.gid] = a.mains[slot].plot
    for x in a.mains:
        x.plot = selected[x.gid]
    return a


def test_a_two_dimensional_block_requires_true_contacts_and_preserves_singles():
    rows = [list(GIDS[:3]), list(GIDS[3:])]
    groups = [GIDS[:3]]

    def valid(seq):
        return layoutpeers.gathered(rows, fig.layout_of(reordered(seq).mains), groups)

    # L 形紧邻，两种一维阅读顺序都不能描述。
    assert valid([3, 0, 1, 4, 5, 2])
    assert not valid([3, 0, 1, 2, 4, 5])
    assert not valid([5, 0, 1, 4, 3, 2])
    assert not layoutpeers._connected(
        {m.gid: m.plot for m in fig.analyze(paper()).mains}, (GIDS[0], GIDS[2])
    )


def test_matching_uses_both_sides_even_when_area_is_exact():
    a = fig.analyze(paper())
    assert layoutpeers.same_size(a.mains, [GIDS], 0.05)
    for width, height in ((40.0, 40.1), (40.1, 40.0)):
        a.mains[0].plot = [10.0, 10.0, 10.0 + width, 10.0 + height]
        assert not layoutpeers.same_size(a.mains, [GIDS], 0.05)
    a.mains[0].plot = [10.0, 10.0, 42.0, 60.0]
    assert not layoutpeers.same_size(a.mains, [GIDS], 0.05)
    assert not layoutpeers.same_size(a.mains, [(GIDS[1], "axes_8")], 0.05)


def test_column_breaks_must_keep_a_common_horizontal_reading_interval():
    rects = list(ORIGINAL)
    rects[1] = (65, 10, 40, 31)
    rects[4] = (65, 61, 40, 49)
    a = fig.analyze(paper(rects))
    assert [[v.gid for v in row] for row in layoutpeers.columns(a.mains, 0.05)] == [
        list(GIDS[:3]),
        list(GIDS[3:]),
    ]
    # 两列外边齐平，第二层上下错开，不能按行顺读。
    rects = [
        (10, 10, 55, 16),
        (10, 35, 55, 15),
        (10, 60, 55, 50),
        (100, 10, 55, 50),
        (100, 70, 55, 15),
        (100, 94, 55, 16),
    ]
    assert layoutpeers.columns(fig.analyze(paper(rects)).mains, 0.05) is None


def test_author_labels_cannot_be_reassigned_for_a_new_block():
    order = [1, 0, 2, 3, 4, 5]
    groups = (GIDS[:2], GIDS[2:])
    for titles in (True, False):
        m = paper(titles=titles)
        a = fig.analyze(m)
        source = layoutflow.source(a, m, {}, SIZES, facts().comparison, flexible=True, peers=groups)
        assert source and source.measure(a, m, matched=True)
        assert bool(source.measure(reordered(order, m), m, matched=True)) is not titles


def invoke(monkeypatch, requests, *, enabled=True, wrong=False, titled=False, numbered=False):
    monkeypatch.setattr(q, "licensed", lambda: True)

    def demand(*args, **kw):
        return facts() if kw.get("comparing") else layoutdemand.Demand(5)

    monkeypatch.setattr(layoutdemand, "measure", demand)
    # 六张轴名相同（没有能标定身份的文字）；后三张是对数横轴，另成一组
    drawn = measured([("time (s)", "private (V)")] * 6)
    for el in drawn["elements"][4:7]:
        field(el, "xscale")["value"] = "log"
    p = _panel("script", drawn)
    draw = p.render

    def render(patches):
        result = draw(patches)
        if titled:
            for i, gid in enumerate(GIDS):
                result["manifest"]["elements"].append(
                    dict(
                        role="title",
                        gid=gid + ".title",
                        editable=[dict(prop="text", value=f"{i} h")],
                    )
                )
        for op in patches:
            if op["prop"] == "position":
                x, y, w, h = op["value"]
                ax = next(e for e in result["manifest"]["elements"] if e["gid"] == op["gid"])
                ax["bbox"] = [x, 1 - y - h, w, h]
        return result

    p.render = render

    def solver(payload):
        requests.append(deepcopy(payload))
        active = bool(payload.get("compare_groups"))
        ops = [dict(op="figure.size", ref="f", w=W, h=H)]
        seq = [1, 0, 2, 3, 4, 5] if active else range(6)
        for j, (i, (x, y, w, h)) in enumerate(zip(seq, ORIGINAL, strict=True)):
            axis = payload["axes"][i]
            ops.append(
                dict(
                    op="axes.position",
                    ref="f",
                    element_ref=axis["ref"],
                    x=x / W,
                    y=y / H,
                    w=w / W,
                    h=h / H,
                )
            )
            if wrong and active and j < 2:
                x = ORIGINAL[1 - j][0]
            ops.append(dict(op="label.place", ref="f", x=x, y=y - 6))
        return dict(ops=ops, flow_layout=active, matched_flow=active, col_class=True)

    caps = {q.CAP_SOLO}
    if enabled:
        caps.add(layoutflow.CAP_COMPARE)
    return q.plan_figure(
        p,
        page={"w": W, "h": H},
        target="page",
        profile={},
        label_pt=8,
        solver=solver,
        pro_caps=frozenset(caps),
        fix_spec=False,
        numbered=numbered,
    )


def test_feature_negotiation_and_anonymous_protocol(monkeypatch):
    for enabled in (False, True):
        requests = []
        assert len(invoke(monkeypatch, requests, enabled=enabled)["labels"]) == 6
        assert requests
        for req in requests:
            assert not any(
                t in json.dumps(req)
                for t in ("time (s)", "private", "axes_", "sample.py", "script", "xlim")
            )
            assert ("compare_groups" in req) == enabled
            assert ("related_groups" in req) == enabled
            assert all(("comparison_profile" in a) == enabled for a in req["axes"])
            if enabled:
                assert req["compare_groups"] == [["e1", "e2", "e3"], ["e4", "e5", "e6"]]
                assert req["related_groups"] == [["e1", "e2", "e3", "e4", "e5", "e6"]]
                assert all(a["comparison_profile"] == list(PROFILE) for a in req["axes"])


@pytest.mark.parametrize("why", ["titled", "numbered"])
def test_plots_that_must_stay_align_but_never_trade_places(monkeypatch, why):
    requests = []
    invoke(monkeypatch, requests, **{why: True})
    first = requests[0]
    assert first["keep_order"] is True and first["compare_groups"]
    assert "neighbor_groups" not in first and "related_groups" not in first
    # 求解器仍给出换位结果时，宿主不接受，退回基线排法
    assert "flow_rows" not in requests[-1]


def test_wrong_new_numbering_retries_the_baseline(monkeypatch):
    requests = []
    invoke(monkeypatch, requests, wrong=True)
    assert "compare_groups" in requests[0]
    assert "flow_rows" not in requests[-1]


@pytest.mark.parametrize("last", [False, True])
def test_locked_plots_may_only_shorten_a_shared_internal_edge(last):
    row = [
        [fig.MainAxes("a", [1.0, 2.0, 31.0, 32.0], [], False)],
        [fig.MainAxes("b", [41.0, 2.0, 71.0, 32.0], [], True)],
    ]
    right = row[1][0]
    d = 1 if last else 3
    shift = 1 if last else -1
    right.plot[d] += shift
    assert layoutpeers.row_edges(row, last=last, tol=0.05)
    assert not layoutpeers.row_edges(row, last=not last, tol=0.05)
    right.equal = False
    assert not layoutpeers.row_edges(row, last=last, tol=0.05)
    right.equal = True
    right.plot[d] += 0.1 * shift
    assert not layoutpeers.row_edges(row, last=last, tol=0.05)
    right.plot[d] -= 0.5 * shift
    assert not layoutpeers.row_edges([[*row[0], right]], last=last, tol=0.05)


def test_sole_line_pair_among_point_plots_stays_together_even_with_different_channel_counts():
    d = facts()
    d.readouts[GIDS[0]] = [5, 0, 0, 0]
    d.readouts[GIDS[4]] = [3, 0, 0, 0]
    points = [1, 2, 3, 5]
    for i in points:
        del d.patterns[GIDS[i]]
        d.readouts[GIDS[i]] = [0, 0, 3, 0]
    assert layoutpeers.neighbors([GIDS], d) == ((GIDS[0], GIDS[4]), tuple(GIDS[i] for i in points))
    # 加入第三张线图后，不能据此把前两张绑死。
    d.readouts[GIDS[3]] = [4, 0, 0, 0]
    d.patterns[GIDS[3]] = PROFILE
    assert layoutpeers.neighbors([GIDS], d) == ((GIDS[1], GIDS[2], GIDS[5]),)


def test_independent_channels_can_differ_but_keep_mixed_mark_types_separate():
    d = facts()
    d.patterns.clear()
    for i, n in enumerate([12, 9, 6, 1, 2, 2]):
        d.readouts[GIDS[i]] = [n, 0, int(i == 5), 0]
    assert layoutpeers.neighbors([GIDS], d) == (GIDS[:3],)


@pytest.mark.parametrize("names", [False, True])
def test_composite_marks_keep_their_own_family_without_impersonating_pure_lines(names):
    forms = [("line", "fill"), ("errorbar",), ("stem_series",)]
    m = measured([("Delay (ms)", "Response (V)")] * 6) if names else paper()
    for i, g in enumerate(GIDS):
        for k, role in enumerate(forms[i % 3]):
            m["elements"].append(dict(gid=f"{g}.{role}_{k}", role=role, layout_detail=3))
    mains = q._main_axes(m)
    d = layoutdemand.measure(m, mains, comparing=True, spacing=True)
    assert all(d.readouts[g] == [0, 0, 0, 0] for g in GIDS)
    assert not d.spacing and not d.patterns
    assert not layoutdemand.measure(m, mains, readouts=True).marks
    pairs = tuple((GIDS[i], GIDS[i + 3]) for i in range(3))
    groups = identify(m, d)
    if names:
        assert groups == (GIDS,)
        assert layoutpeers.neighbors(groups, d) == pairs
    else:
        assert groups == pairs


def noted(role, values, suffix):
    m = measured([("Time (s)", "Signal (mV)")] * len(GIDS))
    for i, value in enumerate(values):
        if value:
            m["elements"].append(_el(f"{GIDS[i]}.{suffix}", role, text=value, fontsize=8))
    return m


@pytest.mark.parametrize(
    "role, suffix, values",
    [
        ("title", "title", ("0 h", "2 h", "4 h", "8 h", "12 h", "24 h")),
        ("title", "title", ("1 µM", "3 µM", "10 µM", "30 µM", "100 µM", "300 µM")),
        ("title", "title", ("(i)", "(ii)", "(iii)", "(iv)", "(v)", "(vi)")),
        ("text", "texts_0", ("0 h", "2 h", "4 h", "8 h", "12 h", "24 h")),
        ("legend_text", "legend.texts_0", ("0 h", "2 h", "4 h", "8 h", "12 h", "24 h")),
        ("legend_text", "legend.title", ("Set 1",)),
    ],
)
def test_text_that_identifies_a_plot_keeps_the_authored_order(role, suffix, values):
    m = noted(role, values, suffix)
    assert layoutpeers.captioned(fig.analyze(m), m)
    # 仍然成组：尺寸照样对齐，只是不换位
    assert identify(m)


def test_different_value_axis_names_without_titles_keep_the_order():
    m = measured([("Time (s)", f"Day {d} (mV)") for d in (1, 3, 7, 14, 21, 28)])
    assert layoutpeers.captioned(fig.analyze(m), m)


@pytest.mark.parametrize("labelled", [False, True])
def test_plots_with_no_distinguishing_text_may_trade_places(labelled):
    m = measured([("Time (s)", "Signal (mV)")] * len(GIDS)) if labelled else paper()
    assert not layoutpeers.captioned(fig.analyze(m), m)


def test_numbering_already_on_the_canvas_is_noticed():
    box = [10.0, 10.0, 160.0, 100.0]
    assert q.numbered_beside([box], [{"text": "(a)", "x": 11.0, "y": 11.0}])
    assert not q.numbered_beside([box], [{"text": "Dose", "x": 11.0, "y": 11.0}])
    assert not q.numbered_beside([box], [{"text": "a", "x": 400.0, "y": 11.0}])
    assert not q.numbered_beside([box], None)
