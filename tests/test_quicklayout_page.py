"""跨稿比较。人工给定的毫米框和物理量真值，不读取排版组件的判定结果。"""

from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from tavotto.engine import layoutassembly, layoutdemand, layoutframe, layoutpage, quicklayout as q
from test_quicklayout_frame import axis, field, props


def paper(names, *, sizes=None, positions=None, detail=3, numbered=False):
    sizes = sizes or [(32.0, 24.0)] * len(names)
    positions = positions or [(1.0 + i * 33.5, 1.0) for i in range(len(names))]
    width = max(x + w for (x, y), (w, h) in zip(positions, sizes, strict=True)) + 1
    height = max(y + h for (x, y), (w, h) in zip(positions, sizes, strict=True)) + 1
    items = [
        dict(
            gid="figure",
            role="figure",
            bbox=[0.0, 0.0, 1.0, 1.0],
            ink_bbox=[0.02, 0.02, 0.98, 0.98],
        )
    ]
    for i, (title, (x, y), (w, h)) in enumerate(zip(names, positions, sizes, strict=True)):
        t = axis(i, [x / width, y / height, w / width, h / height], "auto")
        gid = t["gid"]
        items.append(t)
        items.extend(
            (
                dict(gid=gid + ".xlabel", role="axis_label", editable=props(text="Time (s)")),
                dict(gid=gid + ".ylabel", role="axis_label", editable=props(text=title)),
                dict(
                    gid=gid + ".data",
                    role="line",
                    layout_detail=detail,
                    data_fingerprint=dict(
                        status="ok", parts=dict(x=dict(sha256=f"private-{title}"))
                    ),
                ),
            )
        )
        if numbered:
            items.append(
                dict(
                    gid=gid + ".title_left",
                    role="title",
                    drag_prop="pos_frac",
                    bbox=[x / width, (y - 4) / height, 10 / width, 3 / height],
                    anchor=[x / width, (y - 2) / height],
                    editable=props(text=f"({chr(97 + i)}) Trial"),
                )
            )
    return dict(size_mm=[width, height], elements=items)


def record(m):
    a = layoutframe.independent_axes(m)
    d = layoutdemand.measure(m, q._main_axes(m), readouts=True, spacing=True, comparing=True)
    return a, m, {t.gid: [t.plot[2] - t.plot[0], t.plot[3] - t.plot[1]] for t in a.mains}, d


