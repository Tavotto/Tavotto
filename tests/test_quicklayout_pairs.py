"""验收分栏换位的实测轴框、图号归属、数据与失败重试。"""

from __future__ import annotations

import json
from copy import deepcopy
from itertools import permutations

import pytest

from tavotto.engine import (
    layoutdemand,
    layoutflow,
    layouttitles,
    quicklayout as q,
    quicklayoutfig as fig,
)
from test_quicklayout_flow import ORIGINAL, H, W, paper
from test_quicklayout_frame import field
from test_quicklayout_script_labels import _panel

# 图号顺序。下图以脚本读序在列内接续，横向为 a c e / b d f。
COLUMNS = [
    (10, 10, 45, 45),
    (10, 65, 45, 45),
    (65, 10, 30, 60),
    (65, 80, 30, 30),
    (105, 10, 55, 35),
    (105, 55, 55, 55),
]
ROW_ORDER = (0, 2, 4, 1, 3, 5)
ROWS = [COLUMNS[i] for i in ROW_ORDER]
IDS = [f"axes_{i}" for i in range(6)]
NEEDS = dict(zip(IDS, (5, 5, 5, 1, 5, 5), strict=True))
SIZES = {gid: [20.0, 40.0] if i == 2 else [40.0, 40.0] for i, gid in enumerate(IDS)}
BOXES = {gid: [x, H - y - h, w, h] for gid, (x, y, w, h) in zip(IDS, ORIGINAL, strict=True)}
BOXES["figure"] = [0, 0, W, H]
BOXES["axes_2"] = [BOXES["axes_2"][0] + 10, BOXES["axes_2"][1], 20, 40]


def source(m, boxes=None):
    return layoutflow.source(fig.analyze(m), m, boxes or {}, SIZES, NEEDS)


@pytest.mark.parametrize("titles", [False, True])
def test_two_levels_are_measured_from_both_ends_of_every_column(titles):
    s = source(paper(titles=titles))
    frame = paper(COLUMNS, titles=titles)
    live = fig.analyze(frame)
    assert s.permits_pairs(live)
    assert [[m.gid for m in row] for row in s.tiers(live)] == [IDS[::2], IDS[1::2]]
    checked = s.measure(live, frame, paired=True)
    assert checked == {gid: i % 2 for i, gid in enumerate(IDS)}
    assert not fig.check(live, gap=1.5, padding=2, classes=checked, tiers=s.tiers(live))
    assert source(frame, BOXES).rows == s.rows
    if titles:
        assert not layouttitles.measure(live, frame, 1.5, 2, s.rows)
        sizes = layouttitles.measure(live, frame, 1.5, 2, s.rows, paired=True)
        assert set(sizes.bounds) == set(IDS)
        assert [lab.group for lab in sorted(live.attached, key=lambda lab: lab.letter)] == IDS


@pytest.mark.parametrize("titles", [False, True])
def test_admit_only_neighbors_and_complete_column_reading(titles):
    s = source(paper(titles=titles))
    live = fig.analyze(paper(ROWS, titles=titles))
    orders = set()
    for indices in permutations(range(6)):
        arranged = deepcopy(live.mains)
        for sub, idx in zip(arranged, indices, strict=True):
            sub.gid = IDS[idx]
        live.mains = arranged
        if s.tiers(live):
            orders.add(indices)
    want = {tuple(range(6)), ROW_ORDER}
    if not titles:
        for i, j in [(0, 1), (1, 2), (3, 4), (4, 5), (0, 3), (1, 4), (2, 5)]:
            order = list(range(6))
            order[i], order[j] = j, i
            want.add(tuple(order))
    assert orders == want


