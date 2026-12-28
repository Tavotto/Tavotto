"""跨脚本字号、刻度拐角和线旁标注。断言来自物理位置和真实条目，不从计划推断。"""

from __future__ import annotations

from copy import deepcopy
from math import hypot

import pytest

from tavotto.engine import (
    interference,
    layoutdemand,
    layoutfonts,
    layoutink as ink,
    quicklayout as q,
)
from test_quicklayout_assembly import element, signal
from test_quicklayout_fonts import _chart, _el

NOTE = "axes_0.texts_0"
LINE = "axes_0.lines_0"


def chart(pt):
    m = _chart(pt, pt + 1)
    elements = m["elements"]
    elements.remove(next(e for e in elements if e["role"] == "title"))
    elements += [
        _el("axes_0.title", "title", text="Sample", fontsize=pt + 2),
        _el("axes_0.title_left", "title", text="(d)", fontsize=pt + 1.5),
        _el("axes_0.legend", "legend", fontsize=pt),
        _el("axes_0.legend.title", "legend_text", text="Trial", fontsize=pt + 0.5),
        _el("axes_0.legend.texts_0", "legend_text", text="A", fontsize=pt),
        _el("axes_0.legend.texts_1", "legend_text", text="B", fontsize=pt),
        dict(_el(NOTE, "text", text="6 ns", fontsize=pt), offset_pt=[0, 0]),
        _el("axes_0.texts_1", "text", text="note", fontsize=pt + 2),
        dict(_el("axes_1", "axes"), is_colorbar=True),
        _el("axes_1.yticks", "ticks", fontsize=pt + 0.25),
        _el("axes_1.yticklabels_0", "ticklabel", text="1"),
        _el("axes_1.ylabel", "axis_label", text="ppm", fontsize=pt + 0.75),
    ]
    return m


def choices(*figures, protected=(), **profile):
    inputs = {i: (m, [element(m, "axes_0")]) for i, m in enumerate(figures)}
    before = deepcopy(inputs)
    r = layoutfonts.match_roles(inputs, profile, protected)
    assert inputs == before
    return r


def test_fonts_use_real_entries_and_each_role_has_its_own_target():
    a, b, c = chart(8), chart(9), chart(13)
    expected = {
        "axes_0.title": 10,
        "axes_0.title_left": 9.5,
        "axes_0.xlabel": 9,
        "axes_0.ylabel": 9,
        "axes_0.xticks": 8,
        "axes_0.yticks": 8,
        "axes_0.legend": 8,
        "axes_0.legend.title": 8.5,
        "axes_1.yticks": 8.25,
        "axes_1.ylabel": 8.75,
        NOTE: 8,
    }
    assert choices(a, b, c) == {1: expected, 2: expected}
    assert choices(c, a, b, protected={2}) == {0: expected}
    assert choices(a) == {}
    assert layoutfonts.applied(a, expected)
    # 改图例的容器已生效，但其中一行还是原值。
    element(a, "axes_0.legend.texts_1")["editable"][-1]["value"] = 9
    assert not layoutfonts.applied(a, expected)
    # 其余角色仍可参与，不能抹平图例内部的着重字号。
    assert "axes_0.legend" not in choices(a, b)[1]
    assert "axes_0.legend" not in choices(b, chart(7), a).get(2, {})


def test_font_floors_and_independent_legend_policy():
    a, b = chart(7), chart(12)
    got = choices(
        a,
        b,
        absolute_min_font_size_pt=6,
        min_effective_font_size_pt=7.2,
        legend_policy={"min_font_size_pt": 7.25, "max_font_size_pt": 8},
    )
    assert got[0]["axes_0.xticks"] == got[1]["axes_0.xticks"] == 7.5
    assert got[1]["axes_0.legend"] == 7.5
    assert not choices(a, b, min_effective_font_size_pt=9, max_font_size_pt=8)
    assert (
        "axes_0.legend"
        not in choices(a, b, legend_policy={"min_font_size_pt": 10, "max_font_size_pt": 8})[1]
    )


def test_mixed_roles_hidden_labels_locked_axes_and_insets_have_no_vote():
    a, b = chart(8), chart(12)
    element(b, "axes_0.legend")["editable"].append(dict(prop="visible", value=False))
    element(b, "axes_0.yticks")["editable"][0]["mixed"] = True
    element(b, "axes_0.title_left")["editable"].append(dict(prop="visible", value=False))
    element(b, "axes_0.xlabel")["editable"][-1]["value"] = 14
    element(b, NOTE)["is_callout"] = True
    b["elements"].append(_el("axes_2.title", "title", text="Zoom", fontsize=5))
    actual = choices(a, b)[1]
    assert set(actual) == {"axes_0.title", "axes_1.yticks", "axes_1.ylabel"}
    element(b, "axes_0")["position_locked"] = True
    assert not choices(a, b)


