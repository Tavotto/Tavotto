"""一张脚本已排好的组图缩进窄栏。先试原样，修整失败时连同热态一起撤回。"""

from copy import deepcopy

import pytest

from tavotto.engine import quicklayout as q, quicklayoutfig as f

COLLISION = (q.interference.CHECK_TEXT_OVERLAP, ("axes_1.xticklabels_1", "axes_1.xticklabels_2"))


def _axes(i, x, *, y=0.2, equal=False):
    return {
        "gid": f"axes_{i}",
        "role": "axes",
        "resizable": True,
        "bbox": [x, y, 0.3, 0.3],
        "editable": [{"prop": "aspect", "value": "equal" if equal else "auto"}],
    }


def _label(i, x):
    return {
        "gid": f"fig.texts_{i}",
        "role": "text",
        "bbox": [x, 0.11, 0.04, 0.06],
        "anchor": [x, 0.11],
        "drag_prop": "pos_frac",
        "editable": [{"prop": "text", "value": "ab"[i]}],
    }


def _ticks(i):
    return {
        "gid": f"axes_{i}.yticks",
        "role": "ticks",
        "tick_pad_pt": 3.5,
        "bbox": [0.03 + i * 0.45, 0.2, 0.05, 0.3],
    }


def _plate(*, equal=True, labels=False, crowded=False, ink=None):
    content = [
        {
            "gid": "figure",
            "role": "figure",
            "ink_bbox": ink if ink is not None else [0.001, 0.1, 0.96, 0.95],
        },
        _axes(0, 0.10, equal=equal),
        _axes(1, 0.55),
        _ticks(0),
        _ticks(1),
    ]
    if labels:
        content.extend([_label(0, 0.09), _label(1, 0.54)])
    if crowded:
        for i, x in enumerate((0.60, 0.64), start=1):
            content.append(
                {
                    "gid": f"axes_1.xticklabels_{i}",
                    "role": "ticklabel",
                    "bbox": [x, 0.53, 0.055, 0.05],
                    "editable": [{"prop": "text", "value": str(i)}],
                }
            )
    manifest = {"elements": content, "size_mm": [100, 80]}
    edits = [{"gid": "axes_0.title", "prop": "fontsize", "value": 8}]
    return q.Panel(
        key="k",
        rel_id="grid.pdf",
        base=list(edits),
        box=[5, 4, 100, 80],
        render=lambda _: pytest.fail("不应重画"),
        patches=list(edits),
        manifest=manifest,
        size_mm=[100, 80],
        equal_aspect=equal,
    )


def _player(panel, corrupt=None):
    """重放轴与标签在覆盖中指定的位移。拒绝候选时，最后一帧也要回到起点。"""
    start = deepcopy(panel.manifest)
    draws = []

    def render(patches):
        draws.append(deepcopy(patches))
        raw = deepcopy(start)
        elements = {e["gid"]: e for e in raw["elements"]}
        for patch in patches:
            if patch["prop"] == "position":
                x, y, w, h = patch["value"]
                e = elements[patch["gid"]]
                dx = x - e["bbox"][0]
                dy = 1 - y - h - e["bbox"][1]
                e["bbox"] = [x, 1 - y - h, w, h]
                if patch["gid"] == "axes_0":
                    x0, y0, x1, y1 = elements["figure"]["ink_bbox"]
                    elements["figure"]["ink_bbox"] = [x0 + dx, y0 + dy, x1 + dx, y1 + dy]
            if patch["prop"] == "pos_frac":
                e = elements[patch["gid"]]
                e["anchor"] = patch["value"]
                e["bbox"][:2] = e["anchor"]
        result = {"manifest": raw}
        if corrupt and patches != panel.base:
            corrupt(result)
        return result

    panel.render = render
    return draws


@pytest.mark.parametrize(
    ("low", "high", "shift"),
    [
        (0.2, 0.2, 0.0),
        (1.5, 2.0, 0.0),
        (0.1, 0.9, 0.4),
        (-0.4, 2.4, 0.9),
        (2.4, -0.4, -0.9),
        (0.19, 0.8, None),
        (-1.0, -0.5, None),
    ],
)
def test_only_borrow_spare_room_from_the_other_side(low, high, shift):
    assert q._inward_shift(low, high) == shift


