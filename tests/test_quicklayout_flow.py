"""宿主从最终实测轴框判定读序、比例、边界和退回原网格的条件。"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest

from tavotto.engine import (
    layoutdemand,
    layoutflow,
    layouttitles,
    quicklayout as q,
    quicklayoutfig as fig,
)
from test_quicklayout_frame import axis, field
from test_quicklayout_script_labels import _panel

W, H = 170, 130
ORIGINAL = [(10 + 55 * (i % 3), 10 + 60 * (i // 3), 40, 40) for i in range(6)]
MOVED = [
    (10, 10, 50, 50),
    (70, 10, 30, 50),
    (110, 10, 50, 50),
    (10, 70, 50, 50),
    (70, 70, 40, 50),
    (120, 70, 40, 50),
]
STACK = [
    (12, 10, 36, 36),
    (58, 10, 24, 36),
    (92, 10, 36, 36),
    (12, 60, 76, 50),
    (98, 60, 30, 20),
    (98, 90, 30, 20),
]
NEEDS = {f"axes_{i}": v for i, v in enumerate([5, 1, 5, 5, 1, 2])}


def paper(rects=ORIGINAL, *, titles=False):
    elements = [dict(gid="figure", role="figure", bbox=[0, 0, 1, 1])]
    for i, (x, y, w, h) in enumerate(rects):
        a = axis(i, [x / W, y / H, w / W, h / H], "1.0" if i == 2 else "auto")
        elements.append(a)
        if titles:
            elements.append(
                dict(
                    gid=a["gid"] + ".title_left",
                    role="title",
                    bbox=[x / W, (y - 5) / H, 15 / W, 3 / H],
                    drag_prop="pos_frac",
                    anchor=[x / W, (y - 3) / H],
                    editable=[dict(prop="text", value=f"({chr(97 + i)}) Signal")],
                )
            )
    return {"elements": elements, "size_mm": [W, H]}


def source(m, a=None, boxes=None, needs=None):
    a = a or fig.analyze(m)
    return layoutflow.source(
        a, m, boxes or {}, {g: [40, 40] for g in NEEDS}, NEEDS if needs is None else needs
    )


@pytest.mark.parametrize("rects", [MOVED, STACK])
@pytest.mark.parametrize("titles", [True, False])
def test_derive_rows_from_measured_axes_with_original_reading_order(rects, titles):
    first = paper(titles=titles)
    request = source(first)
    final = paper(rects, titles=titles)
    a = fig.analyze(final)
    assert request.measure(a, final) == {g: i // 3 for i, g in enumerate(NEEDS)}
    assert source(final) is None
    original = {g: [x, H - y - h, w, h] for g, (x, y, w, h) in zip(NEEDS, ORIGINAL, strict=True)}
    original["figure"] = [0, 0, W, H]
    assert source(final, boxes=original).rows == request.rows
    if titles:
        actual = layouttitles.measure(a, final, 1.5, 2, request.rows)
        assert all(v[0] == 15 for v in actual.bounds.values())
        if rects == STACK:
            assert layouttitles.measure(a, final, 1.5, 2) is None
        assert layouttitles.measure(a, final, 1.5, 2, request.rows[::-1]) is None


@pytest.mark.parametrize(
    "kind",
    [
        "locked",
        "twin",
        "projection",
        "shared",
        "peer",
        "inset",
        "merged",
        "order",
        "manual",
        "levels",
        "unknown",
        "image",
        "obstacle",
        "legend",
        "source",
    ],
)
def test_custom_script_relationships_are_not_eligible(kind):
    p = paper()
    a = fig.analyze(p)
    levels = NEEDS.copy()
    boxes = {}
    assert source(p, a)
    if kind == "locked":
        a.locked = True
    elif kind == "twin":
        a.mains[1].twins.append("twin")
    elif kind == "projection":
        a.mains[1].projected = True
    elif kind == "shared":
        p["elements"][1]["layout_shared_scale"] = True
    elif kind == "peer":
        a.mains[1].col_peers = ("axes_0",)
    elif kind == "inset":
        a.insets.append(("inner", [1, 2, 3, 4], "axes_1"))
    elif kind == "merged":
        a.group_of["axes_2"] = "axes_1"
    elif kind == "order":
        boxes = {
            g: [x, H - y - h, w, h] for g, (x, y, w, h) in zip(NEEDS, ORIGINAL[::-1], strict=True)
        }
        boxes["figure"] = [0, 0, W, H]
    elif kind == "manual":
        a.mains[0].plot[0] += 2
    elif kind == "levels":
        levels = dict.fromkeys(levels, 5)
    elif kind == "unknown":
        levels.pop("axes_0")
    elif kind == "image":
        a.mains[2].equal = False
    elif kind == "obstacle":
        a.obstacles.append(("obstacle", [0, 1, 2, 3]))
    elif kind == "legend":
        a.edge_legends["outside"] = "top"
    elif kind == "source":
        boxes = {"figure": [0, 0, W, H]}
    assert source(p, a, boxes, levels) is None


@pytest.mark.parametrize(
    "kind",
    [
        "top",
        "left",
        "right",
        "bottom",
        "aspect",
        "tiny",
        "skinny",
        "order",
        "view",
        "focus",
        "stack",
        "shared",
    ],
)
def test_an_untrue_claim_of_coverage_is_not_enough(kind):
    ref = source(paper())
    end = paper(STACK if kind == "stack" else MOVED)
    a = fig.analyze(end)
    assert ref.measure(a, end)
    x = [m.plot for m in a.mains]
    if kind == "top":
        x[1][1] += 1
    elif kind == "left":
        x[3][0] += 1
    elif kind == "right":
        x[5][2] -= 1
    elif kind == "bottom":
        x[3][3] -= 1
    elif kind == "aspect":
        x[2][0] += 1
    elif kind == "tiny":
        x[1][2] = x[1][0] + 7
    elif kind == "skinny":
        x[1][2] = x[1][0] + 20
    elif kind == "order":
        a.mains[4].plot, a.mains[5].plot = x[5], x[4]
    elif kind == "view":
        field(end["elements"][1], "xlim")["value"] = [10, 0]
    elif kind == "focus":
        x[3][2] = x[3][0] + 41
    elif kind == "stack":
        x[5][0] += 1
    elif kind == "shared":
        end["elements"][3]["layout_shared_scale"] = True
    assert ref.measure(a, end) is None


def plan(monkeypatch, requests, renders, change=None):
    monkeypatch.setattr(q, "licensed", lambda: True)
    monkeypatch.setattr(layoutdemand, "measure", lambda *args: layoutdemand.Demand(5, NEEDS))
    p = _panel("script", paper())
    draw = p.render

    def render(patches):
        state = draw(patches)
        renders.append(deepcopy(patches))
        for patch in patches:
            if patch["prop"] == "position":
                x, y, w, h = patch["value"]
                a = next(e for e in state["manifest"]["elements"] if e["gid"] == patch["gid"])
                a["bbox"] = [x, 1 - y - h, w, h]
                if change == "view":
                    field(a, "xlim")["value"] = [0, 10]
        return state

    p.render = render

    def solver(payload):
        requests.append(payload)
        active = "flow_rows" in payload
        out = [dict(op="figure.size", ref="f", w=W, h=H)]
        rects = MOVED if active and change != "obsolete" else ORIGINAL
        for i, (item, (x, y, w, h)) in enumerate(zip(payload["axes"], rects, strict=True)):
            if (
                active
                and i == 5
                and (change == "gap" or (change == "late-gap" and len(requests) == 2))
            ):
                w -= 3
            out.append(
                dict(
                    op="axes.position",
                    ref="f",
                    element_ref=item["ref"],
                    x=x / W,
                    y=y / H,
                    w=w / W,
                    h=h / H,
                )
            )
            if not (change == "labels" and i == 2):
                out.append(dict(op="label.place", ref="f", x=x, y=y - 6))
        if change == "lost" and len(requests) > 1:
            active = False
        return dict(ops=out, flow_layout=active and change != "obsolete", col_class=True)

    if change == "lost":
        monkeypatch.setattr(q, "_spec_fix", lambda panel, profile: q._render(panel, panel.patches))
    result = q.plan_figure(
        p,
        page={"w": W, "h": H},
        target="page",
        profile={},
        label_pt=8,
        solver=solver,
        fix_spec=change == "lost",
    )
    return result, p


def test_moving_a_divider_requires_an_opt_in_and_no_private_identifiers(monkeypatch):
    requests = []
    result, p = plan(monkeypatch, requests, [])
    assert len(result["labels"]) == 6
    for request in requests:
        assert request["flow_rows"] == [["e1", "e2", "e3"], ["e4", "e5", "e6"]]
        assert not any(s in json.dumps(request) for s in ("axes_", "xlim", "sample.py", "script"))
    for a, (x, y, w, h) in zip(fig.analyze(p.manifest).mains, MOVED, strict=True):
        # position_value 把原点与宽高分别舍入到图幅的万分之一。
        assert a.plot == pytest.approx([x, y, x + w, y + h], abs=W * 0.0001)


@pytest.mark.parametrize("change", ["gap", "lost", "obsolete"])
def test_failed_reflow_restores_the_original_before_one_grid_retry(monkeypatch, change):
    requests, renders = [], []
    result, p = plan(monkeypatch, requests, renders, change)
    assert result["ok"]
    assert "flow_rows" in requests[0]
    if change != "obsolete":
        assert "flow_rows" not in requests[-1]
        assert renders.count([]) == 2
    for a, (x, y, w, h) in zip(fig.analyze(p.manifest).mains, ORIGINAL, strict=True):
        assert a.plot == pytest.approx([x, y, x + w, y + h], abs=W * 0.0001)


@pytest.mark.parametrize("change,error", [("labels", "invalid_plan"), ("view", "axis_view")])
def test_missing_letters_and_bad_data_on_both_attempts_fail_closed(monkeypatch, change, error):
    requests = []
    with pytest.raises(q.QuickLayoutError, match=error):
        plan(monkeypatch, requests, [], change)
    if change == "labels":
        assert len(requests) == 1


def test_a_failed_recheck_keeps_the_reflow_that_already_passed(monkeypatch):
    """首轮分栏已通过验收，只因文字外沿变了再核一次。这一次没过就退回通过的那份，不能整张重排。"""
    requests, renders = [], []
    monkeypatch.setattr(fig, "ink_shifted", lambda *a, **k: True)
    result, p = plan(monkeypatch, requests, renders, "late-gap")
    assert result["ok"]
    assert len(requests) == 2 and all("flow_rows" in r for r in requests)
    assert renders.count([]) == 1, "只有打开时那一帧是原稿，不该退回去重试普通网格"
    assert renders[-1] == renders[1] != renders[2]
    for a, (x, y, w, h) in zip(fig.analyze(p.manifest).mains, MOVED, strict=True):
        assert a.plot == pytest.approx([x, y, x + w, y + h], abs=W * 0.0001)