def test_font_matching_does_not_reduce_a_small_title_below_the_axis_labels():
    a, b = chart(8), chart(12)
    element(a, "axes_0.title")["editable"][-1]["value"] = 8
    plans = choices(a, b)
    # 原稿标题小于轴名的那张不参与定档；另一张的标题仍要严格大于自己的轴名。
    title = plans[1].get("axes_0.title", 14)
    assert title > plans[1].get("axes_0.xlabel", 13)


@pytest.mark.parametrize(("offset", "expected"), [(-0.000009, 4), (0.000009, 4), (-0.001, 2)])
def test_ribbon_touching_a_rounded_edge_keeps_its_rank(offset, expected):
    pts = [(i / 10, 0.8 - 0.6 * (i / 10) ** 3) for i in range(11)]
    band = [(x, y - 0.06) for x, y in pts] + [(x, y + 0.06) for x, y in reversed(pts)]
    m = signal(pts, band=band)
    for e in m["elements"]:
        if e["gid"].startswith("axes_5.") and "geometry" in e:
            p = e["geometry"]["paths"][0]
            p["points"] = [(x + offset, y) for x, y in p["points"]]
    d = layoutdemand.measure(m, q._main_axes(m), readouts=True)
    assert d.axes["axes_5"] == expected


def scene(*, w=100, h=100):
    axis = _el(
        "axes_0",
        "axes",
        aspect="auto",
        xlim=[1, 0],
        ylim=[1, 10],
        xscale="linear",
        yscale="log",
        invert_x=True,
        invert_y=False,
    )
    axis["bbox"] = [0.05, 0.05, 0.9, 0.9]
    note = _el(NOTE, "text", text="label", fontsize=7)
    note.update(offset_pt=[0, 0], bbox=[0.45, 0.49, 0.10, 0.02])
    line = _el(LINE, "line", linewidth=1)
    line.update(
        data_fingerprint={"sha256": "line"},
        geometry=dict(stroke_pt=1, paths=[{"points": [[0.9, 0.5], [0.1, 0.5]]}]),
    )
    return {"size_mm": [w, h], "elements": [axis, line, note]}


def move(m, offsets):
    r = deepcopy(m)
    w, h = r["size_mm"]
    for gid, (dx, dy) in offsets.items():
        note = element(r, gid)
        note["offset_pt"] = [dx, dy]
        note["bbox"][0] += dx * ink.PT / w
        note["bbox"][1] -= dy * ink.PT / h
    return r


def test_label_on_a_slanted_reference_can_clear_ink_in_a_shallow_single_column():
    # 约 29 × 17.6 mm 的轴。原锚点在图中央，避开斜线需移动超过四分之一短边。
    m = scene(w=32.6, h=19.56)
    element(m, NOTE)["bbox"] = [0.328, 0.401, 0.344, 0.198]
    path = element(m, LINE)["geometry"]["paths"][0]
    path["points"] = [[0.05, 0.815], [0.95, 0.185]]
    hits, offsets = ink.inspect(m, plan=True)
    assert hits == {(NOTE, LINE)}
    dx, dy = offsets[NOTE]
    distance = (dx * dx + dy * dy) ** 0.5 * ink.PT
    assert 4.4 < distance < 5.3
    result = move(m, offsets)
    assert ink.applied(m, result, offsets)
    assert not ink.inspect(result)[0]
    # 多条曲线共享这一小块区域，保持更小的位移上限。
    element(m, LINE)["geometry"]["paths"].append({"points": [[0.1, 0.12], [0.9, 0.12]]})
    assert ink.inspect(m, plan=True) == (hits, {})


def test_real_space_nearest_clear_position_accounts_for_width_of_both_lines():
    m = scene()
    line = element(m, LINE)
    # 更近的上方空间还有另一条平行线。
    line["geometry"]["paths"].append({"points": [[0.2, 0.48], [0.7, 0.48]]})
    before = deepcopy(m)
    hits, offsets = ink.inspect(m, plan=True)
    assert hits == {(NOTE, LINE)}
    dx, dy = offsets[NOTE]
    assert dx == 0
    assert -dy * ink.PT == pytest.approx(1 + 0.25 + 0.5 * ink.PT, abs=0.001)
    after = move(m, offsets)
    assert ink.applied(m, after, offsets)
    assert ink.inspect(after, plan=True) == (set(), {})
    assert m == before


@pytest.mark.parametrize("role", ["line", "linecoll", "errorbar", "stem_series", "scatter"])
def test_vertical_segments_and_reversed_paths(role):
    m = scene()
    line = element(m, LINE)
    line["role"] = role
    line["geometry"]["paths"] = [dict(points=[[0.45, 0.92], [0.45, 0.08]])]
    hits, offsets = ink.inspect(m, plan=True)
    assert hits == {(NOTE, LINE)}
    assert offsets[NOTE][0] > 0
    assert not ink.inspect(move(m, offsets))[0]
    line["geometry"]["paths"][0]["points"].reverse()
    assert ink.inspect(m, plan=True) == (hits, offsets)