@pytest.mark.parametrize(
    ("ink", "dx", "dy"),
    [
        ([0.001, 0.10, 0.96, 0.95], 0.004, 0),
        ([0.07, 0.10, 1.002, 0.95], -0.007, 0),
        ([0.07, -0.00375, 0.96, 0.95], 0, 0.01),
        ([0.001, 0.10, 0.96, 1.00375], 0.004, -0.01),
    ],
)
def test_one_rigid_translation_carries_authored_letters_in_both_directions(ink, dx, dy):
    panel = _plate(labels=True, ink=ink)
    draws = _player(panel)
    original = deepcopy(panel.manifest)
    q._translate_compound(panel, {})
    assert draws == [panel.patches]
    assert panel.patches[:1] == panel.base
    assert panel.size_mm == [100, 80] and panel.box == [5, 4, 100, 80]
    assert {p["prop"] for p in panel.patches[1:]} == {"position", "pos_frac"}
    assert len(panel.patches) == 5
    for i in (1, 2, 5, 6):
        x, y, w, h = original["elements"][i]["bbox"]
        assert panel.manifest["elements"][i]["bbox"] == pytest.approx([x + dx, y + dy, w, h])
    assert [letter.letter for letter in f.analyze(panel.manifest).numbering] == [0, 1]
    q._translate_compound(panel, {})
    assert len(draws) == 1


@pytest.mark.parametrize(
    "ink",
    [
        [0.002, 0.02, 0.99, 0.99],
        [-0.02, 0.02, 0.99, 0.99],
        [0.001, 0.001, 0.96, 1.01],
        [0.0, 0.0, 1.0, 1.0],
        [0.0, 0.0, 1.0],
        [0.0, None, 1.0, 1.0],
    ],
)
def test_translation_needs_a_measured_edge_problem_and_room_in_both_dimensions(ink):
    panel = _plate(ink=ink)
    q._translate_compound(panel, {})
    assert panel.patches == panel.base


@pytest.mark.parametrize(
    "change",
    [
        lambda a: a.update(resizable=False),
        lambda a: a.pop("resizable"),
        lambda a: a.update(role="axes3d"),
        lambda a: a.update(is_colorbar=True),
        lambda a: a.update(bbox=[0.1, 0.2, 0.3, 0.3]),
        lambda a: a.update(bbox=[0.15, 0.25, 0.1, 0.1]),
    ],
)
def test_no_special_case_for_a_locked_dependent_or_projected_axis(change):
    panel = _plate()
    change(panel.manifest["elements"][2])
    q._translate_compound(panel, {})
    assert panel.patches == panel.base


@pytest.mark.parametrize(
    "extra",
    [
        _axes(2, 0.10),  # twin
        {**_axes(2, 0.15, y=0.25), "bbox": [0.15, 0.25, 0.1, 0.1]},  # inset
        {**_axes(2, 0.45), "resizable": False},
        {**_axes(2, 0.45), "is_colorbar": True, "bbox": [0.45, 0.2, 0.04, 0.3]},
        _label(0, 0.23),  # 只有一个疑似序号，不能猜归属
    ],
)
def test_a_regular_pair_with_an_extra_obstacle_is_not_a_plain_grid(extra):
    panel = _plate()
    panel.manifest["elements"].append(extra)
    assert q._movable_grid(panel.manifest) is None
    q._translate_compound(panel, {})


@pytest.mark.parametrize(
    "corrupt",
    [
        lambda out: out.update(warnings=["ignored"]),
        lambda out: out.update(manifest=None),
        lambda out: out["manifest"].update(size_mm=[99, 80]),
        lambda out: out["manifest"]["elements"][0].update(ink_bbox=[0.001, 0, 1, 1]),
        lambda out: out["manifest"]["elements"][1].update(gid="axes_2"),
        lambda out: out["manifest"]["elements"][2].update(bbox=[0.55, 0.20, 0.3, 0.3]),
        lambda out: out["manifest"]["elements"][2].update(bbox=[0.554, 0.20, 0.295, 0.3]),
        lambda out: out["manifest"]["elements"][2].update(role="axes3d"),
    ],
)
def test_a_partial_resize_or_bad_measurement_must_restore_the_hot_worker(corrupt):
    panel = _plate()
    old = deepcopy(panel.manifest)
    draws = _player(panel, corrupt)
    q._translate_compound(panel, {})
    assert len(draws) == 2 and draws[0] != panel.base and draws[1] == panel.base
    assert panel.manifest == old and panel.size_mm == [100, 80]
    assert panel.patches == panel.base


