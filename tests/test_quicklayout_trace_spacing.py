"""宿主只把当次组版中身份完整的折线间距分档交给声明支持的组件。"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from tavotto.engine import layoutassembly, layoutdemand, layoutframe, quicklayout as q
from test_quicklayout_assembly import REFS, drawn, element, packed
from test_quicklayout_demand import _line, _main, _manifest


def measured(m, **options):
    return layoutdemand.measure(m, q._main_axes(m), readouts=True, spacing=True, **options)


def chart(n=5):
    lines = [_line(i) for i in range(n)]
    # 让系列数和内容等级独立。达到同一密度档的谱线和多条平缓曲线都可受益。
    lines[0]["layout_detail"] = 4
    facts = dict(members=[line["gid"] for line in lines], spacing=[18, 32 if n > 1 else 0, 9, 6])
    axis = dict(_main(), layout_traces=facts)
    return _manifest(*lines, axes=[axis]), facts


@pytest.mark.parametrize("n", (1, 2, 5, 8))
def test_member_set_and_readout_counts_refer_to_the_same_visible_lines(n):
    m, raw = chart(n)
    raw["members"].reverse()
    saved = deepcopy(m)
    d = measured(m)
    assert d.spacing == {"axes_0": tuple(raw["spacing"])}
    assert d.readouts == {"axes_0": [n, 0, 0, 0]}
    for active in ({}, {"readouts": True}, {"spacing": True}):
        legacy = layoutdemand.measure(m, q._main_axes(m), **active)
        assert legacy.spacing == {}
        assert (legacy.panel, legacy.axes) == (d.panel, d.axes)
    assert m == saved
    raw["members"][0] = "axes_9.unrelated"
    # 数量和间距分档都没变，只替换一个短号也必须拒绝。
    assert not measured(m).spacing


@pytest.mark.parametrize(
    "codes",
    [
        None,
        {},
        [],
        [0, 1],
        [0, 1, 7],
        [0, 1, 7, 50, 55],
        [0, 1, 7, False],
        [0, 1, 7, -1],
        [0, 1, 7, 65],
        [1, 32, True, 3],
        [1, 1.0, 7, 3],
        [2, "3", 8, 3],
        [0, 0, 9, 3],
        [10, 0, 9, 3],
        [-1, 5, 7, 3],
        [65, 8, 3, 3],
        [63, 65, 8, 3],
        [64, -1, 5, 3],
        [15, 15, 0, 3],
        [18, 6, 81, 3],
    ],
)
def test_malformed_spacing_only_removes_the_optional_measurement(codes):
    m, raw = chart()
    raw["spacing"] = codes
    result = measured(m)
    assert result.spacing == {}
    assert result.readouts == {"axes_0": [5, 0, 0, 0]}
    assert result.panel == 4


@pytest.mark.parametrize("n,codes", [(1, [1, 1, 1, 3]), (9, [0, 1, 1, 0]), (10, [60, 60, 9, 3])])
def test_counts_outside_the_model_and_a_single_curve_with_vertical_gaps(n, codes):
    m, raw = chart(n)
    raw["spacing"] = codes
    assert not measured(m).spacing


@pytest.mark.parametrize("codes", ([0, 1, 1, 0], [64, 64, 80, 64]))
def test_vertical_spacing_does_not_require_a_periodic_line(codes):
    m, raw = chart()
    raw["spacing"] = codes
    assert measured(m).spacing["axes_0"] == tuple(codes)


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "different",
        "not_a_list",
        "unhashable",
        "invisible",
        "copy",
        "other_layer",
        "shared",
        "unknown",
        "position_lock",
        "neutral",
    ],
)
def test_names_must_match_after_visibility_and_identical_series_are_resolved(change):
    m, raw = chart(3)
    a = element(m, "axes_0")
    names = raw["members"]
    first = element(m, names[0])
    if change == "missing":
        names.pop()
    elif change == "duplicate":
        names[0] = names[1]
    elif change == "different":
        names[0] = "axes_1.lines_0"
    elif change == "not_a_list":
        raw["members"] = tuple(names)
    elif change == "unhashable":
        names[0] = {}
    elif change == "invisible":
        first["editable"] = [{"prop": "alpha", "value": 0}]
    elif change == "copy":
        m["elements"][-1] = dict(first, gid=names[-1])
    elif change == "other_layer":
        first["role"] = "scatter"
    elif change == "shared":
        a["autoscale"] = {"peers": {"x": ["axes_1"]}}
    elif change == "unknown":
        a["layout_traces"] = "old manifest"
    elif change == "position_lock":
        a["position_locked"] = True
    else:
        first["layout_detail"] = 1
        assert measured(m).panel == 3
    assert not measured(m).spacing


def marked(m):
    for index in (0, 1, 3):
        g = f"axes_{index}"
        element(m, g)["layout_traces"] = dict(
            members=[g + ".data"], spacing=[44, 0, 7, 24], extra="untrusted-internal-note"
        )
    return m


def prepare(m, *, enabled):
    axes = layoutframe.independent_axes(m)
    sizes = {t.gid: [40.0, 40.0] for t in axes.mains}
    return layoutassembly.source(axes, m, {}, sizes, q._main_axes(m), 1.5, spacing=enabled)


def test_only_four_numbers_for_each_supported_axis_no_shared_mutable_state():
    original = marked(drawn())
    other = marked(packed())
    element(other, "axes_0")["layout_traces"]["spacing"] = [9, 0, 9, 3]
    old = prepare(original, enabled=False)
    source = prepare(original, enabled=True)
    element(original, "axes_0")["layout_traces"]["spacing"][0] = 12
    request = source.request(other, REFS)
    assert [row.get("trace_spacing") for row in request["axes"]] == [
        [44, 0, 7, 24],
        None,
        None,
        [44, 0, 7, 24],
        None,
        None,
    ]
    text = json.dumps(request, allow_nan=False)
    for key in ("members", "layout_traces", "untrusted", ".data", "axes_", "sha256"):
        assert key not in text
    request["axes"][0]["trace_spacing"].clear()
    assert source.request(other, REFS)["axes"][0]["trace_spacing"] == [44, 0, 7, 24]
    for row in request["axes"]:
        row.pop("trace_spacing", None)
    assert request == old.request(other, REFS)


def test_bad_hint_on_one_axis_does_not_drop_a_good_neighbor_or_bypass_data_checks():
    m = marked(drawn())
    element(m, "axes_0")["layout_traces"]["members"][0] = "axes_3.data"
    source = prepare(m, enabled=True)
    assert source.spacing == {"axes_3": (44, 0, 7, 24)}
    other = packed()
    element(other, "axes_3.data")["data_fingerprint"]["parts"]["x"]["sha256"] = "changed"
    assert not source.matches(layoutframe.independent_axes(other), other)