def test_markers_use_only_drawn_centers_and_stroke_diameter():
    m = scene()
    line = element(m, LINE)
    line["editable"].append({"prop": "marker", "value": "o"})
    assert ink.inspect(m, plan=True) == (set(), {})
    line["geometry"].update(marker_pt=7, marker_xy=[[0.5, 0.5]])
    _, offsets = ink.inspect(m, plan=True)
    assert abs(offsets[NOTE][1]) * ink.PT > 2.4
    line["geometry"]["marker_xy"] = [[0.2, 0.5]]
    _, offsets = ink.inspect(m, plan=True)
    assert abs(offsets[NOTE][1]) * ink.PT < 1.5


def test_band_clearance_is_a_reservation_and_not_a_pointless_move():
    m = scene()
    m["elements"].append(
        dict(
            gid="axes_0.band",
            role="fill",
            geometry=dict(
                paths=[
                    dict(
                        points=[[0.1, 0.455], [0.9, 0.455], [0.9, 0.545], [0.1, 0.545]], closed=True
                    )
                ]
            ),
        )
    )
    hits, offsets = ink.inspect(m, plan=True)
    assert hits == {(NOTE, LINE)}
    assert 5.74 <= hypot(*offsets[NOTE]) * ink.PT <= 5.76
    element(m, LINE)["geometry"]["paths"][0]["points"] = [[0.1, 0.25], [0.9, 0.25]]
    assert ink.inspect(m, plan=True) == (set(), {})


@pytest.mark.parametrize(
    "reason",
    [
        "locked",
        "attached",
        "rotated",
        "boxed",
        "manual",
        "huge",
        "nan",
        "shape",
        "path",
        "points",
        "alpha",
        "crop",
        "clip",
        "limits",
        "axis_hidden",
    ],
)
def test_no_unverified_moves(reason):
    m = scene()
    note, line, owner = m["elements"][2], m["elements"][1], m["elements"][0]
    if reason == "locked":
        owner["position_locked"] = True
    elif reason == "attached":
        note["is_callout"] = True
    elif reason in {"rotated", "boxed"}:
        note["editable"].append(
            dict(prop="rotation" if reason == "rotated" else "bbox_visible", value=1)
        )
    elif reason == "manual":
        note["offset_pt"] = [1, 1]
    elif reason == "huge":
        line["geometry"]["paths"][0]["points"] = [[0.5, 0.5]] * (ink.MAX_POINTS + 1)
    elif reason == "nan":
        line["geometry"]["paths"][0]["points"][0][0] = float("nan")
    elif reason == "shape":
        line["geometry"] = True
    elif reason == "path":
        line["geometry"]["paths"].append(None)
    elif reason == "points":
        line["geometry"]["paths"][0]["points"] = 4
    elif reason == "alpha":
        line["editable"].append(dict(prop="alpha", value=0))
    elif reason == "crop":
        note["bbox"][0] = 0
    elif reason == "clip":
        line["clip_bbox"] = [0.1, 0.3, 0.1, 0.3]
    elif reason == "limits":
        m["size_mm"] = [100, -1]
    else:
        owner["editable"].append(dict(prop="visible", value=False))
    assert not ink.inspect(m, plan=True)[1]


def test_manual_choice_can_be_reported_but_never_reset():
    m = scene()
    for prop in ("offset_pt", "pos_frac", "pos_data"):
        hits, offsets = ink.inspect(m, [dict(gid=NOTE, prop=prop)], plan=True)
        assert hits == {(NOTE, LINE)} and not offsets
    other = _el("axes_0.texts_1", "text", text="label", fontsize=7)
    other.update(bbox=[0.44, 0.455, 0.12, 0.034])
    m["elements"].append(other)
    _, offsets = ink.inspect(m, plan=True)
    assert offsets[NOTE][1] < 0