def test_translation_never_covers_a_new_collision_before_or_after_the_move(monkeypatch):
    panel = _plate()
    draws = _player(panel)
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 1.0})
    q._translate_compound(panel, {})
    assert draws == []
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 2.0} if draws else {})
    q._translate_compound(panel, {COLLISION: 0.6})
    assert len(draws) == 2 and draws[-1] == panel.base
    assert panel.patches == panel.base


def test_leaving_just_one_number_behind_rejects_the_translation():
    panel = _plate(labels=True)
    start = deepcopy(panel.manifest)

    def stuck_label(result):
        result["manifest"]["elements"][5] = start["elements"][5]

    draws = _player(panel, stuck_label)
    q._translate_compound(panel, {})
    assert len(draws) == 2 and draws[-1] == panel.base
    assert panel.manifest == start


def test_an_unrecoverable_render_error_is_reported():
    panel = _plate()
    panel.render = lambda _: {"warnings": ["failed"]}
    with pytest.raises(q.QuickLayoutError, match="render_failed"):
        q._translate_compound(panel, {})
    assert panel.patches == panel.base


def test_anchor_controls_stability_without_forcing_plots_to_fill_the_frame():
    panel = _plate(equal=False)
    assert q._alignment_geometry(panel) == [5, 4, 100, 80, 10, 16]
    panel.manifest["elements"][2]["bbox"][2:] = [0.36, 0.44]
    assert q._alignment_geometry(panel) == [5, 4, 100, 80, 10, 16]
    panel.manifest["elements"][1]["bbox"][:2] = [0.09, 0.18]
    assert q._alignment_geometry(panel) == [5, 4, 100, 80, 9, 14.4]
    panel.equal_aspect = True
    assert q._alignment_geometry(panel) == [5, 4, 100, 80, 0, 0]


def _selected(panel, conflicts=None):
    a = f.analyze(panel.manifest)
    return q._compact_row(panel, a, {COLLISION} if conflicts is None else conflicts)[0]


def test_only_borrow_from_default_y_pads_in_the_crowded_row():
    panel = _plate(equal=False, crowded=True)
    panel.manifest["elements"].extend([_axes(2, 0.1, y=0.63), _ticks(2)])
    assert _selected(panel) == [
        {"gid": "axes_0.yticks", "prop": "tick_label_pad", "value": 1.5},
        {"gid": "axes_1.yticks", "prop": "tick_label_pad", "value": 1.5},
    ]
    assert panel.patches == panel.base


@pytest.mark.parametrize(
    "conflicts",
    [
        set(),
        {(q.interference.CHECK_LEGEND_OVER_DATA, COLLISION[1])},
        {(COLLISION[0], ("axes_1.xticklabels_1", "axes_0.xticklabels_2"))},
        {(COLLISION[0], ("axes_1.xticklabels_1", "axes_1.xlabel"))},
        {(COLLISION[0], ("axes_1.yticklabels_1", "axes_1.yticklabels_2"))},
        {(COLLISION[0], ("axes_1.xticklabels_1", "axes_1.xticklabels_3"))},
    ],
)
def test_y_pads_are_not_a_general_solution_for_other_conflicts(conflicts):
    assert _selected(_plate(equal=False, crowded=True), conflicts) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda el: el[3].pop("tick_pad_pt"),
        lambda el: el[4].update(tick_pad_pt=1.0),
        lambda el: el[4].update(tick_pad_pt=5.0),
        lambda el: el[4].update(tick_pad_pt="3.5"),
        lambda el: el[1].update(bbox=[0.1, 0.1, 0.3, 0.4]),
        lambda el: el[1].update(bbox=[0.1, 0.2, 0.3, 0.4]),
        lambda el: el[6].update(bbox=[0.72, 0.53, 0.055, 0.05]),
        lambda el: el[6].update(bbox=el[5]["bbox"]),
    ],
)
def test_preserve_custom_pads_unrelated_rows_and_unmeasurable_labels(change):
    panel = _plate(equal=False, crowded=True)
    change(panel.manifest["elements"])
    assert _selected(panel) == []