@pytest.mark.parametrize(
    "kind",
    [
        "upper",
        "lower",
        "left",
        "right",
        "detached",
        "overlap",
        "stack",
        "width",
        "height",
        "view",
        "twin",
        "scale",
        "renumber",
        "title_removed",
    ],
)
def test_bad_crop_order_or_inconsistent_view_is_not_a_valid_rearrangement(kind):
    s = source(paper(titles=True))
    m = paper(COLUMNS, titles=True)
    a = fig.analyze(m)
    assert s.measure(a, m, paired=True)
    plots = [x.plot for x in a.mains]
    if kind == "upper":
        plots[0][1] += 1
    elif kind == "lower":
        plots[1][3] -= 1
    elif kind == "left":
        plots[0][0] += 1
    elif kind == "right":
        plots[-1][2] -= 1
    elif kind == "detached":
        plots[1][2] -= 2
    elif kind == "overlap":
        plots[1][1] = plots[0][3] - 1
    elif kind == "stack":
        plots[2][3] = plots[-1][3]
    elif kind == "width":
        plots[2][2] -= 1
        plots[3][2] -= 1
    elif kind == "height":
        plots[0][3] = plots[0][1] + 7
    elif kind == "view":
        field(m["elements"][1], "xlim")["value"] = [0, 10]
    elif kind == "scale":
        m["elements"][1]["layout_shared_scale"] = True
    elif kind == "twin":
        a.mains[3].twins.append("twin")
    elif kind == "renumber":
        a.attached[0].letter, a.attached[1].letter = a.attached[1].letter, a.attached[0].letter
    else:
        a.attached.pop()
    assert s.measure(a, m, paired=True) is None


def test_regular_manual_move_does_not_turn_into_an_automatic_column_layout():
    rects = [ORIGINAL[i] for i in [0, 3, 1, 4, 2, 5]]
    m = paper(rects)
    assert source(m, BOXES) is None
    assert not source(paper()).tiers(fig.analyze(m))


def test_claiming_column_reading_requires_real_column_boundaries():
    columns = fig.analyze(paper(COLUMNS)).mains
    # b 和 d 的分隔线下移到相同高度，此后只右移 b 与 d 之间的竖线。
    columns[2].plot[3] = columns[0].plot[3]
    columns[3].plot[1] = columns[1].plot[1]
    columns[1].plot[2] += 1
    columns[3].plot[0] += 1
    assert layoutflow._split(columns)
    assert not source(paper()).tiers(
        fig.analyze(
            paper(
                [
                    (m.plot[0], m.plot[1], m.plot[2] - m.plot[0], m.plot[3] - m.plot[1])
                    for m in columns
                ]
            )
        )
    )


def test_grid_with_one_common_side_and_a_second_cut_for_the_remaining_pair():
    rects = [
        (10, 10, 40, 60),
        (60, 10, 45, 55),
        (115, 10, 45, 55),
        (10, 80, 40, 30),
        (60, 75, 65, 35),
        (135, 75, 25, 35),
    ]
    a = fig.analyze(paper(rects))
    s = source(paper())
    tiers = s.tiers(a)
    assert tiers
    classes = {m.gid: i for i, r in enumerate(tiers) for m in r}
    assert not fig.check(a, tiers=tiers, gap=1.5, padding=2, classes=classes)
    # 跨栏相邻的文字也要有足够间距。
    a.mains[4].ink[0] = a.mains[0].ink[2] + 0.5
    a.mains[4].ink[1] = a.mains[0].ink[3] - 0.5
    issues = fig.check(a, tiers=tiers, gap=1.5, padding=2, classes=classes)
    assert any(x["metric"] == "gap" and x["refs"] == [IDS[0], IDS[4]] for x in issues)