@pytest.mark.parametrize(
    "fault",
    [
        "none",
        "line",
        "view",
        "label",
        "position",
        "offset",
        "other",
        "size",
        "ignore",
        "missing",
        "paths",
        "alpha",
        "clip",
        "warning",
    ],
)
def test_commit_only_after_redrawing_and_measuring_again(fault):
    m = scene()
    draws = []

    def render(patches):
        draws.append(deepcopy(patches))
        if not patches:
            return {"manifest": deepcopy(m)}
        after = move(m, {item["gid"]: item["value"] for item in patches})
        if fault == "line":
            element(after, LINE)["data_fingerprint"] = {"sha256": "wrong"}
        elif fault == "view":
            element(after, "axes_0")["editable"][1]["value"] = [0, 1]
        elif fault == "label":
            element(after, NOTE)["editable"][0]["value"] = "wrong"
        elif fault == "position":
            element(after, NOTE)["bbox"][0] += 0.002
        elif fault == "offset":
            element(after, NOTE)["offset_pt"] = [0, 0]
        elif fault == "other":
            element(after, "axes_0")["bbox"][0] += 0.1
        elif fault == "size":
            after["size_mm"] = [110, 100]
        elif fault == "missing":
            after["elements"].remove(element(after, LINE))
        elif fault == "warning":
            return {"manifest": after, "warnings": ["unsupported"]}
        elif fault == "paths":
            element(after, LINE).pop("geometry")
        elif fault == "alpha":
            element(after, LINE)["editable"].append(dict(prop="alpha", value=0))
        elif fault == "clip":
            element(after, LINE)["clip_bbox"] = [0, 0, 0.1, 0.1]
        elif fault == "ignore":
            after = deepcopy(m)
        return {"manifest": after}

    panel = q.Panel("p", "sample.py", [], [0, 0, 100, 100], render, manifest=deepcopy(m))
    left = q._clear_notes(panel)
    if fault == "none":
        assert not left and len(draws) == 1
        assert panel.patches == draws[0] and panel.patches[0]["prop"] == "offset_pt"
        assert not q._clear_notes(panel)
        assert len(draws) == 1
    else:
        assert left == {(NOTE, LINE)}
        assert len(draws) == 2 and draws[-1] == []
        assert panel.manifest == m and panel.patches == []


def test_a_prior_manual_anchor_survives_the_post_layout_pass():
    keep = [{"gid": NOTE, "prop": "pos_data", "value": [4, 0.5]}]
    p = q.Panel(
        "p", "manual.py", keep, [0, 0, 100, 100], lambda _: pytest.fail("manual"), manifest=scene()
    )
    assert q._clear_notes(p) == {(NOTE, LINE)}
    assert not p.patches


def _padded_corner():
    m = scene()
    m["elements"] = m["elements"][:1] + [
        dict(_el("axes_0.xticks", "ticks"), tick_pad_pt=3.5),
        dict(_el("axes_0.xticklabels_0", "ticklabel", text="0"), bbox=[0.04, 0.955, 0.03, 0.02]),
        dict(_el("axes_0.yticklabels_0", "ticklabel", text="0"), bbox=[0.02, 0.94, 0.03, 0.02]),
    ]
    return m


def test_default_tick_corner_moves_only_once_and_keeps_non_corner_cases():
    m = _padded_corner()
    left = q._clashes(m)
    assert len(left) == 1 and next(iter(left))[0] == interference.CHECK_TEXT_OVERLAP

    def draw(patches):
        moved = deepcopy(m)
        if patches:
            patch = patches[0]
            assert patch["gid"] == "axes_0.xticks" and patch["prop"] == "tick_label_pad"
            assert patch["value"] == pytest.approx(3.5 + 0.65 / ink.PT, abs=0.001)
            element(moved, "axes_0.xticklabels_0")["bbox"][1] = 0.969
        return {"manifest": moved}

    p = q.Panel("p", "sample.py", [], [0, 0, 100, 100], draw, manifest=m, size_mm=[100, 100])
    remaining = q._untangle_ticks(p, left)
    assert not remaining and len(p.patches) == 1
    assert not q._untangle_ticks(p, remaining)
    assert len(p.patches) == 1
    p.manifest = m
    p.patches = []
    p.base = [dict(gid="axes_0.xticks", prop="tick_label_pad", value=3.5)]
    assert not q._clear_tick_corners(p, set(left)) and p.manifest == m
    p.base = []
    element(m, "axes_0.xticks")["tick_pad_pt"] = 3
    assert q._untangle_ticks(p, left) == left and not p.patches


@pytest.mark.parametrize("outcome", ["resolved", "no_effect", "other_label", "manual", "none"])
def test_corner_trial_and_font_repair_share_one_frame_with_a_clean_fallback(monkeypatch, outcome):
    m = _padded_corner()
    target = {"axes_0.xticks": 8}
    profile = {"name": "joint"}
    size = {"gid": "figure", "prop": "size_mm", "value": [90, 80]}
    font = {"gid": "axes_0.xticks", "prop": "fontsize", "value": 8}
    manual = {"gid": "axes_0.xticks", "prop": "tick_label_pad", "value": 3.5}
    base = [manual] if outcome == "manual" else []
    if outcome == "none":
        element(m, "axes_0.xticklabels_0")["bbox"][1] = 0.98
    had = q._clashes(m)
    draws = []

    def with_fonts(p, rule, targets, before):
        assert rule == profile and targets == target and before == had
        assert p.patches[: len(base) + 1] == [*base, size] and font not in p.patches
        draws.append(deepcopy(p.patches))
        p.patches = [*p.patches, font]
        now = deepcopy(m)
        if len(draws) == 1 and outcome in ("resolved", "other_label"):
            t = element(now, "axes_0.xticklabels_0")
            t["bbox"][1] = 0.98
            if outcome == "other_label":
                now["elements"].append(dict(t, gid="axes_0.xticklabels_1"))
        p.manifest = now

    monkeypatch.setattr(q, "_spec_with_fonts", with_fonts)
    p = q.Panel(
        "p",
        "sample.py",
        base,
        [0, 0, 100, 100],
        pytest.fail,
        patches=[*base, size],
        manifest=m,
        size_mm=[100, 100],
    )
    result = q._untangle_ticks(p, had, spec=(profile, target))
    assert result == ({} if outcome == "resolved" else had)
    assert len(draws) == (2 if outcome in ("no_effect", "other_label") else 1)
    assert p.patches == [*draws[-1], font]
    if outcome == "resolved":
        assert len(p.patches) == 3 and p.patches[1]["prop"] == "tick_label_pad"
    else:
        assert p.patches == [*base, size, font] and p.manifest == m