def test_an_explicit_pad_patch_even_at_default_is_a_user_choice():
    panel = _plate(equal=False, crowded=True)
    panel.patches.append({"gid": "axes_0.yticks", "prop": "tick_label_pad", "value": 3.5})
    assert _selected(panel) == []


def _tidy(panel, *, original=None, clearance=None, misses=None):
    return q._tidy_insides(
        [panel],
        [],
        {"k": original or {}},
        tw=110,
        gap_mm=3,
        padding=2,
        profile={},
        label_pt=8,
        page_h=88,
        solver=None,
        bind=None,
        clearance={} if clearance is None else clearance,
        misses=misses,
    )


@pytest.mark.parametrize("equal", [False, True])
def test_original_frame_is_the_first_choice_even_if_labels_touch(monkeypatch, equal):
    panel = _plate(equal=equal, crowded=True)
    received = []

    def solve(candidate, **kw):
        received.append((candidate.base, kw["inside"]["frame"]))
        candidate.patches = list(candidate.base)

    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 0.5})
    monkeypatch.setattr(q, "plan_figure", solve)
    monkeypatch.setattr(q, "check", lambda *args, **kwargs: [])
    clearance = {"k": [0, 6, 0, 0], "other": [7, 0, 0, 0]}
    assert _tidy(panel, clearance=clearance)
    assert received == [(panel.base, [10, 16, 15, 40])]
    assert panel.patches == panel.base
    assert clearance == {"other": [7, 0, 0, 0]}


@pytest.mark.parametrize("equal", [False, True])
@pytest.mark.parametrize("error", ["not_converged", "page_too_small"])
def test_only_the_successful_candidate_enters_the_page_check(monkeypatch, equal, error):
    panel = _plate(equal=equal, crowded=True)
    draws = _player(panel)
    original = deepcopy(panel.manifest)
    frames, checks = [], []
    expected = panel.base + ([] if equal else _selected(panel))

    def solve(candidate, **kw):
        frames.append(kw["inside"]["frame"])
        assert candidate is not panel
        assert kw["canvas"] == "keep"
        assert kw["page"] == {"w": 100, "h": 80, "margin": q.FRAME_PAD_MM}
        assert not kw["fix_spec"] and kw["inside"]["had"] == {}
        assert candidate.manifest == original
        if len(frames) == 1:
            candidate.patches = [{"gid": "axes_4", "prop": "position", "value": [0, 0, 1, 1]}]
            candidate.manifest = {"elements": []}
            raise q.QuickLayoutError(error)
        candidate.patches = list(candidate.base)

    def accept(panels, *args, **kw):
        assert panels == [panel] and kw["page_h"] == 88
        checks.append(panel.patches)
        return []

    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 0.5})
    monkeypatch.setattr(q, "plan_figure", solve)
    monkeypatch.setattr(q, "check", accept)
    assert _tidy(panel)
    assert frames == [[10, 16, 15, 40], [0.5] * 4 if equal else [10, 16, 15, 40]]
    assert checks == [panel.patches]
    assert panel.patches == expected
    assert draws == [panel.base if equal else expected]


@pytest.mark.parametrize("error", ["render_failed", "unavailable", "invalid_plan", "pro_outdated"])
def test_worker_or_protocol_failures_dont_trigger_a_geometry_retry(monkeypatch, error):
    panel = _plate(equal=False, crowded=True)
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise q.QuickLayoutError(error)

    draws = _player(panel)
    monkeypatch.setattr(q, "plan_figure", fail)
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 0.5})
    misses = {}
    assert not _tidy(panel, misses=misses)
    assert calls == [1] and draws == [panel.base] and not misses