def scene(*manifests):
    trials = {}
    records = {}
    sources = {}
    for i, m in enumerate(manifests):
        ref = f"p{i + 1}"
        rows = records[ref] = record(m)
        a, _, sizes, d = rows
        trials[ref] = SimpleNamespace(
            manifest=m,
            box=[35 * (i % 2), 27 * (i // 2), *m["size_mm"]],
            gid_of={f"e{j + 1}": t.gid for j, t in enumerate(a.mains)},
        )
        sources[ref] = layoutassembly.source(
            a, m, {}, sizes, q._main_axes(m), 1.5, spacing=True, comparison=d
        )
    return layoutpage.identify(records), trials, sources


A = "Force (N)"
B = "Pressure (Pa)"
C = "Time (ms)"


def test_id_is_local_to_a_script_not_an_axis_or_artist_name():
    groups, trials, sources = scene(paper([A, B, C]), paper([C, A, B]))
    assert all(sources.values())
    assert groups.groups == (
        (("p1", "axes_0"), ("p2", "axes_1")),
        (("p1", "axes_1"), ("p2", "axes_2")),
        (("p1", "axes_2"), ("p2", "axes_0")),
    )
    measured = [
        dict(ref=k, assembly=sources[k].request(p.manifest, {g: r for r, g in p.gid_of.items()}))
        for k, p in trials.items()
    ]
    fields = groups.fields(trials, measured)
    assert fields == dict(
        match_sets=[
            [["p1", "e1"], ["p2", "e2"]],
            [["p1", "e2"], ["p2", "e3"]],
            [["p1", "e3"], ["p2", "e1"]],
        ]
    )
    text = json.dumps((measured, fields), allow_nan=False)
    for term in (A, B, C, "Time (s)", "private", "axes_", "sha256", "data_fingerprint"):
        assert term not in text
    # 调换输入次序，仍然按原轴匹配。
    reversed_page, _, _ = scene(paper([C, A, B]), paper([A, B, C]))
    assert reversed_page.groups[0] == (("p1", "axes_0"), ("p2", "axes_2"))


def test_do_not_create_a_joint_job_without_a_cross_script_match():
    assert scene(paper([A, A]), paper([B, B]))[0] is None
    assert scene(paper([A]), paper(["Force (n)"]))[0] is None
    changed = paper([A])
    field(changed["elements"][1], "xscale")["value"] = "log"
    assert scene(paper([A]), changed)[0] is None
    assert scene(*(paper([A]) for i in range(13)))[0] is None


def test_comparison_maps_multichannel_profiles_only_within_groups_larger_than_a_pair():
    records = {}
    for i, n in enumerate([A, B, A, A, B]):
        a, m, s, d = record(paper([n]))
        d.readouts["axes_0"] = [4, 0, 0, 0]
        d.patterns["axes_0"] = (5, 2, 6, 3, 8, 0, 12, 11)
        records[f"p{i}"] = (a, m, s, d)
    group = layoutpage.identify(records)
    assert set(group.patterns) == {("p0", "axes_0"), ("p2", "axes_0"), ("p3", "axes_0")}


def verify(comparison, trials, sources):
    return comparison.verified(trials, sources, 3.0, 1.5, 0.5, 3.4)


def test_scattered_equal_size_plots_do_not_pass_by_having_consecutive_numbers():
    group, panels, sources = scene(*(paper([k]) for k in (A, B, B, A)))
    assert not verify(group, panels, sources)
    panels["p1"].box, panels["p2"].box = panels["p2"].box, panels["p1"].box
    assert verify(group, panels, sources)
    panels["p1"].box[0] += 0.08
    assert not verify(group, panels, sources)


@pytest.mark.parametrize("dx,dy", [(65, 0), (33, 1), (33, -1), (0, 61)])
def test_large_holes_and_offset_edges_cannot_be_called_neighbors(dx, dy):
    group, panels, sources = scene(paper([A]), paper([A]))
    panels["p2"].box[:2] = [dx, dy]
    assert not verify(group, panels, sources)


def test_short_gap_cannot_jump_over_a_third_plot():
    group, panels, sources = scene(paper([A]), paper([B]), paper([A]))
    panels["p3"].box[:2] = [35, 0]
    panels["p2"].box[:2] = [17.5, 0]
    assert not verify(group, panels, sources)


def test_same_area_is_insufficient_and_the_denser_set_gets_more_space():
    group, panels, sources = scene(paper([A]), paper([A], sizes=[(24, 32)]))
    assert not verify(group, panels, sources)
    group, panels, sources = scene(
        paper([A], detail=5), paper([A], detail=1), paper([B], detail=1), paper([B], detail=1)
    )
    assert group.levels["p2", "axes_0"] == 5
    assert not verify(group, panels, sources)
    for ref in ("p1", "p2"):
        panels[ref].manifest = paper([A], sizes=[(32.0, 25.0)])
    assert verify(group, panels, sources)


def test_author_order_cannot_be_reversed_in_a_repeated_group():
    left = paper([A, B], positions=[(1, 6), (34.5, 6)], numbered=True)
    right = paper([B, A], positions=[(1, 6), (34.5, 6)], numbered=True)
    page, _, sources = scene(left, right)
    changed = paper([B, A], positions=[(34.5, 6), (1, 6)], numbered=True)
    assert not page.checked("p2", sources["p2"], layoutframe.independent_axes(changed))


def test_aligned_external_figures_must_explain_an_extra_inside_gutter():
    first = paper([A, B])
    page, panels, sources = scene(first, paper([A]), paper([B]))
    panels["p1"].manifest = paper([A, B], positions=[(1, 1), (37, 1)])
    panels["p2"].box = [0.5, 27, 33, 26]
    panels["p3"].box = [36.5, 27, 33, 26]
    assert not verify(page, panels, sources)
    panels["p2"].box = [0, 27, 34, 26]
    panels["p3"].box = [36, 27, 34, 26]
    # 实绘间隔还需满足共边的必要上限。不能借另一排凭空放大。
    assert not verify(page, panels, sources)
    panels["p1"].manifest = paper([A, B], positions=[(1, 1), (36, 1)])
    panels["p2"].box = [0, 27, 33, 26]
    panels["p3"].box = [35, 27, 33, 26]
    assert verify(page, panels, sources)
    panels["p3"].box[0] += 1
    assert not verify(page, panels, sources)


def sample(width, minimum):
    return [
        dict(
            ref="p1",
            size_mm=[100, 60],
            elements=[dict(ref="e1", bbox=[0.0, 0.0, width / 100, 0.75])],
            assembly=dict(axes=[dict(ref="e1", minimum_mm=[minimum, 16.0])]),
        )
    ]


def test_only_an_observed_round_trip_can_bound_the_solver():
    history = layoutpage.TickHistory()
    low = sample(36.5, 20.2)
    high = sample(37.2, 25.5)
    for state in (low, high):
        initial = deepcopy(state)
        history.update(state)
        assert initial == state
    revisit = deepcopy(low)
    history.update(revisit)
    assert revisit[0]["assembly"]["axes"][0]["stable_plot_mm"] == [36.0, 0.0]
    history.update(sample(36.0, 20.1))
    assert "stable_plot_mm" not in low[0]["assembly"]["axes"][0]
    # 新一轮、其它图、近似不变的测量均不继承上次的限制。
    for step in (sample(36.5, 20.2), sample(32.0, 25.0), sample(36.5, 20.21)):
        layoutpage.TickHistory().update(step)
        assert "stable_plot_mm" not in step[0]["assembly"]["axes"][0]


def test_only_interpanel_text_pairs_may_wait_for_the_measured_gutter():
    def hits(*axes, code=q.interference.CHECK_TEXT_OVERLAP):
        return {(code, tuple(f"axes_{i}.ylabel" for i in axes))}

    source = SimpleNamespace(
        flow=True, sizes={"axes_0", "axes_1"}, links=SimpleNamespace(children={"axes_2": "axes_0"})
    )
    assert layoutpage.across_axes(hits(0, 1), source)
    assert layoutpage.across_axes(hits(1, 2), source)
    assert not layoutpage.across_axes(hits(0, 2), source)
    assert not layoutpage.across_axes(hits(0, 4), source)
    assert not layoutpage.across_axes(hits(0, 1, 2), source)
    assert not layoutpage.across_axes(
        hits(0, 1, code=q.interference.CHECK_LEGEND_OVER_DATA), source
    )
    assert not layoutpage.across_axes(hits(0, 1), None)
    source.flow = None
    assert not layoutpage.across_axes(hits(0, 1), source)


def test_oscillation_on_a_tiny_subplot_does_not_make_an_invalid_limit():
    history = layoutpage.TickHistory()
    steps = [sample(7.78, 3.45), sample(7.96, 5.25), sample(7.78, 3.45)]
    for s in steps:
        history.update(s)
        assert "stable_plot_mm" not in s[0]["assembly"]["axes"][0]


def test_vertical_seam_tracks_a_whole_column_of_loose_figures():
    group, panels, sources = scene(paper([A, B]), paper([A]), paper([B]))
    # 两份散图上下相接。后一幅的画布序号需要另占 4.05 mm。
    panels["p1"].manifest = paper([A, B], positions=[(1, 1), (1, 32.05)])
    panels["p2"].box = [35, 0, 34, 25]
    panels["p3"].box = [35, 31.05, 34, 26]
    assert verify(group, panels, sources)
    panels["p2"].box[3] -= 0.1
    assert not verify(group, panels, sources)
    panels["p2"].box[3] += 0.1
    panels["p3"].box[0] += 0.1
    assert not verify(group, panels, sources)


def test_margin_rounding_does_not_allow_changed_plot_requests():
    measurement = [
        dict(
            rows=[["u"]],
            numbered=False,
            axes=[
                dict(ref="u", margin_mm=[5.0, 3.0, 1.0, 2.0], minimum_mm=[7.0, 6.0], detail_level=2)
            ],
        )
    ]
    other = deepcopy(measurement)
    axis = other[0]["axes"][0]
    axis["margin_mm"][1] += 0.02
    axis["minimum_mm"][0] -= 0.02
    assert layoutpage.same_measurement(measurement, other)
    axis["minimum_mm"][1] += 0.04
    assert not layoutpage.same_measurement(measurement, other)
    axis["minimum_mm"][1] -= 0.04
    axis["detail_level"] += 1
    assert not layoutpage.same_measurement(measurement, other)


def test_longer_tick_labels_can_oscillate_with_the_same_tick_pitch():
    history = layoutpage.TickHistory()
    for length, extent in [(43.6, 14.0), (44.8, 15.6), (43.7, 14.0)]:
        step = sample(36.0, 17.0)
        step[0]["elements"][0]["bbox"][3] = length / 60
        step[0]["assembly"]["axes"][0]["margin_mm"] = [extent, 1.0, 0.0, 8.0]
        history.update(step)
    assert step[0]["assembly"]["axes"][0]["stable_plot_mm"] == [0.0, 43.0]


def test_new_font_metrics_must_revisit_the_original_length_too():
    history = layoutpage.TickHistory()
    for length, needed in [(29.0, 8.0), (23.0, 3.0), (24.0, 8.0)]:
        step = sample(length, needed)
        history.update(step)
        assert "stable_plot_mm" not in step[0]["assembly"]["axes"][0]


def test_matching_vertical_figures_can_prove_a_row_gutter():
    page, panels, sources = scene(paper([A, B]), paper([C, A]), paper([C, B]))
    panels["p1"].manifest = paper([A, B], positions=[(1, 1), (36, 1)])
    panels["p1"].box = [0, 52.5, 69, 26]
    for i, key in enumerate((A, B)):
        item = panels[f"p{i + 2}"]
        item.manifest = paper([C, key], positions=[(1, 1), (1, 26.5)])
        item.box = [i * 35, 0, 33, 50.5]
    assert verify(page, panels, sources)
    panels["p3"].box[0] += 0.10
    assert not verify(page, panels, sources)


def forked():
    x, y, z = "Current (A)", "Motion (mm)", "Energy (J)"
    members = ([A, x, y], [x, B, z], [y, z, C])
    page, panels, sources = scene(*(paper(names) for names in members))
    for j in (0, 1):
        item = panels[f"p{j + 1}"]
        item.box = [48.5 * j, 0, 46.5, 52.5]
        item.manifest = paper(
            members[j],
            sizes=[(22, 18), (22, 18), (45.5, 32)],
            positions=[(1, 1), (24.5, 1), (1, 20.5)],
        )
    panels["p3"].box = [0, 54.5, 96, 100.5]
    panels["p3"].manifest = paper(
        members[2],
        sizes=[(45.5, 32), (45.5, 32), (94, 65)],
        positions=[(1, 1), (49.5, 1), (1, 34.5)],
    )
    return page, panels, sources


def test_crossed_measurements_may_span_a_row_without_adding_a_hole():
    page, panels, sources = forked()
    assert verify(page, panels, sources)
    panels["p2"].box[0] += 0.15
    assert not verify(page, panels, sources)


@pytest.mark.parametrize(
    "extra", [(1.0, 0.0, 0.0), (0.0, 0.5, 0.0), (0.0, 0.0, -1.0), (0.0, 0.0, 1.0)]
)
def test_spanning_a_row_does_not_excuse_empty_or_overlapping_space(extra):
    page, panels, sources = forked()
    manifest = panels["p3"].manifest
    last = next(e for e in manifest["elements"] if e["gid"] == "axes_2")
    for i, s in enumerate(extra):
        last["bbox"][i] += s / manifest["size_mm"][i % 2]
    assert not verify(page, panels, sources)


def test_repair_discards_only_new_inset_positions_without_detaching_manual_positions():
    from tavotto.engine import layoutlinks

    original = layoutframe.independent_axes(paper([A, B]))
    links = layoutlinks.Links(
        original, (), (("u", "axes_0", "inset"), ("v", "axes_1", "inset")), (), {}
    )
    entries = [
        {"gid": "u", "prop": "position", "value": [0.1, 0.2, 0.3, 0.4]},
        {"gid": "v", "prop": "position", "value": [0.2, 0.3, 0.2, 0.3]},
        {"gid": "v", "prop": "xlabel", "value": "Time (s)"},
        {"gid": "axes_0", "prop": "position", "value": [0.1, 0.1, 0.4, 0.2]},
    ]
    initial = deepcopy(entries)
    assert links.keep_locators(entries, [entries[0]]) == [entries[0], *entries[2:]]
    assert links.keep_locators(entries, entries[2:]) == entries[2:]
    assert links.keep_locators(entries, entries[:2]) == entries
    assert entries == initial


def test_malformed_decoration_cannot_inject_an_infinite_margin():
    from tavotto.engine import quicklayoutfig as fig

    valid = [0.1, 0.1, 0.02, 0.05]
    for boxes in (
        [[float("inf"), 0, 0.1, 0.1]],
        [[False, 0.1, 1, 1]],
        [valid] * 3,
        [[1, 1, -2, 2]],
        "bad",
    ):
        assert not list(fig.offsets(dict(role="axes", layout_offsets=boxes), (120, 100)))
    assert not list(fig.offsets(dict(role="line", layout_offsets=[valid]), (120, 100)))


def test_equal_area_does_not_substitute_for_equal_dimensions():
    group, panels, sources = scene(paper([A]), paper([A]))
    panels["p2"].manifest = paper([A], sizes=[(24.0, 32.0)])
    assert not verify(group, panels, sources)


def test_same_height_does_not_substitute_for_equal_width():
    group, panels, sources = scene(paper([A]), paper([A]))
    panels["p2"].manifest = paper([A], sizes=[(33.0, 24.0)])
    assert not verify(group, panels, sources)


def test_unrelated_measurements_keep_their_reading_order():
    page, _, sources = scene(paper([B, A, C]), paper([A]))
    source = sources["p1"]
    moved = paper([B, A, C], positions=[(34.5, 1), (1, 1), (68, 1)])
    assert page.checked("p1", source, layoutframe.independent_axes(moved))
    crossed = paper([B, A, C], positions=[(68, 1), (1, 1), (34.5, 1)])
    assert not page.checked("p1", source, layoutframe.independent_axes(crossed))


def peer_columns(*, side=False):
    upper, lower = [A, B], ["Current (A)" if side else A, C]
    extra = (paper([B, C]),) if side else ()
    page, panels, sources = scene(paper(upper), paper(lower), *extra)
    for j, names in enumerate((upper, lower), 1):
        p = panels[f"p{j}"]
        p.manifest = paper(names, positions=[(1, 1), (36, 1)])
        p.box = [0, 32.05 * (j - 1), *p.manifest["size_mm"]]
        title = next(e for e in p.manifest["elements"] if e["gid"] == "axes_0.xlabel")
        title["bbox"] = [0.15, 25.1 / 26, 0.10, 0.4 / 26]
        tick = next(e for e in p.manifest["elements"] if e["gid"] == "axes_0.ylabel")
        tick["bbox"] = [0.005, 0.5 / 26, 0.01, 0.1]
    label = next(e for e in panels["p2"].manifest["elements"] if e["gid"] == "axes_1.ylabel")
    label["bbox"] = [34.5 / 69, 0.5, 1 / 69, 0.2]
    if side:
        right = panels["p3"]
        right.manifest = paper([B, C], positions=[(1, 1), (1, 33.05)])
        right.box = [71, 0, *right.manifest["size_mm"]]
    return page, panels, sources, label


def test_a_shared_column_may_compare_with_a_third_script_beside_it():
    page, panels, sources, label = peer_columns(side=True)
    assert verify(page, panels, sources)
    panels["p3"].box[1] += 0.12
    assert not verify(page, panels, sources)
    panels["p3"].box[1] -= 0.12
    label.pop("bbox")
    assert not verify(page, panels, sources)


def test_aligned_rows_can_share_only_measured_column_margins():
    page, panels, sources, label = peer_columns()
    assert verify(page, panels, sources)
    # 两份稿件同时存在且相邻，左列同量，右列标题占用的宽度可以共享。
    # 标签被删除后，没有任何一份稿件还能解释这条缝。
    label.pop("bbox")
    assert not verify(page, panels, sources)


@pytest.mark.parametrize("change", ["row", "column", "height", "margin", "larger"])
def test_a_column_without_a_full_neighbor_does_not_allow_extra_space(change):
    page, panels, sources, label = peer_columns()
    p = panels["p2"]
    other = next(e for e in p.manifest["elements"] if e["gid"] == "axes_1")
    if change == "row":
        p.box[1] += 0.075
    elif change == "column":
        other["bbox"][0] += 0.1 / 69
    elif change == "height":
        other["bbox"][3] -= 0.1 / 26
    elif change == "margin":
        label["bbox"][0] += 0.1 / 69
    else:
        label["bbox"][0] -= 0.1 / 69
    assert not verify(page, panels, sources)


def test_a_full_stack_can_use_the_gutters_of_its_outermost_individual_panels():
    page, panels, sources = scene(paper([A, B]), paper([B, A]), paper([A]), paper([B]))
    for i, labels in enumerate(([A, B], [B, A])):
        pos = [(1, 1), (36, 1)]
        panel = panels[f"p{i + 1}"]
        panel.manifest = paper(labels, positions=pos[::-1] if i else pos)
        panel.box = [0, 27 * i, *panel.manifest["size_mm"]]
    panels["p3"].box = [0, 54, 33, 26]
    panels["p4"].box = [35, 54, 33, 26]
    assert verify(page, panels, sources)
    panels["p2"].box[1] += 6
    assert not verify(page, panels, sources)
    panels["p2"].box[1] = 27
    panels["p4"].box[0] += 0.2
    assert not verify(page, panels, sources)


@pytest.mark.parametrize(("delta", "bound"), [(1.85, True), (1.98, False)])
def test_a_change_in_tick_label_precision_can_move_the_short_side_by_nearly_ten_percent(
    delta, bound
):
    history = layoutpage.TickHistory()
    for length, extent in [(19.4, 9), (19.4 + delta, 13), (19.4, 9)]:
        step = sample(32.0, 11.0)
        step[0]["elements"][0]["bbox"][3] = length / 60
        axis = step[0]["assembly"]["axes"][0]
        axis["margin_mm"] = [extent, 1.0, 0.0, 8.0]
        history.update(step)
    assert axis.get("stable_plot_mm") == ([0.0, 19.0] if bound else None)


@pytest.mark.parametrize(("needed", "cap"), [(14.68, 14.76), (14.75, None), (15.0, None)])
def test_tick_threshold_close_to_the_physical_minimum(needed, cap):
    history = layoutpage.TickHistory()
    for length, extent in [(14.759, 7.04), (15.048, 9.4), (14.759, 7.04)]:
        step = sample(32, 10)
        step[0]["elements"][0]["bbox"][3] = length / 60
        axis = step[0]["assembly"]["axes"][0]
        axis["minimum_mm"][1] = needed
        axis["margin_mm"] = [extent, 1, 0, 8]
        history.update(step)
    assert axis.get("stable_plot_mm") == ([0.0, cap] if cap else None)


def test_cross_script_signals_only_pass_local_ids_for_same_response_and_direction():
    def response(xlabels, *, name=A, decreasing=False, scale="log"):
        m = paper([name] * len(xlabels))
        for j, x in enumerate(xlabels):
            xlabel = next(e for e in m["elements"] if e["gid"] == f"axes_{j}.xlabel")
            field(xlabel, "text")["value"] = x
            axis = next(e for e in m["elements"] if e["gid"] == f"axes_{j}")
            field(axis, "yscale")["value"] = scale
            if decreasing:
                field(axis, "ylim")["value"] = [1, 0.25]
                field(axis, "invert_y")["value"] = True
        return m

    xs = ["Time (s)", "Time (s)", "Frequency (Hz)"]
    page, trials, sources = scene(response(xs), response(xs))
    inputs = [
        dict(
            ref=ref, assembly=sources[ref].request(p.manifest, {v: k for k, v in p.gid_of.items()})
        )
        for ref, p in trials.items()
    ]
    extra = page.fields(trials, inputs)
    assert sorted(map(len, extra["match_sets"])) == [2, 4]
    assert extra["match_signals"] == [[[r, e] for r in ("p1", "p2") for e in ("e1", "e2", "e3")]]
    assert all(text not in json.dumps(extra) for text in [*xs, A, "axes_0"])
    for other in [
        response(["Frequency (Hz)"] * 2, name="Force (n)"),
        response(["Frequency (Hz)"] * 2, decreasing=True),
        response(["Frequency (Hz)"] * 2, scale="linear"),
    ]:
        page, _, _ = scene(response(["Time (s)"] * 2), response(["Time (s)"]), other)
        assert sorted(map(len, page.groups)) == [2, 3]
        assert not page.signals