GID = "axes_0.legend"


def key_scene(ys=(0.1, 0.5, 0.9)):
    m = scene()
    data = element(m, LINE)
    data["bbox"] = [0.05, 0.09, 0.90, 0.82]
    data["geometry"]["paths"] = [{"points": [[0.05, y], [0.95, y]]} for y in ys]
    leg = _el(GID, "legend", loc="upper right", loc_anchor=None)
    leg.update(bbox=[0.73, 0.07, 0.2, 0.10])
    m["elements"].append(leg)
    return m


def reposition(m, anchor):
    n = deepcopy(m)
    leg = element(n, GID)
    leg["editable"] = [dict(prop="loc", value="lower left"), dict(prop="loc_anchor", value=anchor)]
    leg["bbox"] = [0.05 + 0.02 + anchor[0] * 0.9, 0.95 - 0.02 - anchor[1] * 0.9 - 0.1, 0.2, 0.1]
    return n


def test_legend_uses_first_clear_preset_before_considering_new_anchors():
    m = key_scene([0.1])
    plan = ink.legend_space(m, GID, q.LEGEND_INSIDE)
    ready, free = plan.ready, plan.anchor
    assert set(ready) == {
        "lower left",
        "lower center",
        "lower right",
        "center left",
        "center right",
    }
    assert free is None
    # 即使预设能避开数据，也必须避开已有标注。
    element(m, NOTE)["bbox"] = [0.78, 0.84, 0.10, 0.04]
    plan = ink.legend_space(m, GID, q.LEGEND_INSIDE)
    ready, free = plan.ready, plan.anchor
    assert "lower right" not in ready and "lower left" in ready
    # 不能把普通文字变成原稿不合格的硬条件。
    n = key_scene([])
    element(n, NOTE)["bbox"] = [0.78, 0.11, 0.10, 0.04]
    assert not q.legend_issues(n)
    assert q.legend_issues(n, avoid_notes=True) == [{"legend": GID, "kind": "text"}]


def test_tall_opaque_legend_uses_anchored_margin_and_keeps_a_safe_fallback():
    m = key_scene([0.35, 0.55])
    leg = element(m, GID)
    leg["bbox"] = [0.73, 0.07, 0.2, 0.87]  # 上沿 2 mm，下沿只有 1 mm。
    leg["legend_cover"] = {"opaque": True, "status": "ok"}
    plan = ink.legend_space(m, GID, q.LEGEND_INSIDE)
    assert plan.blocked == set(q.LEGEND_INSIDE) - {"upper right"}
    assert not plan.ready and plan.anchor is None
    for cover in (None, {"status": "ok", "opaque": False}, {"status": "unknown", "opaque": True}):
        leg["legend_cover"] = cover
        assert not ink.legend_space(m, GID, q.LEGEND_INSIDE).blocked


def test_padding_alone_cannot_send_an_inside_candidate_to_the_back():
    m = key_scene([0.071, 0.171, 0.27, 0.36, 0.45, 0.54, 0.63, 0.72, 0.81, 0.9])
    element(m, GID)["legend_cover"] = {"opaque": True, "status": "ok"}
    plan = ink.legend_space(m, GID, q.LEGEND_INSIDE)
    assert not plan.ready and plan.anchor is None
    assert {"lower left", "center right"} <= plan.blocked
    # 曲线只擦到上沿，预判不能排除轴内摆法。
    assert "upper left" not in plan.blocked