@pytest.mark.parametrize("prior", [{COLLISION: 0.5}, {COLLISION: 0.4}])
def test_preexisting_conflicts_do_not_authorize_a_new_style(monkeypatch, prior):
    panel = _plate(equal=False, crowded=True)
    draws = _player(panel)
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise q.QuickLayoutError("page_too_small")

    monkeypatch.setattr(q, "plan_figure", fail)
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 0.5})
    assert not _tidy(panel, original=prior)
    assert calls == [1] and draws == [panel.base]


def test_fixed_frame_recovery_is_not_used_for_natural_height(monkeypatch):
    panel = _plate(equal=True, crowded=True)
    calls = []

    def fail(*args, **kwargs):
        calls.append(kwargs["canvas"])
        raise q.QuickLayoutError("page_too_small")

    monkeypatch.setattr(q, "plan_figure", fail)
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 0.5})
    with pytest.raises(q.QuickLayoutError, match="page_too_small"):
        q._layout_inside(panel, {}, {}, 8, None, frame=None)
    assert calls == ["fit"]


@pytest.mark.parametrize("reject", ["page", "worker", "inside"])
def test_failed_compaction_rolls_back_with_the_right_retry_identity(monkeypatch, reject):
    panel = _plate(equal=False, crowded=True)
    original = deepcopy(panel.manifest)
    calls = []
    misses = {}
    clearance = {"k": [0, 6, 0, 0]}

    def fail_or_accept(candidate, **kwargs):
        calls.append(list(candidate.base))
        if candidate.base == panel.base or reject == "inside":
            raise q.QuickLayoutError("page_too_small")
        candidate.patches = list(candidate.base)

    def corrupt(result):
        if reject == "worker":
            result["warnings"] = ["could not apply pad"]

    def page(*args, **kw):
        assert reject == "page"
        return [{"metric": "edge", "mm": -2}]

    draws = _player(panel, corrupt)
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 0.5})
    monkeypatch.setattr(q, "plan_figure", fail_or_accept)
    monkeypatch.setattr(q, "check", page)
    for _ in range(2):
        assert not _tidy(panel, misses=misses, clearance=clearance)
        assert panel.manifest == original and panel.patches == panel.base
        assert draws[-1] == panel.base
        assert clearance == {"k": [0, 6, 0, 0]}
    assert draws[:2] == [panel.base + _selected(panel), panel.base]
    if reject == "inside":
        assert len(draws) == len(calls) == 2
        assert misses == {"k": q._inside_input(panel, q._frame_mm(panel))}
    else:
        assert not misses and len(draws) == 4
        assert len(calls) == (2 if reject == "worker" else 4)


def _stacked_axes(overlap_mm, role="axis_label", gid="axes_0.xlabel"):
    """上图底边 34 mm，下图顶边 42 mm。只有一段文字，无法用文字相撞检出。"""
    panel = _plate()
    raw = panel.manifest
    el = raw["elements"]
    del el[3:]
    for i, y in enumerate((0.10, 0.525)):
        el[i + 1]["bbox"] = [0.15, y, 0.70, 0.325]
        el[i + 1]["editable"].append(
            {"prop": "position", "value": [0.15, 1 - y - 0.325, 0.70, 0.325]}
        )
    el.append(
        {
            "gid": gid,
            "role": role,
            "bbox": [0.4, (42 + overlap_mm - 3) / 80, 0.2, 3 / 80],
            "editable": [{"prop": "text", "value": "Distance (mm)"}],
        }
    )
    return raw


@pytest.mark.parametrize(
    ("role", "gid"),
    [
        ("axis_label", "axes_0.xlabel"),
        ("axis_label", "axes_0.ylabel"),
        ("ticklabel", "axes_0.xticklabels_1"),
        ("title", "axes_0.title_left"),
    ],
)
def test_a_decoration_over_a_neighbours_data_is_a_clash_on_its_own(role, gid):
    clash = q._clashes(_stacked_axes(0.8, role, gid))
    key = (q.interference.CHECK_TEXT_OVER_AXES, (gid, "axes_1"))
    assert clash == {key: 16.0}
    assert q._fresh(clash, {}) == {key}
    assert q._fresh(clash, {key: 9.0}) == {key}
    assert not q._fresh(clash, {key: 12.0})
    assert not q._fresh(clash, clash)


