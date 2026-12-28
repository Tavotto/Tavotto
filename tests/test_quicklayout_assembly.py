"""跨脚本测量。用固定毫米框反推验收条件，不依赖收费组件。"""

from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    layoutassembly as joint,
    layoutdemand,
    layoutframe,
    quicklayout as q,
    quicklayoutfig as fig,
)
from test_quicklayout_flow import MOVED, NEEDS, ORIGINAL, H, W, paper

REFS = {g: f"e{i}" for i, g in enumerate(NEEDS, 1)}
ROWS = [list(NEEDS)[:3], list(NEEDS)[3:]]


STACK = [
    (12, 10, 36, 36),
    (49.5, 10, 24, 36),
    (75, 10, 36, 36),
    (12, 47.5, 67.5, 50),
    (81, 47.5, 30, 20),
    (81, 69, 30, 28.5),
]


def packed(titles=False):
    gap = 6.5 if titles else 1.5
    return drawn(
        [
            (x - 8.5 * (i % 3), y - (10 - gap) * (i // 3), w, h)
            for i, (x, y, w, h) in enumerate(MOVED)
        ],
        titles=titles,
    )


def drawn(rects=ORIGINAL, *, titles=False):
    m = paper(rects, titles=titles)
    for i, (gid, level) in enumerate(NEEDS.items()):
        m["elements"].append(
            dict(
                gid=gid + ".data",
                role="image" if i == 2 else "line",
                layout_detail=level,
                data_fingerprint={"status": "ok", "parts": {"x": {"sha256": f"test-{i}"}}},
            )
        )
    return m


def source(m, boxes=None):
    a = layoutframe.independent_axes(m)
    sizes = {
        t.gid: [round(t.plot[2] - t.plot[0], 4), round(t.plot[3] - t.plot[1], 4)] for t in a.mains
    }
    if boxes:
        sizes = {g: box[2:] for g, box in boxes.items() if g != "figure"}
    return joint.source(a, m, boxes or {}, sizes, q._main_axes(m), 1.5)


@pytest.mark.parametrize("titles", [False, True])
def test_only_measurements_leave_the_host(titles):
    m = drawn(titles=titles)
    s = source(m)
    request = s.request(m, REFS)
    assert request["rows"] == [["e1", "e2", "e3"], ["e4", "e5", "e6"]]
    assert request["numbered"] == titles
    assert request["axes"][2]["readouts"] == [0, 0, 0, 1]
    assert request["axes"][0]["readouts"] == [1, 0, 0, 0]
    text = json.dumps(request, allow_nan=False)
    assert not any(
        secret in text
        for secret in ("axes_", "test-", "sha256", "Signal", "gid", "data_fingerprint")
    )
    assert s.request(m, dict(REFS, extra="e7")) is None
    assert joint.checked(s, packed(titles), 1.5, 0.5)
    assert not joint.checked(s, drawn(MOVED, titles=titles), 1.5, 0.5)


def test_a_repeated_line_is_not_extra_information_and_hidden_ink_is_ignored():
    m = drawn()
    line = m["elements"][-1]
    for i in range(20):
        m["elements"].append(dict(line, gid=f"axes_5.lines_{i}"))
    m["elements"].append(
        dict(gid="axes_5.image", role="image", editable=[{"prop": "alpha", "value": 0}])
    )
    one = layoutdemand.measure(m, q._main_axes(m))
    measured = layoutdemand.measure(m, q._main_axes(m), readouts=True)
    assert one.axes == measured.axes
    assert one.readouts == {}
    assert measured.readouts["axes_5"] == [1, 0, 0, 0]


def signal(points, *, band=None, hidden=False):
    m = drawn()
    x, y, w, h = element(m, "axes_5")["bbox"]

    def paths(pts):
        return {"paths": [{"points": [(x + u * w, y + v * h) for u, v in pts]}]}

    curve = m["elements"][-1]
    curve.pop("layout_detail")
    curve["geometry"] = paths(points)
    if band:
        m["elements"].append(
            dict(
                gid="axes_5.band",
                role="fill",
                geometry=paths(band),
                editable=[dict(prop="alpha", value=0 if hidden else 0.4)],
            )
        )
    return m


@pytest.mark.parametrize("reverse", [False, True])
def test_two_narrow_peaks_survive_a_long_flat_tail(reverse):
    pts = [(0.02, 0.8), (0.08, 0.25), (0.11, 0.9), (0.13, 0.27), (0.16, 0.84), (0.98, 0.84)]
    m = signal(pts[::-1] if reverse else pts)
    axes = q._main_axes(m)
    assert layoutdemand.measure(m, axes).axes["axes_5"] <= 2
    measured = layoutdemand.measure(m, axes, readouts=True)
    assert measured.axes["axes_5"] == 4
    assert measured.readouts["axes_5"] == [1, 0, 0, 0]


@pytest.mark.parametrize(
    "points",
    [
        [(i / 100, 0.1 + 0.8 * i / 100) for i in range(101)],
        [(i / 100, 0.5 + 0.01 * (i % 2)) for i in range(101)],
        [(0.05, 0.8), (0.08, 0.25), (0.11, 0.9), (0.13, 0.87), (0.16, 0.84), (0.98, 0.84)],
        [(-0.5, 0.8), (-0.42, 0.25), (-0.4, 0.9), (-0.37, 0.27), (-0.36, 0.84), (0.98, 0.84)],
        [(0.04, 0.8), (0.08, 0.25), (0.11, 0.9), (0.09, 0.27), (0.16, 0.84), (0.98, 0.84)],
    ],
)
def test_straight_noisy_or_clipped_traces_are_not_tight_spectra(points):
    assert not layoutdemand._fine_structure(
        [dict(role="line", geometry={"paths": [{"points": points}]})], [0, 0, 1, 1]
    )


def test_curved_uncertainty_band_needs_room_and_is_not_a_known_single_line():
    pts = [(i / 10, 0.8 - 0.6 * (i / 10) ** 3) for i in range(11)]
    band = [(x, y - 0.06) for x, y in pts] + [(x, y + 0.06) for x, y in reversed(pts)]
    area = pts + [(1, 0.96), (0, 0.96)]

    def demand(m):
        return layoutdemand.measure(m, q._main_axes(m), readouts=True)

    measured = demand(signal(pts, band=band))
    assert measured.axes["axes_5"] == 4
    assert measured.readouts["axes_5"] == [0, 0, 0, 0]
    assert demand(signal(pts, band=area)).axes["axes_5"] < 4
    hidden = demand(signal(pts, band=band, hidden=True))
    assert hidden.axes["axes_5"] < 4 and hidden.readouts["axes_5"] == [1, 0, 0, 0]


def test_title_overhang_limits_the_axis_once_even_after_shrink():
    m = drawn(titles=True)

    # 设左标题宽 30，右端刻度文字伸出 2。轴净宽下限应为 28。
    def measure(width):
        page = deepcopy(m)
        ax = element(page, "axes_0")
        title = element(page, "axes_0.title_left")
        ax["bbox"][2] = width / W
        title["bbox"][2] = 30 / W
        page["elements"].append(
            dict(
                gid="axes_0.xticklabels_0",
                role="ticklabel",
                bbox=[(10 + width - 2) / W, 53 / H, 4 / W, 2 / H],
            )
        )
        a = fig.analyze(page)
        _, margin, minimum = next(joint._limits(a, page))
        return margin[2], minimum[0]

    assert measure(40) == measure(21) == (2, 28)


def test_project_only_planned_centered_text_and_check_real_lengths_after_paint():
    m = drawn()
    targets = {"axes_0.xlabel": 7, "axes_0.ylabel": 7, "axes_1.xlabel": 7}
    for name, box in zip(targets, [(18, 53, 24, 3), (4, 22, 3, 16), (73, 53, 24, 3)], strict=True):
        x, y, w, h = box
        m["elements"].append(
            dict(
                gid=name,
                role="axis_label",
                bbox=[x / W, y / H, w / W, h / H],
                editable=[dict(prop="fontsize", value=8, mixed=name.startswith("axes_1"))],
            )
        )
    s = source(m)
    before = s.request(m, REFS)
    proposed = s.request(m, REFS, targets=targets)
    assert before["axes"][0]["minimum_mm"] == [24, 16]
    assert proposed["axes"][0]["minimum_mm"] == [21, 14]
    assert proposed["axes"][0]["margin_mm"] == before["axes"][0]["margin_mm"]
    assert proposed["axes"][1:] == before["axes"][1:]
    assert s.request(m, REFS) == before
    assert s.request(m, REFS, targets={"axes_0.ylabel": 7})["axes"][0]["minimum_mm"] == [24, 14]


def test_last_frame_has_to_preserve_the_original_view_and_all_fingerprints():
    m = drawn(titles=True)
    s = source(m)
    final = packed(titles=True)
    for i, g in enumerate(NEEDS):
        element(final, g + ".title_left")["editable"][0]["value"] = f"({chr(103 + i)}) Signal"
    assert joint.checked(s, final, 1.5, 0.5)
    for gid, prop, value in (
        ("axes_2", "xlim", [0, 9]),
        ("axes_2.title_left", "text", "(i) New result"),
    ):
        changed = deepcopy(final)
        entry = next(x for x in element(changed, gid)["editable"] if x["prop"] == prop)
        entry["value"] = value
        assert not joint.checked(s, changed, 1.5, 0.5)
    element(final, "axes_0.data")["data_fingerprint"]["parts"]["x"]["sha256"] = "changed"
    assert not joint.checked(s, final, 1.5, 0.5)


@pytest.mark.parametrize(
    "reason", ["uniform", "comparison", "manual", "class", "shared", "scale", "unknown", "letter"]
)
def test_unsupported_script_keeps_its_old_route(reason):
    m = drawn(titles=reason == "letter")
    if reason == "uniform":
        for e in m["elements"]:
            if "layout_detail" in e:
                e["layout_detail"] = 4
    elif reason == "comparison":
        element(m, "axes_1")["autoscale"] = {"peers": {"x": ["axes_0"]}}
    elif reason == "manual":
        # 中心仍然对齐，作者留了一窄列。
        for g in ("axes_0", "axes_3"):
            box = element(m, g)["bbox"]
            box[0] += box[2] / 4
            box[2] /= 2
    elif reason == "class":
        element(m, "axes_2")["editable"][0]["value"] = "auto"
    elif reason == "shared":
        element(m, "axes_0")["layout_shared_scale"] = True
    elif reason == "scale":
        e = element(m, "axes_1")
        e["editable"] = [x for x in e["editable"] if x["prop"] != "yscale"]
    elif reason == "unknown":
        m["elements"].remove(element(m, "axes_1.data"))
    else:
        a, b = [element(m, g + ".title_left") for g in ("axes_0", "axes_2")]
        a["editable"], b["editable"] = b["editable"], a["editable"]
    assert source(m) is None


def test_slices_require_both_shared_edges_and_real_text_separation():
    a = fig.analyze(drawn(STACK))
    assert joint.sliced(a, ROWS, 1.5)
    assert not joint.sliced(a, [ROWS[0], ROWS[1] + ROWS[1]], 1.5)
    # 右下两张本应共享右沿。把其中一个向左收，留出之前漏掉的空洞。
    a.mains[-1].plot[2] -= 2
    assert not joint.sliced(a, ROWS, 1.5)
    a = fig.analyze(drawn(STACK))
    a.mains[4].ink[3] = a.mains[5].ink[1] - 0.2
    assert not joint.sliced(a, ROWS, 1.5)


def test_numbered_axes_must_not_be_read_backwards_in_a_shared_row():
    # 原两行三列按列分成三组，上下成对，三列分隔高度可以不同。
    boxes = [(10 + 41.5 * i, 10, 40, 30 + 2 * i) for i in range(3)]
    boxes += [(10 + 41.5 * i, 46.5 + 2 * i, 40, 60 - 2 * i) for i in range(3)]
    assert joint.sliced(fig.analyze(drawn(boxes, titles=True)), ROWS, 1.5)
    # 如果相邻两列的标签在同一高度倒读，未编号图的列序切法不能用于有编号图。
    bad = boxes.copy()
    bad[0] = (10, 10, 40, 12)
    bad[3] = (10, 28.5, 40, 78)
    no_titles = [(x, y if i < 3 else y - 5, w, h) for i, (x, y, w, h) in enumerate(bad)]
    assert joint.sliced(fig.analyze(drawn(no_titles)), ROWS, 1.5)
    assert not joint.sliced(fig.analyze(drawn(bad, titles=True)), ROWS, 1.5)


def test_repeated_click_uses_script_geometry_not_the_new_cut():
    boxes = {g: [x, H - y - h, w, h] for g, (x, y, w, h) in zip(NEEDS, ORIGINAL, strict=True)}
    boxes["figure"] = [0, 0, W, H]
    assert source(drawn(MOVED)) is None
    again = source(drawn(MOVED), boxes)
    assert again.sizes == source(drawn()).sizes
    assert (
        again.request(drawn(MOVED), REFS)["rows"] == source(drawn()).request(drawn(), REFS)["rows"]
    )


def test_locked_reference_cannot_excuse_an_ordinary_small_chart():
    start = drawn()
    rects = MOVED.copy()
    rects[3] = (10, 70, 70, 50)
    rects[4] = (90, 70, 30, 50)
    rects[5] = (130, 70, 30, 50)
    # 让右上正方形恰好和左上的方形标尺一样大，余下主图仍然明显大。
    need = {"axes_0": 1, "axes_1": 2, "axes_2": 5, "axes_3": 5, "axes_4": 2, "axes_5": 1}
    for e in start["elements"]:
        if "layout_detail" in e:
            e["layout_detail"] = need[e["gid"].split(".")[0]]
    element(start, "axes_0")["editable"][0]["value"] = "1.0"
    s = source(start)
    final = deepcopy(start)
    for g, (x, y, w, h) in zip(NEEDS, rects, strict=True):
        element(final, g)["bbox"] = [x / W, y / H, w / W, h / H]
    a = fig.analyze(final)
    assert not s.flow.readable(a)
    assert s.flow.readable(a, locked_pair=True)
    a.mains[0].equal = False
    assert not s.flow.readable(a, locked_pair=True)


def element(m, g):
    return next(e for e in m["elements"] if e["gid"] == g)


def fixture():
    # 外框左一大，右二小。外沿各 40 mm，中缝 3 mm。
    grid = dict(
        rows=2,
        cols=2,
        cells={"a": [0, 0], "b": [0, 1], "c": [1, 1]},
        spans={"a": [2, 1]},
        row_ratios=[0.5, 0.5],
        col_ratios=[0.5, 0.5],
    )
    refs = {
        k: SimpleNamespace(box=b)
        for k, b in {
            "a": [1.5, 1.5, 41, 84],
            "b": [44.5, 5.5, 41, 37],
            "c": [44.5, 48.5, 41, 37],
        }.items()
    }
    labels = [dict(ref="b", x=45, y=2), dict(ref="c", x=45, y=45)]
    return grid, refs, labels


@pytest.mark.parametrize(
    "bad",
    [
        "bool",
        "count",
        "nan",
        "reference",
        "last",
        "duplicate",
        "hole",
        "far",
        "shape",
        "offset",
        "order",
        "caption",
        "span",
        "overlap",
        "row",
        "track",
        "width",
        "index",
    ],
)
def test_grid_must_match_geometry_including_spans_and_captions(bad):
    grid, refs, labels = fixture()
    assert joint.grid_ok(grid, refs, labels, 3, 0.5, 8)
    match bad:
        case "bool":
            grid["cells"]["a"][0] = False
        case "count":
            grid["cols"] = 0
        case "nan":
            grid["col_ratios"][0] = float("nan")
        case "reference":
            grid["cells"]["unknown"] = [0, 0]
        case "last":
            grid["cells"]["c"] = [1, 2]
        case "duplicate":
            grid["cells"]["b"] = [0, 0]
        case "hole":
            grid["spans"] = {}
            refs["a"].box[3] = 41
        case "far":
            grid["spans"]["a"] = [3, 1]
        case "shape":
            grid["cells"] = []
        case "offset":
            refs["a"].box[0] += 3
        case "order":
            labels.reverse()
        case "caption":
            labels[0]["y"] += 1
        case "span":
            grid["spans"] = "a"
        case "overlap":
            grid["spans"]["b"] = [2, 1]
            refs["b"].box[3] = 80
        case "row":
            grid["per_row"] = [1, 2]
        case "track":
            grid["row_ratios"] = [0.49, 0.51]
        case "width":
            grid["col_ratios"] = [0.49, 0.49]
        case "index":
            grid["cells"]["b"] = []
    assert not joint.grid_ok(grid, refs, labels, 3, 0.5, 8)


def test_all_actions_are_accounted_for_before_the_first_redraw():
    p = SimpleNamespace(gid_of={"e1": "axes_0", "e2": "axes_1"})
    src = SimpleNamespace(titles=())
    ops = [dict(ref="p1", op=op) for op in ("panel.place", "figure.size", "label.place")] + [
        dict(ref="p1", op="axes.position", element_ref=ref) for ref in p.gid_of
    ]

    def complete(tasks):
        return joint.complete(tasks, {"p1": p}, {"p1": src})

    assert complete(ops[::-1])
    for i in range(len(ops)):
        assert not complete(ops[:i] + ops[i + 1 :])
        assert not complete(ops + [ops[i]])
    assert not complete(ops[:-1] + [ops[-2]])
    assert not complete([dict(ops[0], ref=[]), *ops[1:]])
    assert not complete([dict(ops[0], op="axes.hide"), *ops[1:]])
    src.titles = ("title",)
    assert not complete(ops)
    assert complete([op for op in ops if op["op"] != "label.place"])


def test_compact_estimate_does_not_mutate_measurements_or_manual_pads(monkeypatch):
    m = drawn()
    s = source(m)
    ask = s.request(m, REFS)
    for item in ask["axes"]:
        item["margin_mm"] = [8, 2, 2, 6]
    panel = SimpleNamespace(manifest=m, gid_of={v: k for k, v in REFS.items()}, patches=[])
    payload = [dict(ref="p1", assembly=ask)]
    before = deepcopy(payload)
    change = layoutframe.LabelPadding(("axes_1.xlabel", "axes_2.ylabel"), {})
    panel.key = "k"
    monkeypatch.setattr(layoutframe, "label_padding", lambda *a, **k: change)
    updated, changes = joint.compact(payload, {"p1": panel})
    assert changes == {"k": change}
    assert payload == before and not panel.patches
    items = updated[0]["assembly"]["axes"]
    assert items[0]["margin_mm"] == [8, 2, 2, 6]
    assert items[1]["margin_mm"][3] < 6 and items[1]["margin_mm"][0] == 8
    assert items[2]["margin_mm"][3] == 6 and items[2]["margin_mm"][0] < 8
    monkeypatch.setattr(layoutframe, "label_padding", lambda *a, **k: None)
    assert joint.compact(payload, {"p1": panel}) == (None, {})


def test_only_one_small_external_corner_can_end_at_a_panel_divider():
    grid, refs, labels = fixture()
    del refs["c"], grid["cells"]["c"]
    refs["a"].gid_of = {"e1": "axes_0", "e2": "axes_1"}
    refs["b"].gid_of = {"e1": "axes_0"}
    assert not joint.grid_ok(grid, refs, labels[:1], 3, 0.5, 8)
    # 右上占 3/4 行高，最后一个外角占 1/8 页。
    grid["row_ratios"] = [0.75, 0.25]
    refs["b"].box[3] = 57.75
    assert joint.grid_ok(grid, refs, labels[:1], 3, 0.5, 8)
    assert not joint.grid_ok(grid, refs, labels[:1], 3, 0.5, 8, filled_only=True)
    refs["b"].gid_of["e2"] = "axes_1"
    assert not joint.grid_ok(grid, refs, labels[:1], 3, 0.5, 8)


def test_box_cannot_look_full_only_because_the_outer_frame_is_large(monkeypatch):
    def main(g, x, y, w, h):
        return SimpleNamespace(gid=g, plot=[x, y, x + w, y + h])

    group = SimpleNamespace(
        mains=[main("a", 0.5, 0.5, 50, 40), main("b", 0.5, 43, 50, 20)], size=(51, 63.5)
    )
    solo = SimpleNamespace(mains=[main("c", 0.5, 0.5, 30, 40)], size=(31, 41))
    trials = {
        "a": SimpleNamespace(box=[0, 2, 51, 63.5], manifest=group),
        "b": SimpleNamespace(box=[54, 2, 31, 41], manifest=solo),
    }
    sources = {"a": SimpleNamespace(needs={"a": 5, "b": 1}), "b": SimpleNamespace(needs={"c": 2})}
    request = [
        dict(ref=k, assembly=dict(numbered=False, axes=[{"margin_mm": [0] * 4}])) for k in trials
    ]
    grid = dict(rows=2, cols=2, spans={"a": [2, 1]})
    monkeypatch.setattr(joint.layoutframe, "independent_axes", lambda m: m)
    monkeypatch.setattr(joint, "checked", lambda *args, **kwargs: True)

    def check():
        return joint.filled(request, trials, sources, grid, 1.5, 0.5, 4)

    assert check()
    solo.size = (46, 41)
    assert not check()
    solo.size = (31, 41)
    trials["b"].box[1] += 1
    assert not check()
    trials["b"].box[1] -= 1
    solo.mains = [main("c", 0.5, 0.5, 30, 37)]
    solo.size = (31, 38)
    assert not check()
    solo.mains = [main("c", 0.5, 0.5, 55, 40)]
    solo.size = (56, 41)
    assert not check()


def test_only_obstructing_axes_legends_with_a_free_anchor_may_move(monkeypatch):
    def legend(g, **props):
        return {
            "gid": g + ".legend",
            "role": "legend",
            "editable": [{"prop": k, "value": v} for k, v in props.items()],
        }

    els = [
        legend("axes_0", loc="best", loc_anchor=None),
        legend("axes_1", loc="upper left", loc_anchor=None),
        legend("axes_2", loc="best", loc_anchor=None),
        legend("axes_3", loc="best", loc_anchor=[0.4, 0.5]),
        legend("axes_4", loc="best"),
        legend("fig", loc="best", loc_anchor=None),
    ]
    # 第二个图例没有遮挡，第三、四个已经明确定位，最后两个没有轴分数定位能力。
    issues = [{"legend": el["gid"], "kind": "data"} for el in els if el != els[1]]
    monkeypatch.setattr(q, "legend_issues", lambda manifest: issues)
    original = [
        {"gid": "axes_0.legend", "prop": "ncol", "value": 2},
        {"gid": "axes_2.legend", "prop": "loc_frac", "value": [0.5, 0.9]},
    ]
    panel = SimpleNamespace(manifest={"elements": els}, patches=deepcopy(original), base=original)
    q._reserve_assembly_legends(panel)
    assert panel.patches[:2] == original
    assert {e["gid"] for e in panel.patches[2:]} == {"axes_0.legend"}
    assert {e["prop"]: e["value"] for e in panel.patches[2:]} == {
        "loc": "lower left",
        "loc_anchor": list(q.LEGEND_OUTSIDE_ANCHOR),
    }
    before = deepcopy(panel.patches)
    q._reserve_assembly_legends(panel)
    assert panel.patches == before


def test_no_legend_avoids_interference_scan(monkeypatch):
    monkeypatch.setattr(q, "legend_issues", lambda manifest: pytest.fail("needless scan"))
    q._reserve_assembly_legends(SimpleNamespace(manifest=drawn()))


def test_a_short_last_row_has_a_bound_on_the_empty_corner():
    refs = {
        "group": SimpleNamespace(box=[0, 0, 101, 79.5], gid_of={"a": "first", "b": "second"}),
        "single": SimpleNamespace(box=[0, 81.5, 49.5, 19.5], gid_of={"c": "third"}),
    }
    grid = dict(
        rows=2,
        cols=2,
        cells={"group": [0, 0], "single": [1, 0]},
        spans={"group": [1, 2]},
        row_ratios=[0.8, 0.2],
        col_ratios=[0.5, 0.5],
    )
    assert joint.grid_ok(grid, refs, [], 3, 0.5, 8)
    grid["cells"]["single"] = [1, 1]
    refs["single"].box[0] = 51.5
    assert not joint.grid_ok(grid, refs, [], 3, 0.5, 8)
    grid["cells"]["single"] = [1, 0]
    refs["single"].box = [0, 71.5, 49.5, 29.5]
    refs["group"].box[3] = 69.5
    grid["row_ratios"] = [0.7, 0.3]
    assert not joint.grid_ok(grid, refs, [], 3, 0.5, 8)


def test_a_guide_below_the_page_must_follow_the_edge_of_the_adjacent_chart(monkeypatch):
    def axis(gid, y, w, h):
        return SimpleNamespace(gid=gid, plot=[0.5, y, w + 0.5, y + h])

    paper = SimpleNamespace(mains=[axis("a", 0.5, 32, 40), axis("b", 43, 50, 40)], size=(51, 83.5))
    small = SimpleNamespace(mains=[axis("c", 0.5, 50, 12)], size=(51, 13))
    trials = {
        "a": SimpleNamespace(box=[0, 2, 51, 83.5], manifest=paper),
        "b": SimpleNamespace(box=[0, 89, 51, 13], manifest=small),
    }
    sources = {"a": SimpleNamespace(needs={"a": 5, "b": 5}), "b": SimpleNamespace(needs={"c": 1})}
    request = [
        dict(ref=k, assembly=dict(numbered=False, axes=[{"margin_mm": [0] * 4}])) for k in trials
    ]
    grid = dict(rows=2, cols=2, spans={"a": [1, 2]})
    monkeypatch.setattr(joint.layoutframe, "independent_axes", lambda m: m)
    monkeypatch.setattr(joint, "checked", lambda *args, **kwargs: True)

    def check():
        return joint.filled(request, trials, sources, grid, 1.5, 0.5, 4)

    assert check()
    sources["b"].needs["c"] = 5
    assert not check()
    sources["b"].needs["c"] = 1
    trials["b"].box[0] = 1
    assert not check()
    trials["b"].box[0] = 0
    # 虽然和最上排的一条边吻合，紧邻的那排没有这个分隔。
    small.mains = [axis("c", 0.5, 32, 12)]
    small.size = (33, 13)
    assert not check()


@pytest.mark.parametrize(("width", "locked"), [(0.6, False), (0.4, False), (0.7, True)])
def test_only_the_oversize_unpinned_legend_moves_on_first_measurement(monkeypatch, width, locked):
    gid = "axes_0.legend"
    leg = dict(
        gid=gid,
        role="legend",
        bbox=[0, 0.2, width, 0.08],
        editable=[dict(prop="loc", value="upper right"), dict(prop="loc_anchor", value=None)],
    )
    ax = dict(gid="axes_0", role="axes", bbox=[0.1, 0.2, 0.5, 0.6])
    base = [dict(gid=gid, prop="loc", value="upper right")] if locked else []
    p = SimpleNamespace(base=base, patches=list(base), manifest=dict(elements=[ax, leg]))
    calls = []
    monkeypatch.setattr(q, "legend_issues", lambda m: [{"legend": gid}])
    monkeypatch.setattr(q, "_render", lambda panel, changes: calls.append(changes))
    q._move_oversize_legends(p)
    if locked or width < 0.5:
        assert not calls and p.patches == base
    else:
        assert calls == [p.patches]
        assert {x["prop"]: x["value"] for x in p.patches} == dict(
            loc="lower center", loc_anchor=[0.5, 1.02]
        )
