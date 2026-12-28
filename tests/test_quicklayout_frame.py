"""在已定图框内让出序号。候选与最终渲染须分别通过几何和数据检查。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from tavotto.engine import layoutframe as frame, quicklayout as q, quicklayoutfig as fig

PAD = q.FRAME_PAD_MM
LABEL = frame.label_size(8)


def props(**values):
    return [{"prop": prop, "value": value} for prop, value in values.items()]


def axis(i, bbox, aspect="1.0"):
    return {
        "role": "axes",
        "gid": f"axes_{i}",
        "resizable": True,
        "bbox": bbox,
        "editable": props(
            aspect=aspect,
            xlim=[8, 0],
            ylim=[0.25, 1],
            invert_x=True,
            invert_y=False,
            xscale="linear",
            yscale="log",
        ),
    }


def sheet(*, bar=None, pair=False, ink=None):
    items = [
        {"role": "figure", "gid": "figure", "ink_bbox": ink or [0.01, 0.01, 0.98, 0.90]},
        axis(0, [0.05, 0.08, 0.36, 0.60] if pair else [0.05, 0.08, 0.72, 0.6]),
    ]
    if pair:
        items.append(axis(1, [0.55, 0.08, 0.36, 0.60], "auto"))
    if bar:
        box = [0.81, 0.08, 0.03, 0.60] if bar == "vertical" else [0.05, 0.73, 0.72, 0.05]
        items.extend(
            [
                {**axis(2, box), "is_colorbar": True, "editable": []},
                {
                    "role": "colorbar",
                    "gid": "axes_2.colorbar",
                    "host_gid": "axes_0",
                    "editable": props(orientation=bar, vmin=-1, vmax=35, cmap="viridis"),
                },
            ]
        )
    return {"size_mm": [100, 60], "elements": items}


def field(e, key):
    return next(p for p in e["editable"] if p["prop"] == key)


def panel(**kw):
    patches = [{"gid": "figure", "prop": "size_mm", "value": [100, 60]}]
    return q.Panel(
        "p",
        "analysis.py",
        deepcopy(patches),
        [3, 5, 100, 60],
        lambda _: pytest.fail("无需重画"),
        patches=patches,
        manifest=sheet(**kw),
        size_mm=[100, 60],
        equal_aspect=True,
    )


def position(raw, gid, value):
    x, y, w, h = value
    e = next(e for e in raw["elements"] if e["gid"] == gid)
    e["bbox"] = [x, 1 - y - h, w, h]


def render_motion(raw, motion):
    out = deepcopy(raw)
    for gid, box in motion.boxes.items():
        position(out, gid, fig.position_value(box, motion.size))
    return out


def player(p, alter=None):
    # 每次重画从同一底稿应用完整覆盖，记录最后一帧，不能仅复原 Panel 对象。
    base = deepcopy(p.manifest)
    frames = []

    def draw(patches):
        raw = deepcopy(base)
        for patch in patches:
            if patch["prop"] == "position":
                position(raw, patch["gid"], patch["value"])
        resp = {"manifest": raw}
        frames.append(resp)
        if len(patches) > 1:
            raw["elements"][0]["ink_bbox"] = [0.01, 0.09, 0.98, 0.96]
            if alter:
                alter(resp)
        return resp

    p.render = draw
    return frames


def test_move_before_shrink_and_choose_the_closer_corner():
    raw = sheet()
    before = deepcopy(raw)
    start = fig.analyze(raw).mains[0].plot
    motion = frame.propose(raw, [1, 1, 18, 9], LABEL, PAD)
    # 垂直移动小于横向。量的是整个图的文字外沿，不是轴框本身。
    dy = PAD + LABEL[1] + frame.CLEARANCE_MM - 1
    left, top, right, bottom = start
    assert motion.boxes["axes_0"] == pytest.approx([left, top + dy, right, bottom + dy])
    assert frame.propose(raw, [1, 1, 18, 1], LABEL, PAD).boxes["axes_0"][1] == top
    assert motion.matched(render_motion(raw, motion), q.BOX_STABLE_MM)
    assert raw == before


@pytest.mark.parametrize("bar", ["horizontal", "vertical"])
def test_colorbar_shrinks_in_length_only_with_physical_gap_preserved(bar):
    raw = sheet(bar=bar)
    motion = frame.propose(raw, [1, 1, 1, 1], LABEL, PAD)
    left, t, r, b = motion.boxes["axes_0"]
    k = (r - left) / 72
    assert frame.MIN_SCALE < k < 1 and (b - t) / 36 == pytest.approx(k)
    want = [r + 4, t, r + 7, b] if bar == "vertical" else [left, b + 3, r, b + 6]
    assert motion.boxes["axes_2"] == pytest.approx(want)
    after = render_motion(raw, motion)
    assert motion.matched(after, q.BOX_STABLE_MM)
    after["elements"][2]["bbox"][0] += 0.002
    assert not motion.matched(after, q.BOX_STABLE_MM)


def test_do_not_use_visual_shrink_to_hide_unreadable_detail():
    raw = sheet()
    assert frame.propose(raw, [-12, -10, 1, 1], LABEL, PAD) is None
    raw["elements"][1]["bbox"][2] = 0.09
    assert frame.propose(raw, [1, 1, 1, 1], LABEL, PAD) is None
    assert frame.propose(raw, [1, 1, 10, 10], LABEL, PAD) is not None
    assert frame.propose(raw, [1, 1, 10, float("nan")], LABEL, PAD) is None


@pytest.mark.parametrize(
    "change",
    [
        {"position_locked": True},
        {"resizable": False},
        {"resizable": None},
        {"role": "axes3d"},
        {"bbox": None},
        {"bbox": [0, 0.1, 0, 0.2]},
        {"bbox": [0, 0.1, float("nan"), 0.2]},
        {"inset_of": "axes_0"},
        {"is_colorbar": True},
        {"gid": "axes_0"},
        {"bbox": [0.05, 0.08, 0.36, 0.6]},  # twin
    ],
)
def test_do_not_leave_part_of_a_grid_behind(change):
    raw = sheet(pair=True)
    assert frame.movable_grid(raw) is not None
    assert frame.movable_grid(raw, for_label=True) is not None
    raw["elements"][2].update(change)
    assert frame.movable_grid(raw) is None
    assert frame.movable_grid(raw, for_label=True) is None


@pytest.mark.parametrize("declared", [True, False])
def test_do_not_leave_part_of_a_grid_behind_even_when_two_mains_remain(declared):
    # 去掉小窗后仍有两个可移动主轴，单看主轴数不能发现小窗被落下。
    original = sheet(pair=True)
    third = axis(2, [0.16, 0.2, 0.1, 0.2])
    if declared:
        third["inset_of"] = "axes_0"
    original["elements"].append(third)
    analysis = fig.analyze(original)
    assert len(analysis.mains) == 2 and len(analysis.insets) == 1
    assert frame.movable_grid(original) is None
    assert frame.movable_grid(original, for_label=True) is None


@pytest.mark.parametrize(
    "alter",
    [
        lambda bar: bar.update(host_gid="axes_9"),
        lambda bar: bar.update(owner_gids=["axes_0", "axes_9"]),
        lambda bar: bar.update(gid="axes_1.colorbar"),
        lambda bar: field(bar, "orientation").update(value="horizontal"),
        lambda bar: field(bar, "vmin").update(value=35),
        lambda bar: field(bar, "vmax").update(value=float("inf")),
        lambda bar: field(bar, "cmap").update(value=None),
    ],
)
def test_unknown_color_scale_or_unreliable_bar_association_is_untouched(alter):
    raw = sheet(bar="vertical")
    assert frame.movable_grid(raw) is None
    alter(raw["elements"][-1])
    assert frame.propose(raw, [1, 1, 2, 9], LABEL, PAD) is None


@pytest.mark.parametrize(
    ("prop", "value"),
    [
        ("aspect", None),
        ("aspect", "-1.0"),
        ("aspect", "nan"),
        ("aspect", True),
        ("xlim", [8, 8]),
        ("ylim", [1, 1]),
        ("xlim", [8, 0, 2]),
        ("xlim", [8, False]),
        ("ylim", [0, float("nan")]),
        ("xscale", ""),
        ("yscale", None),
        ("invert_x", 1),
        ("invert_y", True),
    ],
)
def test_unknown_data_view_never_becomes_a_reusable_candidate(prop, value):
    raw = sheet()
    field(raw["elements"][1], prop)["value"] = value
    assert frame.propose(raw, [1, 1, 2, 9], LABEL, PAD) is None


def test_frozen_before_draw_does_not_alias_mutable_data_limits():
    raw = sheet()
    motion = frame.propose(raw, [1, 1, 2, 9], LABEL, PAD)
    position(raw, "axes_0", fig.position_value(motion.boxes["axes_0"], motion.size))
    assert motion.matched(raw, q.BOX_STABLE_MM)
    field(raw["elements"][1], "ylim")["value"][0] = 0.5
    assert not motion.matched(raw, q.BOX_STABLE_MM)


def test_motion_accounts_for_middle_axis_not_only_grid_bounds():
    raw = sheet(pair=True)
    for i, x in enumerate((0.04, 0.38, 0.72)):
        if i == 2:
            raw["elements"].append(axis(i, [x, 0.1, 0.20, 0.5]))
        else:
            raw["elements"][i + 1]["bbox"] = [x, 0.1, 0.20, 0.5]
    motion = frame.propose(raw, [1, 1, 2, 9], LABEL, PAD)
    drawn = render_motion(raw, motion)
    assert motion.matched(drawn, q.BOX_STABLE_MM)
    drawn["elements"][2]["bbox"][0] += 0.001
    assert not motion.matched(drawn, q.BOX_STABLE_MM)


@pytest.mark.parametrize("bar", [None, "vertical", "horizontal"])
def test_accept_only_one_draw_with_all_boxes_and_no_data_edits(bar):
    p = panel(bar=bar, pair=bar is None)
    base = deepcopy(p.base)
    draws = player(p)
    q._fit_frame(p, {}, 8)
    assert len(draws) == 1
    assert p.base == base
    assert p.patches[:1] == base
    assert {patch["gid"] for patch in p.patches[1:]} == {"axes_0", "axes_2" if bar else "axes_1"}
    assert {patch["prop"] for patch in p.patches[1:]} == {"position"}
    assert p.manifest is draws[-1]["manifest"]
    assert p.frame_miss is None
    q._fit_frame(p, {}, 8)
    assert len(draws) == 1


@pytest.mark.parametrize(
    "alter",
    [
        lambda es: es[0].update(ink_bbox=[0.01, 0.01, 0.85, 0.8]),
        lambda es: es[0].pop("ink_bbox"),
        lambda es: es[1]["bbox"].__setitem__(1, 0.4),
        lambda es: field(es[1], "aspect").update(value="auto"),
        lambda es: field(es[1], "xlim").update(value=[7, 1]),
        lambda es: field(es[1], "yscale").update(value="linear"),
        lambda es: field(es[3], "cmap").update(value="inferno"),
        lambda es: field(es[3], "vmin").update(value=-2),
        lambda es: es[2].update(resizable=False),
        lambda es: es[2].update(bbox=[0.80, 0.08, 0.03, 0.6]),
    ],
)
def test_reject_stale_ink_data_or_colorbar_then_restore_and_deduplicate(alter):
    p = panel(bar="vertical")
    source = deepcopy(p.manifest)
    draws = player(p, lambda resp: alter(resp["manifest"]["elements"]))
    q._fit_frame(p, {}, 8)
    assert len(draws) == 2
    assert p.patches == p.base
    assert p.manifest == source == draws[-1]["manifest"]
    assert isinstance(p.frame_miss, bytes) and len(p.frame_miss) == 32
    p.box[0] += 55
    q._fit_frame(p, {}, 8)
    assert len(draws) == 2  # 同一图内输入，整幅图的纸上位置无关
    q._fit_frame(p, {}, 9)
    assert len(draws) == 4  # 序号的大小变了须复测
    q._fit_frame(p, {}, 9)
    assert len(draws) == 4
    field(p.manifest["elements"][1], "ylim").update(value=[0.1, 1])
    q._fit_frame(p, {}, 9)
    assert len(draws) == 6


@pytest.mark.parametrize("prior,had", [(True, False), (False, True), (False, False)])
def test_a_new_collision_against_either_reference_rejects_the_motion(monkeypatch, prior, had):
    p = panel()
    before = p.manifest
    clash = {(q.interference.CHECK_TEXT_OVERLAP, ("axes_0.a", "axes_0.b")): 2}
    monkeypatch.setattr(q, "_clashes", lambda m: clash if prior or m is not before else {})
    draws = player(p)
    q._fit_frame(p, clash if had else {}, 8)
    assert p.patches == p.base and len(draws) == 2
    assert p.manifest == draws[-1]["manifest"] == before


def test_render_failure_is_not_a_geometric_verdict_and_cannot_poison_a_retry():
    p = panel()

    def fail_first(resp):
        if len(draws) == 1:
            resp["warnings"] = ["worker busy"]

    draws = player(p, fail_first)
    assert not q._fit_frame(p, {}, 8)
    assert len(draws) == 2 and p.patches == p.base and p.frame_miss is None
    assert q._fit_frame(p, {}, 8)
    assert len(draws) == 3 and p.patches != p.base and p.frame_miss is None


def test_other_exceptions_restore_the_warm_worker_before_propagation():
    p = panel()
    before = deepcopy(p.manifest)

    def fail(_):
        raise RuntimeError("worker reset")

    draws = player(p, fail)
    with pytest.raises(RuntimeError, match="worker reset"):
        q._fit_frame(p, {}, 8)
    assert len(draws) == 2 and p.patches == p.base
    assert p.manifest == before == draws[-1]["manifest"] and p.frame_miss is None


def test_a_failure_to_restore_is_fatal():
    p = panel()
    calls = []

    def fail(patches):
        calls.append(deepcopy(patches))
        return {"warnings": ["invalid"]}

    p.render = fail
    with pytest.raises(q.QuickLayoutError, match="render_failed"):
        q._fit_frame(p, {}, 8)
    assert len(calls) == 2 and calls[-1] == p.base and p.frame_miss is None


@pytest.mark.parametrize(
    "ink", [[1, 2, 3], [0, 0, 0, 1], [0, 0.9, 1, 0.4], [False, 0, 1, 1], [0, float("inf"), 1, 1]]
)
def test_an_unknown_or_unusable_ink_extent_does_not_trigger_a_trial(ink):
    p = panel(ink=ink)
    assert q._frame_margins(p) is None
    q._fit_frame(p, {}, 8)
    p.manifest["elements"][0].pop("ink_bbox")
    assert q._frame_margins(p) is None
    assert q._ink(p.manifest) == [0, 0, 1, 1]
    q._fit_frame(p, {}, 8)


def test_measurements_must_correspond_to_the_actual_figure_frame():
    p = panel()
    assert q._frame_margins(p) == pytest.approx([1, 0.6, 2, 6])
    p.box[2] += 0.051
    assert q._frame_margins(p) is None
    q._fit_frame(p, {}, 8)


def test_unserializable_local_annotations_do_not_block_a_trial_or_hide_a_failure():
    p = panel()
    p.manifest["opaque"] = object()
    draws = player(p, lambda r: r["manifest"]["elements"][1].update(resizable=False))
    q._fit_frame(p, {}, 8)
    assert p.frame_miss is None
    q._fit_frame(p, {}, 8)
    assert len(draws) == 4


@pytest.mark.parametrize("prop", ["x", "y"])
def test_leave_custom_label_positions_and_projection_labels_alone(prop):
    p = panel(ink=[0.20, 0.25, 0.90, 0.90])
    labels = [dict(ref="p1", x=3.5, y=5.5)]
    refs = {"p1": p}
    new = q._near_ink(labels, refs, 8)
    assert labels == [dict(ref="p1", x=3.5, y=5.5)]
    assert new[0]["x"] == 23
    assert new[0]["y"] == pytest.approx(20 - LABEL[1] - frame.LABEL_GAP_MM, abs=0.001)
    labels[0][prop] += 0.10
    assert q._near_ink(labels, refs, 8) == labels
    labels[0][prop] -= 0.10
    p.manifest["elements"][1]["role"] = "axes3d"
    assert q._near_ink(labels, refs, 8) == labels


def test_narrow_top_margin_uses_left_space_and_keeps_the_label_inside_the_frame():
    box = [10, 20, 40, 50]
    assert frame.near_ink(box, [28, 22, 49, 56], (11, 21), (6, 4)) == (21.35, 22)
    assert frame.near_ink(box, [18, 22, 49, 56], (11, 21), (6, 4)) is None
    assert frame.near_ink(box, [42, 39, 46, 57], (11, 21), (6, 4)) is None
    assert frame.near_ink(box, [20, 80, 45, 96], (11, 21), (6, 4)) is None


def test_scalar_geometry_hint_for_mixed_axes_carries_no_limits_names_or_identifiers():
    p = panel(pair=True)
    p.manifest["elements"][1]["label"] = "not-for-transfer"
    old = q._panel_input("p1", p)
    new = q._panel_input("p1", p, per_axis=True)
    assert [e.pop("equal_aspect") for e in new["elements"]] == [True, False]
    assert new == old
    assert {k for e in old["elements"] for k in e} == {"ref", "role", "main", "bbox"}
    assert "not-for-transfer" not in str(old)
    assert "axes_0" not in str(old)
    assert "xlim" not in str(old)


def test_single_image_and_colorbar_do_not_get_a_phantom_second_main_axis():
    p = panel(bar="vertical")
    new = q._panel_input("p1", p, per_axis=True)
    assert new == q._panel_input("p1", p)
    assert [e["main"] for e in new["elements"]].count(True) == 1


def with_data(p, levels=(5, 1)):
    for i, level in enumerate(levels):
        p.manifest["elements"].append(
            {
                "gid": f"axes_{i}.images_0",
                "role": "image",
                "label": "unshared-text",
                "layout_detail": level,
                "data_fingerprint": {"length": 111111, "identity": "unshared-bytes"},
            }
        )
    return p


def test_repeat_reuse_only_if_all_axes_are_pinned_and_have_comparable_demands():
    p = with_data(panel(pair=True), levels=(5, 4))
    for m in fig.analyze(p.manifest).mains:
        p.base.append(dict(gid=m.gid, prop="position", value=fig.position_value(m.plot, p.size_mm)))
    edits = deepcopy(p.base)
    assert not q._pinned_compound(p, edits)
    assert q._pinned_compound(p, edits, reuse=True)
    # 这次图片只重新量过尺寸，位移处于写回精度以内。
    edits[-1]["value"][0] += 0.0001
    assert q._pinned_compound(p, edits, reuse=True)
    edits[-1]["value"][0] += 0.0001
    assert not q._pinned_compound(p, edits, reuse=True)
    p.manifest["elements"][-1]["layout_detail"] = 1
    assert not q._pinned_compound(p, p.base, reuse=True)
    p.manifest["elements"][-1]["layout_detail"] = 4
    p.base.pop()
    assert not q._pinned_compound(p, p.base, reuse=True)


def test_tidy_leaves_a_repeated_pinned_image_group_alone(monkeypatch):
    # 上次排版写下的位置原样带回来时，收尾不能再在更紧的内框里重排一遍。
    p = with_data(panel(pair=True), levels=(5, 4))
    for m in fig.analyze(p.manifest).mains:
        p.base.append(dict(gid=m.gid, prop="position", value=fig.position_value(m.plot, p.size_mm)))
    p.patches = deepcopy(p.base)
    monkeypatch.setattr(q, "_layout_inside", lambda *_, **__: pytest.fail("不应重排"))
    assert not q._tidy_insides(
        [p],
        [],
        {"p": {}},
        tw=130,
        gap_mm=3,
        padding=2,
        profile={},
        label_pt=8,
        page_h=None,
        solver=None,
        bind=None,
        clearance={},
        automatic=True,
    )
    assert p.patches == p.base


@pytest.mark.parametrize(
    "alter",
    [
        lambda edits: edits.__setitem__(-1, edits[0]),
        lambda edits: edits[-1].update(value=[0.05, float("nan"), 0.3, 0.5]),
        lambda edits: edits[-1].update(value=None),
        lambda edits: edits[0].update(value=[100.001, 60]),
    ],
)
def test_malformed_or_changed_positions_do_not_count_as_repeated_placement(alter):
    p = panel()
    p.base.append(dict(gid="axes_0", prop="position", value=[0.05, 0.2, 0.3, 0.5]))
    edits = deepcopy(p.base)
    alter(edits)
    assert not q._same_placement(p.base, edits, p.size_mm)


@pytest.mark.parametrize(
    "canvas,grades,equal,limit,expected",
    [
        ("fit", (5, 1), True, 184, 184.5),
        ("fit", (5, 1), True, 300, 240),
        ("fit", (5, 1), True, None, 240),
        ("fit", (5, 4), True, 184, None),
        ("fit", (5, 1), False, 184, None),
        ("keep", (5, 1), True, 184, None),
    ],
)
def test_height_budget_is_geometry_only_and_independent_of_previous_fit(
    monkeypatch, canvas, grades, equal, limit, expected
):
    monkeypatch.setattr(q, "licensed", lambda: True)
    p = with_data(panel(pair=True), grades)
    if not equal:
        field(p.manifest["elements"][1], "aspect").update(value="auto")
    raw = deepcopy(p.manifest)
    p.render = lambda patches: {"manifest": deepcopy(raw)}
    profile = dict(widths_mm={"single": 100}, severity={})
    if limit:
        profile["max_height_mm"] = limit
    requests = []

    def inspect(request):
        requests.append(deepcopy(request))
        return {"error": "page_too_small"}

    for height in (90, 255):
        with pytest.raises(q.QuickLayoutError, match="page_too_small"):
            q.plan_figure(
                p,
                page=dict(w=100, h=height),
                target="single",
                canvas=canvas,
                profile=profile,
                label_pt=8,
                fix_spec=False,
                solver=inspect,
            )
    assert len(requests) == 2
    for height, r in zip((90, 255), requests, strict=True):
        a = r["arrange"]
        assert a["page_h"] == height and a["canvas"] == canvas
        if expected:
            assert a["height_limit_mm"] == expected
            assert [m["detail_level"] for m in r["axes"]] == list(grades)
        else:
            assert "height_limit_mm" not in a
        assert not any(
            word in str(r) for word in ("unshared-", "111111", "xlim", "axes_0", "analysis.py")
        )


def tiled(grade=5):
    p = panel(ink=[0.07, 0.09, 0.94, 0.89])
    p.manifest["elements"][1:] = [
        axis(i, [0.15 + 0.43 * (i % 2), 0.12 + 0.4 * (i // 2), 0.32, 0.27]) for i in range(4)
    ]
    return with_data(p, levels=(grade,) * 4)


@pytest.mark.parametrize("fit", [True, False])
def test_equally_dense_image_grids_can_compare_two_orientations_only_in_fit(fit):
    data = {"a": tiled(4).manifest, "b": tiled().manifest}
    assert q._space_needs(data, fit=fit) == ({"a": 4, "b": 5} if fit else {})
    data["c"] = tiled().manifest
    assert not q._space_needs(data, fit=fit)


@pytest.mark.parametrize(
    "condition", ["few", "locked", "ordinary", "no view", "inset", "bar", "duplicate"]
)
def test_same_grade_alone_cannot_authorize_an_image_pair(condition):
    p = tiled()
    parts = p.manifest["elements"]
    if condition == "few":
        parts.pop(4)
    if condition == "locked":
        parts[1]["position_locked"] = True
    if condition == "ordinary":
        field(parts[2], "aspect")["value"] = "auto"
    if condition == "no view":
        field(parts[2], "xlim")["value"] = None
    if condition == "inset":
        parts.append(axis(5, [0.17, 0.15, 0.06, 0.09]))
    if condition == "bar":
        parts.extend(sheet(bar="vertical")["elements"][-2:])
        parts[-2]["gid"] = "axes_5"
    if condition == "duplicate":
        parts.append(deepcopy(parts[1]))
    assert frame.grid_view(p.manifest) is None
    assert (frame.grid_view(p.manifest, allow_mixed=True) is not None) == (condition == "ordinary")
    assert not q._space_needs({"a": p.manifest, "b": tiled().manifest}, fit=True)


@pytest.mark.parametrize("above", [True, False])
def test_only_unprinted_space_is_recovered_in_an_image_grid(above):
    p = tiled()
    if not above:
        p.manifest["elements"][0]["ink_bbox"][1] = 0.045
    edges = q._frame_mm(p)
    margins = q._frame_margins(p)
    fitted = q._image_frame(p, edges, 8)
    left, top, right, bottom = [
        n - v + m - PAD for n, v, m in zip(fitted, edges, margins, strict=True)
    ]
    expected = (0, LABEL[1] + frame.CLEARANCE_MM) if above else (LABEL[0] + frame.CLEARANCE_MM, 0)
    assert (left, top) == pytest.approx(expected, abs=0.0001)
    assert (right, bottom) == pytest.approx((0, 0), abs=0.0001)
    p.box[2] += 5
    assert q._image_frame(p, edges, 8) == edges


@pytest.mark.parametrize("mixed", [True, False])
@pytest.mark.parametrize(
    "automatic,changed",
    [(False, "none"), (True, "none"), (True, "limits"), (True, "scale"), (True, "missing")],
)
def test_tidy_image_frame_restores_the_worker_if_axis_view_changes(
    monkeypatch, automatic, changed, mixed
):
    p = tiled()
    if mixed:
        for e in p.manifest["elements"][2:]:
            if e.get("role") == "axes":
                field(e, "aspect")["value"] = "auto"
    draws = player(p)
    before = deepcopy(p.manifest)
    old_frame = q._frame_mm(p)
    seen = []

    def arrange(pic, *_, frame):
        seen.append(frame)
        pic.patches = [
            *pic.patches,
            dict(gid="axes_2", prop="position", value=[0.13, 0.17, 0.32, 0.27]),
        ]
        q._render(pic, pic.patches)
        if changed == "limits":
            field(pic.manifest["elements"][3], "ylim")["value"][1] += 0.01
        if changed == "scale":
            field(pic.manifest["elements"][3], "xscale")["value"] = "log"
        if changed == "missing":
            pic.manifest["elements"].pop(3)

    monkeypatch.setattr(q, "_layout_inside", arrange)
    monkeypatch.setattr(q, "check", lambda *args, **kw: [])
    outcome = q._tidy_insides(
        [p],
        [],
        {"p": {}},
        tw=130,
        gap_mm=3,
        padding=2,
        profile={},
        label_pt=8,
        page_h=86,
        solver=None,
        bind=None,
        clearance={},
        automatic=automatic,
    )
    assert (seen[0] != old_frame) is automatic
    if automatic and changed != "none":
        assert not outcome
        assert p.manifest == draws[-1]["manifest"] == before
        assert len(draws) == 2 and p.patches == p.base
    else:
        assert outcome and len(draws) == 1


@pytest.mark.parametrize(
    "change", ["none", "trial", "draw", "solver", "intermittent", "unsafe", "manual"]
)
def test_only_identical_exhausted_fixed_page_failures_stop_before_stalling(monkeypatch, change):
    monkeypatch.setattr(q, "licensed", lambda: True)
    monkeypatch.setattr(q, "target_width", lambda *_: 205)
    attempts = []
    draws = {}

    def picture(key):
        p = panel(ink=[-0.02, 0.09, 0.96, 0.98])
        p.key = key
        draws[key] = 0
        raw = deepcopy(p.manifest)

        def render(patches):
            draws[key] += 1
            m = deepcopy(raw)
            if change == "draw":
                m["elements"][1]["editable"][-1]["value"] = draws[key] * 0.0001
            if change == "unsafe":
                m["opaque"] = object()
            return {"manifest": m}

        p.render = render
        return p

    def solver(request):
        attempts.append(request["round"])
        ops = []
        for i, p in enumerate(request["panels"]):
            x = 1.5 + 102 * i
            ops += [
                dict(op="panel.place", ref=p["ref"], x=x, y=1.5, w=100, h=60),
                dict(op="figure.size", ref=p["ref"], w=100, h=60),
                dict(op="label.place", ref=p["ref"], x=x + 0.5, y=2),
            ]
        return {"ops": ops, "extra": request["round"] if change == "solver" else 0}

    def motion(*_):
        return change != "intermittent"

    monkeypatch.setattr(q, "_fit_frame", motion)

    def failed(*args, **kw):
        delta = 0.00001 * len(attempts) if change == "trial" else 0.0
        return [{"metric": "edge", "ref": "a", "mm": -2 - delta}]

    monkeypatch.setattr(q, "check", failed)
    with pytest.raises(q.QuickLayoutError, match="page_too_small: edge") as exc:
        q.plan(
            [picture("a"), picture("b")],
            [],
            page={"w": 205, "h": 65, "margin": 2},
            target="page",
            gap_mm=3,
            profile={},
            label_pt=8,
            fix_spec=False,
            canvas="keep",
            columns=2 if change == "manual" else None,
            solver=solver,
            figure_solver=solver,
        )
    assert exc.value.code == "page_too_small"  # 固定画布排不下：界面建议加宽画布
    if change == "none":
        assert attempts == [1, 2, 3]
    else:
        assert len(attempts) > 3
    # 两轮失败都必须真画，不能将上次未验收的覆盖当作成功命中。
    assert all(n >= len(attempts) + 1 for n in draws.values())


@pytest.mark.parametrize("hosts", [[], ["axes_1"], ["axes_0", "axes_1"]])
def test_a_shared_or_unassociated_colorbar_cannot_supply_a_margin(hosts):
    analysis = fig.analyze(sheet(bar="vertical"))
    assert len(frame.bar_margins(analysis)) == 4
    analysis.colorbars[0].hosts = hosts
    assert frame.bar_margins(analysis) == ()


@pytest.mark.parametrize("orientation", ["vertical", "horizontal"])
@pytest.mark.parametrize("mode", ["stable", "moved", "old", "failed"])
def test_single_colorbar_needs_a_second_measurement_only_if_its_ink_moves(
    monkeypatch, orientation, mode
):
    monkeypatch.setattr(q, "licensed", lambda: True)
    p = panel(bar=orientation)

    def adjust(reply):
        if mode == "stable":
            return
        entries = reply["manifest"]["elements"]
        left, top, _, _ = entries[2]["bbox"]
        # 主轴刻度不动。只有色条的新端点数字向上或向左探出 1 mm。
        if orientation == "vertical":
            box = [left + 0.035, top - 1 / 60, 0.02, 0.025]
        else:
            box = [left - 0.01, top + 0.06, 0.02, 0.025]
        entries.append({"gid": "axes_2.endpoint", "role": "ticklabel", "bbox": box})

    frames = player(p, adjust)
    inputs = []

    def solve(request):
        inputs.append(request["axes"][0])
        if len(inputs) > 1 and mode == "failed":
            return {"error": "page_too_small"}
        ops = [
            dict(op="figure.size", ref="f", w=100, h=60),
            dict(op="axes.position", ref="f", element_ref="e1", x=0.1, y=0.15, w=0.72, h=0.6),
        ]
        return {"ops": ops, "col_class": mode != "old"}

    q.plan_figure(
        p,
        page=dict(w=100, h=60),
        target="page",
        canvas="keep",
        profile=dict(widths_mm={"single": 100}, severity={}),
        label_pt=8,
        fix_spec=False,
        solver=solve,
        pro_caps=frozenset({q.CAP_SOLO}),
    )
    assert len(inputs) == (1 if mode in ("stable", "old") else 2)
    if len(inputs) == 2:
        after = inputs[1]
        i = int(orientation == "vertical")
        assert (after["bbox"][i] - after["deco_ink"][i]) * (100, 60)[i] == pytest.approx(
            1, abs=0.001
        )
    assert fig.analyze(frames[-1]["manifest"]).mains[0].plot == pytest.approx([10, 9, 82, 45])