@pytest.mark.parametrize(
    ("role", "gid"),
    [
        ("text", "axes_0.texts_0"),
        ("axis_label", "fig.supxlabel"),
        ("axis_label", "axes_1.xlabel"),
        ("axis_label", "axes_2.ylabel"),
        ("ticklabel", "axes_2.xticklabels_1"),
        ("text", "fig.texts_1"),
    ],
)
def test_whole_figure_titles_in_plot_notes_and_unknown_owners_are_not_neighbour_hits(role, gid):
    assert not q._clashes(_stacked_axes(0.8, role, gid))


def test_plot_crossings_share_the_existing_interference_threshold():
    assert not q._clashes(_stacked_axes(0.24))
    assert q._clashes(_stacked_axes(0.26))


@pytest.mark.parametrize(
    "change",
    [
        {"role": "axes3d"},
        {"resizable": False},
        {"is_colorbar": True},
        {"inset_of": "axes_1"},
        {"bbox": [0.15, 0.525, 0.7, 0.325]},
        {"bbox": [0.1, 0.175, 0.4, 0.4]},
    ],
)
def test_do_not_infer_neighbours_from_overlapping_or_dependent_axes(change):
    raw = _stacked_axes(1)
    raw["elements"][1].update(change)
    assert not q._clashes(raw)


def test_edge_translation_is_allowed_as_an_intermediate_step_only(monkeypatch):
    panel = _plate()
    draws = _player(panel)
    hit = (q.interference.CHECK_TEXT_OVER_AXES, ("axes_0.xlabel", "axes_1"))
    monkeypatch.setattr(q, "_clashes", lambda _: {hit: 0.6})
    q._translate_compound(panel, {})
    assert draws == [panel.patches]
    assert q._fresh(q._clashes(panel.manifest), {}) == {hit}
    # 整组虽然已在图边内，仍要进入下一次图内整理。不能交付这份覆盖。
    calls = []

    def fail(candidate, **kw):
        calls.append(kw["inside"]["frame"])
        raise q.QuickLayoutError("page_too_small")

    monkeypatch.setattr(q, "plan_figure", fail)
    assert not _tidy(panel)
    assert len(calls) == 2 and [0.5] * 4 in calls
    assert q._fresh(q._clashes(panel.manifest), {}) == {hit}


@pytest.mark.parametrize("accept", [True, False])
def test_measured_shortage_prefers_the_compact_row_and_can_fall_back_to_the_original(
    monkeypatch, accept
):
    panel = _plate(equal=False, crowded=True)
    # 两个横刻度的中心仅距 2.5 mm。以当前文字宽度推算，需要 69.6 mm，
    # 还没给另一个子图留出 8 mm，已经超过了这排可分配的宽度。
    panel.manifest["elements"][-1]["bbox"][0] = 0.625
    edits, tight = q._compact_row(panel, f.analyze(panel.manifest), {COLLISION})
    assert tight and len(edits) == 2
    draws = _player(panel)
    calls = []

    def solve(candidate, **kw):
        calls.append(list(candidate.base))
        # 每一轮都从真实的热态出发，不依赖第二次求解一定会重画。
        assert draws[-1] == candidate.base
        if not accept and len(calls) == 1:
            raise q.QuickLayoutError("not_converged")
        candidate.patches = list(candidate.base)

    monkeypatch.setattr(q, "plan_figure", solve)
    monkeypatch.setattr(q, "check", lambda *args, **kwargs: [])
    monkeypatch.setattr(q, "_clashes", lambda _: {COLLISION: 2})
    assert _tidy(panel)
    assert draws == calls == [panel.base + edits] + ([] if accept else [panel.base])
    assert panel.patches == draws[-1]


def test_a_manually_pinned_pad_cannot_be_replaced_during_outer_reflow():
    panel = _plate(equal=False, crowded=True)
    panel.manifest["elements"][-1]["bbox"][0] = 0.625
    panel.base.append({"gid": "axes_1.yticks", "prop": "tick_label_pad", "value": 3.5})
    assert not _selected(panel)