@pytest.mark.parametrize("outside_fits", [True, False])
def test_delayed_presets_are_retried_if_actual_outside_draw_is_blocked(outside_fits):
    m = key_scene([0.05 + 0.06 * j for j in range(16)])
    element(m, GID)["legend_cover"] = {"opaque": True, "status": "ok"}
    attempts = []

    def draw(patches):
        candidate = {x["prop"]: x["value"] for x in patches}
        above = bool(candidate.get("loc_anchor"))
        attempts.append(above)
        result = deepcopy(m)
        if above and outside_fits:
            element(result, GID)["bbox"] = [0.1, -0.09, 0.2, 0.1]
        elif not above:
            # 重新渲染后可用范围与预测不同。
            element(result, LINE)["geometry"]["paths"] = [{"points": [[0.1, 0.6], [0.9, 0.6]]}]
            element(result, GID)["bbox"] = [0.07, 0.07, 0.2, 0.1]
        return {"manifest": result}

    p = q.Panel("p", "sample.py", [], [0, 0, 100, 100], draw, manifest=m, size_mm=[100, 100])
    assert q._fix_legends(p, grow=True)
    assert attempts == ([True] if outside_fits else [True, False])
    assert not q.legend_issues(p.manifest)
    assert bool(next(x["value"] for x in p.patches if x["prop"] == "loc_anchor")) == outside_fits


def test_anchor_moves_whole_frame_without_touching_text_or_extending_the_page():
    m = key_scene()
    mark = element(m, NOTE)
    mark["bbox"] = [0.70, 0.12, 0.24, 0.76]
    orig = deepcopy(m)
    plan = ink.legend_space(m, GID, q.LEGEND_INSIDE)
    ready, free = plan.ready, plan.anchor
    assert not ready and free is not None and free[0] < 0.5
    assert ink.anchored(m, reposition(m, free), GID, free)
    assert m == orig
    # 没有足够空间的密集谱线不声称能放下。
    n = key_scene([0.05 + 0.06 * j for j in range(16)])
    assert ink.legend_space(n, GID, q.LEGEND_INSIDE) == ink.LegendSpace([])


@pytest.mark.parametrize(
    "change",
    [
        "fingerprint",
        "text",
        "outside",
        "anchor",
        "datum",
        "cutoff",
        "missing",
        "scale",
        "fill",
        "marker",
    ],
)
def test_free_legend_rechecks_the_actual_draw(change):
    m = key_scene()
    at = ink.legend_space(m, GID, q.LEGEND_INSIDE).anchor
    r = reposition(m, at)
    leg = element(r, GID)
    line = element(r, LINE)
    x, y, w, h = leg["bbox"]
    if change == "fingerprint":
        line["data_fingerprint"] = {}
    elif change == "text":
        element(r, NOTE)["editable"][0]["value"] = "changed"
    elif change == "outside":
        leg["bbox"][0] = 0.78
    elif change == "anchor":
        leg["editable"][1]["value"] = [0.8, 0.3]
    elif change == "datum":
        leg["bbox"][1] = 0.43
    elif change == "cutoff":
        leg["bbox"][0] = 0.79
        leg["clip_bbox"] = [0.05, 0.05, 0.9, 0.9]
    elif change == "missing":
        line.pop("geometry")
    elif change == "scale":
        r["size_mm"][0] *= 1.5
    elif change == "fill":
        for obj in (m, r):
            element(obj, LINE)["role"] = "fill"
        line["geometry"]["paths"] = [
            {"closed": True, "points": [[0.05, 0.07], [0.95, 0.07], [0.95, 0.92], [0.05, 0.92]]}
        ]
    elif change == "marker":
        line["editable"].append(dict(prop="marker", value="o"))
        line["geometry"].update(marker_xy=[[x + w / 2, y + h + 0.01]], marker_pt=9)
    assert not ink.anchored(m, r, GID, at)


@pytest.mark.parametrize(
    "change", ["oversize", "inset", "custom", "unknown", "locked", "hidden", "ambiguous", "opaque"]
)
def test_no_anchor_guesses_on_unmeasured_geometry(change):
    m = key_scene()
    axis = element(m, "axes_0")
    leg = element(m, GID)
    if change == "oversize":
        leg["bbox"][2] = 1
    if change == "inset":
        axis["inset_of"] = "axes_2"
    if change == "custom":
        leg["editable"][1]["value"] = [0.4, 0.3]
    if change == "unknown":
        leg["editable"][0]["value"] = "best"
    if change == "locked":
        axis["position_locked"] = True
    if change == "hidden":
        leg["editable"].append(dict(prop="visible", value=False))
    if change == "ambiguous":
        leg["bbox"][0] -= 0.05
    if change == "opaque":
        element(m, LINE)["role"] = "image"
    assert ink.legend_space(m, GID, q.LEGEND_INSIDE) is None


def test_one_large_legend_tracks_shared_body_without_erasing_its_hierarchy():
    a, b = chart(7), chart(12)
    a["elements"] = [e for e in a["elements"] if not e["gid"].startswith(GID)]
    p = choices(a, b)
    assert p[1][GID] == 8 and p[1][GID + ".title"] == 9
    assert 1 not in choices(a, b, protected={1})
    c = chart(8)
    p = choices(a, c)
    assert GID not in p.get(1, {}) and GID + ".title" not in p.get(1, {})