def exercise(monkeypatch, change, requests):
    monkeypatch.setattr(q, "licensed", lambda: True)
    monkeypatch.setattr(layoutdemand, "measure", lambda *a: layoutdemand.Demand(5, NEEDS))
    panel = _panel("plot", paper())
    panel.initial_plots = SIZES.copy()
    draw = panel.render

    def render(patches):
        state = draw(patches)
        for pt in patches:
            if pt["prop"] == "position":
                x, y, w, h = pt["value"]
                e = next(v for v in state["manifest"]["elements"] if v["gid"] == pt["gid"])
                e["bbox"] = [x, 1 - y - h, w, h]
        return state

    panel.render = render

    def solve(p):
        requests.append(p)
        use = p.get("paired_flow") is True and change != "old"
        ops = [dict(op="figure.size", ref="f", w=W, h=H)]
        rects = COLUMNS if use else ORIGINAL
        for i, ((x, y, w, h), axis) in enumerate(zip(rects, p["axes"], strict=True)):
            if use and change == "hole" and i == 0:
                w -= 2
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
        swapped = change == "labels" or (change == "late-labels" and len(requests) == 2)
        for i in ROW_ORDER if use and not swapped else range(6):
            x, y, *_ = rects[i]
            ops.append(dict(op="label.place", ref="f", x=x, y=y - 6))
        return dict(
            ops=ops, flow_layout=use and change != "missing", paired_flow=use, col_class=True
        )

    result = q.plan_figure(
        panel,
        page={"w": W, "h": H},
        target="page",
        profile={},
        label_pt=8,
        solver=solve,
        fix_spec=False,
    )
    return result, panel


def test_host_keeps_identity_while_canvas_letters_follow_the_displayed_positions(monkeypatch):
    requests = []
    out, panel = exercise(monkeypatch, None, requests)
    assert out["ok"] and all(r["paired_flow"] for r in requests)
    assert [(lab["x"], lab["y"]) for lab in out["labels"]] == [(r[0], r[1] - 6) for r in ROWS]
    for req in requests:
        assert req["flow_rows"] == [["e1", "e2", "e3"], ["e4", "e5", "e6"]]
        assert not any(s in json.dumps(req) for s in ("axes_", "sample.py", "xlim"))
    a = fig.analyze(panel.manifest)
    for m, (x, y, w, h) in zip(a.mains, COLUMNS, strict=True):
        assert m.plot == pytest.approx([x, y, x + w, y + h], abs=0.02)


@pytest.mark.parametrize("change", ["old", "labels", "hole"])
def test_bad_label_association_and_inset_edge_restore_original_grid(monkeypatch, change):
    requests = []
    out, panel = exercise(monkeypatch, change, requests)
    assert out["ok"] and requests[0]["paired_flow"]
    if change != "old":
        assert "flow_rows" not in requests[-1] and "paired_flow" not in requests[-1]
    for m, (x, y, w, h) in zip(fig.analyze(panel.manifest).mains, ORIGINAL, strict=True):
        assert m.plot == pytest.approx([x, y, x + w, y + h], abs=0.02)


def test_a_failed_label_recheck_keeps_the_columns_that_already_passed(monkeypatch):
    """首轮配对分栏已通过验收，复核那一轮图号配错：退回通过的那份，不重试原网格。"""
    requests = []
    monkeypatch.setattr(fig, "ink_shifted", lambda *a, **k: True)
    out, panel = exercise(monkeypatch, "late-labels", requests)
    assert out["ok"] and len(requests) == 2 and all(r["paired_flow"] for r in requests)
    assert [(lab["x"], lab["y"]) for lab in out["labels"]] == [(r[0], r[1] - 6) for r in ROWS]
    for m, (x, y, w, h) in zip(fig.analyze(panel.manifest).mains, COLUMNS, strict=True):
        assert m.plot == pytest.approx([x, y, x + w, y + h], abs=0.02)


def test_new_response_must_also_acknowledge_the_outer_flow(monkeypatch):
    with pytest.raises(q.QuickLayoutError, match="invalid_plan"):
        exercise(monkeypatch, "missing", [])


@pytest.mark.parametrize("kind", ["gap", "collision", "cut", "top", "edge", "depth"])
def test_check_cut_continuity_before_looking_at_any_letter_or_scale(kind):
    items = fig.analyze(paper(ROWS)).mains
    assert layoutflow._split(items)
    if kind == "gap":
        items[3].plot[1] = items[0].plot[3] - 1
    elif kind == "collision":
        items[0].plot[2] = items[1].plot[0] + 1
    elif kind == "cut":
        items[3].plot[2] -= 1
    elif kind == "top":
        items[0].plot[1] += 1
    elif kind == "edge":
        items[5].plot[2] -= 1
    else:
        items.pop()
    assert layoutflow._split(items) is None