def _roundoff_panel():
    previous = [
        dict(gid="axes_0.xticks", prop="fontsize", value=8.0),
        dict(gid="figure", prop="size_mm", value=[71.9, 53.9]),
        dict(gid="axes_0", prop="position", value=[0.2, 0.1, 0.7, 0.8]),
    ]
    p = q.Panel(
        "p",
        "source.py",
        [],
        [2, 3, 71.9, 53.901],
        lambda _: None,
        manifest=_chart(),
        size_mm=[71.9, 53.9],
        patches=deepcopy(previous),
    )
    p.manifest["size_mm"] = p.size_mm
    p.patches[1]["value"][1] += 0.001
    p.patches[2]["value"][2] += 0.0001
    return p, previous, [2, 3, 71.9, 53.9, 71.9, 53.9]


def test_roundoff_requires_matching_measured_dimensions_and_all_four_edges():
    p, prior, geo = _roundoff_panel()
    assert q._roundoff(p, prior, geo)
    # 两个参数差距各自都不足 .01 mm，但最右端的差距叠加，不能复用。
    p.patches[2]["value"][0] += 0.0001
    assert not q._roundoff(p, prior, geo)


@pytest.mark.parametrize(
    "change",
    [
        "font",
        "offset_pt",
        "loc_anchor",
        "extra",
        "axes",
        "gid",
        "position",
        "box",
        "size",
        "locked",
        "fixed",
        "different",
        "multi",
        "duplicate",
        "missing",
        "broken",
    ],
)
def test_roundoff_does_not_consume_an_unverified_change(change):
    p, prior, geo = _roundoff_panel()
    match change:
        case "font":
            p.patches[0]["value"] += 0.01
        case "offset_pt" | "loc_anchor":
            gid = "axes_0.text_0" if change == "offset_pt" else "axes_0.legend"
            prior.append(dict(gid=gid, prop=change, value=[0.3, 0.1]))
            p.patches.append(dict(gid=gid, prop=change, value=[0.3, 0.1001]))
        case "extra":
            p.patches[1]["source"] = "test"
        case "axes":
            p.patches[2]["value"][3] += 0.001
        case "gid":
            p.patches[2]["gid"] = "axes_1"
        case "position":
            p.patches[2]["prop"] = "pos_frac"
        case "box":
            p.box[1] += 0.004
        case "size":
            p.patches[1]["value"][1] += 0.005
        case "locked":
            p.manifest["elements"][0]["position_locked"] = True
        case "fixed":
            p.equal_aspect = True
        case "different":
            p.size_mm[0] += 1
        case "multi":
            p.manifest = _chart(n=2)
        case "duplicate":
            p.patches.append(prior[-1])
            prior.append(prior[-1])
        case "missing":
            p.patches.pop()
            prior.pop()
        case "broken":
            p.patches[1]["value"] = [None, "9"]
    assert not q._roundoff(p, prior, geo)


@pytest.mark.parametrize("delta,reuse", [(0.001, True), (0.004, False)])
def test_last_round_reuses_only_rendered_patches_and_keeps_real_dimensions(
    monkeypatch, delta, reuse
):
    from test_quicklayout import _grid_solver, _plan, _shrinking

    monkeypatch.setattr(q, "licensed", lambda: True)
    seen = []

    def solve(payload):
        result = _grid_solver(payload)
        rnd = payload["round"]
        seen.append(rnd)
        for op in result["ops"]:
            if op["op"] in ("panel.place", "figure.size"):
                op["h"] = 48 if rnd == 1 else 50 if rnd == 2 else 50 + delta
        if rnd >= 2:
            for p in payload["panels"]:
                result["ops"].append(
                    dict(
                        op="axes.position",
                        ref=p["ref"],
                        element_ref="e1",
                        x=0.2,
                        y=0.15,
                        w=0.7,
                        h=0.7,
                    )
                )
        return result

    panels, calls = zip(*[_shrinking(k, lambda *_: 0) for k in ("a", "b")], strict=True)
    result = _plan(list(panels), solver=solve)
    assert seen == [1, 2, 3]
    for p, c, res in zip(panels, calls, result["panels"], strict=True):
        assert c["n"] == (3 if reuse else 4)
        expected = 50 if reuse else 50 + delta
        assert p.size_mm == [72.5, expected] and p.box[3] == expected
        assert res["box"] == p.box and c["patches"] == p.patches
        assert next(x["value"] for x in p.patches if x["prop"] == "size_mm") == p.size_mm


def test_matching_between_axes_requires_consistency_within_each_axis():
    m = _chart(8, 9, n=2)
    for e in m["elements"]:
        if e["gid"].startswith("axes_1.") and e["role"] in ("ticks", "axis_label"):
            next(prop for prop in e["editable"] if prop["prop"] == "fontsize")["value"] += 3
    axes = [element(m, f"axes_{i}") for i in range(2)]
    source = {"p": (m, axes)}
    equal_ticks = {"axes_1.xticks": 8, "axes_1.yticks": 8}
    expected = {**equal_ticks, "axes_1.xlabel": 9, "axes_1.ylabel": 9}
    assert layoutfonts.match_roles(source, {}, set()) == {"p": expected}
    assert not layoutfonts.match_roles(source, {}, {"p"})
    # 在同一轴里单独强调了纵标题，保留这一级文字的差别。
    element(m, "axes_1.ylabel")["editable"][-1]["value"] += 1
    assert layoutfonts.match_roles(source, {}, set()) == {"p": equal_ticks}
    element(m, "axes_1.xticks")["editable"][0]["mixed"] = True
    assert not layoutfonts.match_roles(source, {}, set())


def test_preserving_one_hierarchy_cannot_invert_another():
    groups = {
        "tick": {"axes_0.xticks": 9},
        "label": {"axes_0.xlabel": 10},
        "title": {"axes_0.title": 11},
        "suptitle": {"figure.suptitle": 12},
    }
    # 轴标题不能比总标题还大。撤回它的调整后还要再次核对轴标签和刻度。
    goals = {"title": 14, "label": 13, "tick": 12}
    layoutfonts._hierarchy(groups, goals)
    assert not goals


def test_column_major_numbers_read_the_whole_column_before_the_next_one():
    panels = [q.Panel(key, "demo.py", [], [0, 0, 1, 1], lambda _: None) for key in "ecabd"]
    labels = [{"key": p.key} for p in panels]
    grid = {"cells": {"e": [2, 1], "d": [0, 1], "c": [3, 0], "b": [1, 0], "a": [0, 0]}}
    # (b) 已经在画布上，排版范围内要跳过它。面板数组与字典顺序都不作数。
    assert list(q._number_page(panels, labels, grid, {1})) == list("adbec")
    assert q._number_page(panels, labels, grid, {1}, column_major=True) == {
        "a": 0,
        "b": 2,
        "c": 3,
        "d": 4,
        "e": 5,
    }


def test_a_larger_name_stays_strictly_larger_after_both_reach_the_floor():
    # 刻度 6 / 轴名 7：刻度抬到 7 下限时，轴名整组跟到 8，不能压成一样大。
    small, large = chart(6), chart(8)
    got = choices(small, large, absolute_min_font_size_pt=5, min_effective_font_size_pt=7)
    for i, m in enumerate((small, large)):

        def size(gid, i=i, m=m):
            own = next(v["value"] for v in element(m, gid)["editable"] if v["prop"] == "fontsize")
            return got.get(i, {}).get(gid, own)

        assert size("axes_0.xticks") == 7
        assert size("axes_0.xlabel") == 8
        assert size("axes_0.title") > size("axes_0.xlabel")
        assert size("axes_0.title") > size("axes_0.legend.title") > size("axes_0.legend")


def test_equal_sizes_are_allowed_only_when_the_ceiling_leaves_no_room():
    got = choices(
        chart(6),
        chart(8),
        absolute_min_font_size_pt=5,
        min_effective_font_size_pt=7,
        max_font_size_pt=7,
        legend_policy={"max_font_size_pt": 7},
    )
    assert got[1]["axes_0.xticks"] == got[1]["axes_0.xlabel"] == 7


def test_a_flat_figure_follows_the_page_step_for_axis_names():
    # 一张原稿刻度、轴名、标题同号，另一张分级：轴名那一档整页一致，不能只有平号那张停在原处。
    flat = chart(8)
    for item in flat["elements"]:
        for prop in item.get("editable") or []:
            if prop["prop"] == "fontsize":
                prop["value"] = 8
    got = choices(flat, chart(8))
    assert got[0]["axes_0.xlabel"] == 9
    assert got[0]["axes_0.title"] >= 9


@pytest.mark.parametrize("missing", ["label", "axis_title_under_suptitle"])
def test_an_axis_without_one_text_level_does_not_abort_the_page(missing):
    """同页各轴的文字不必齐全：缺轴标签、或只有总标题没有轴标题时，照常协调其余文字。"""
    m = _chart(8, 12, n=2)
    if missing == "label":
        gone = {"axes_1.xlabel", "axes_1.ylabel"}
    else:
        gone = {"axes_1.title"}
        m["elements"].append(
            dict(_el("fig.suptitle", "text", text="All", fontsize=19), figure_label="suptitle")
        )
    m["elements"] = [e for e in m["elements"] if e["gid"] not in gone]
    other = _chart(13, 19, n=1)
    source = {
        "a": (m, [element(m, f"axes_{i}") for i in range(2)]),
        "b": (other, [element(other, "axes_0")]),
    }
    # 正反两种先后都要算完，不能因为某一轴少一级文字就整页报错。
    for order in (("a", "b"), ("b", "a")):
        result = layoutfonts.match_roles({k: source[k] for k in order}, {}, set())
        assert result["b"]["axes_0.xticks"] == 8
        assert not any(gid in gone for changes in result.values() for gid in changes)
