# ruff: noqa: F811 - project 是测试夹具
"""每条曲线在原文件都有自己的坐标，标签可重复。"""

from dataclasses import replace

import pytest

from tavotto.engine import ai_data_figure as A, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose, put  # noqa: F401
from tests.test_ai_data_template import _render_in, needs_worker, probe


def vectors(labels, n=7):
    names = [f"{axis}[{i}] {label}" for i, label in enumerate(labels) for axis in "xy"]
    return [names] + [
        [v for i in range(len(labels)) for v in (j + 1 + i * 10, (j + 1) ** 2 - i)]
        for j in range(n)
    ]


def infer(folder, rows, **opts):
    path = put(folder, "points.csv", rows)
    values = A.inspect_data_source(path, None, v2=True)
    profile = A.profile_folder(folder)
    out = R.default_candidates(profile, values=values, confirmed=R.Confirmed(), **opts)
    return out, values, profile


def axes(result):
    return [
        (x, y)
        for item in result.items
        for x, y in (
            zip(item.recipe.stack_xs, item.recipe.stack, strict=True)
            if item.recipe.stack
            else [(item.recipe.x, *item.recipe.y)]
        )
    ]


def actual(header):
    return list(zip(header[::2], header[1::2], strict=True))


def test_finite_points_stay_with_their_own_axis_and_duplicate_titles_survive(tmp_path):
    rows = vectors(["Reading", "Reading", "Residual"])
    rows[-2][2:4] = ["NaN", "NaN"]
    rows[-1][2:4] = ["", ""]
    out, s, prof = infer(tmp_path, rows)
    assert axes(out) == actual(rows[0])
    (item,) = out.items
    r = item.recipe
    assert r.channel_panels and r.group is None
    assert r.stack_labels == ("[0] Reading", "[1] Reading", "[2] Residual")
    assert [layer.mark for layer in r.layers] == ["points", "line"]
    long = R.stack_view(s, r.stack, None, r.stack_labels, r.stack_xs)
    assert len(long.rows) == 19
    assert [float(t[0]) for t in long.rows[7:12]] == [11, 12, 13, 14, 15]
    assert not R.validate_recipe(prof, r, values=s, confirmed=R.Confirmed())
    wrong = replace(r, stack_xs=tuple(reversed(r.stack_xs)))
    assert R.validate_recipe(prof, wrong, values=s, confirmed=R.Confirmed())


@pytest.mark.parametrize(
    "labels",
    [
        ["one", "two"],
        ["sample A", "sample B", "sample A", "sample B", "contrast A", "contrast B", "background"],
        [f"a={i}" for i in range(7)],
        ["reference"] + [f"level=10^{{{k / 2}}} unit" for k in range(12)] * 2,
        [f"channel {k}" for k in range(24)],
    ],
)
def test_bounded_views_account_for_every_pair_exactly_once(tmp_path, labels):
    rows = vectors(labels)
    result, _, _ = infer(tmp_path, rows)
    assert axes(result) == actual(rows[0])
    assert len(result.items) <= R.MAX_CANDIDATES
    assert len({t.quantity for t in result.items}) == len(result.items)
    for item in result.items:
        r = item.recipe
        assert 2 <= len(r.stack) <= (R.MAX_FACETS if r.facet else R.MAX_GROUP_LEVELS)
        if not r.facet:
            labels = [s.split("] ", 1)[1] for s in r.stack]
            assert all("=" in s for s in labels) and len(set(labels)) == len(labels)
        assert not any(t.mark == "fit_line" for t in r.layers)


def test_parameter_values_are_series_labels_and_can_share_a_plot(tmp_path):
    rows = vectors([f"k={k}" for k in range(7)])
    result, _, _ = infer(tmp_path, rows)
    (c,) = result.items
    assert c.code == "line_points" and c.recipe.group == R.STACK_CAT
    assert axes(result) == actual(rows[0])
    assert len(c.recipe.stack_labels) == 7


def test_incomplete_series_or_overflow_cannot_turn_coordinates_into_values(tmp_path):
    with pytest.raises(A.DataSourceError) as too_wide:
        infer(tmp_path, vectors([f"level={i}" for i in range(33)]))
    assert too_wide.value.code == "data_too_wide"
    for k in (25, 32):
        out, _, _ = infer(tmp_path, vectors([f"channel {n}" for n in range(k)]))
        assert not out.items and out.reasons
    rows = vectors(["A", "B"])
    for row in rows[2:]:
        row[3] = "NaN"
    out, _, _ = infer(tmp_path, rows)
    assert axes(out) == actual(rows[0])[:1]  # B 一个点都没有：只画 A


@pytest.mark.parametrize("name", ["y[7] A", "y[0] C", "x[0] A", "y[1] B"])
def test_bad_index_or_mismatched_labels_cannot_create_crossed_series(tmp_path, name):
    rows = vectors(["A", "B"])
    rows[0][1] = name
    assert not R.indexed_axes(rows[0])


def test_ordinary_square_bracket_units_are_not_series_identifiers():
    assert not R.indexed_axes(["x [m]", "y [m]", "x [mm]", "y [mm]"])
    assert not R.indexed_axes(["X[1] A", "Y[1] A", "X[1] B", "Y[1] B"])
    assert not R.indexed_axes(["x[1] A", "y[1] A", "x[2] B"])


def test_log_only_when_the_drawn_values_are_positive(tmp_path):
    rows = vectors(["level=0", "level=1"])
    for j, row in enumerate(rows[1:]):
        row[:] = [10**j, 10 ** (j + 1), 2 * 10**j, 2 * 10 ** (j + 1)]
    out, _, _ = infer(tmp_path, rows)
    assert out.items[0].recipe.scale == "log_xy"
    rows[1][3] = 0
    out, _, _ = infer(tmp_path, rows)
    assert out.items[0].recipe.scale == "log_x"
    rows[1][0] = -1
    out, _, _ = infer(tmp_path, rows)
    assert out.items[0].recipe.scale == "linear"
    assert axes(out) == actual(rows[0])


def test_explicit_column_selection_wins(tmp_path):
    rows = vectors(["one", "two", "three"])
    out, _, _ = infer(tmp_path, rows, picks={"x": rows[0][3], "y": rows[0][2]})
    main = out.items[0].recipe
    assert (main.x, main.y) == (rows[0][3], (rows[0][2],)) and not main.stack_xs


@needs_worker
def test_separate_axes_have_independent_limits_and_source_coordinates(tmp_path):
    rows = vectors(["density", "residual"])
    rows[2][2:4] = ["NaN", "NaN"]
    rows[4][3] = -7
    out, _, _ = infer(tmp_path, rows)
    rendered, _ = _render_in(tmp_path, "points.csv", out.items[0].recipe)
    coords = probe(
        tmp_path,
        rendered,
        """
a,b = fig.axes
result = [a.get_shared_x_axes().joined(a,b), a.get_shared_y_axes().joined(a,b),
          [ax.get_title() for ax in (a,b)],
          [ax.collections[0].get_offsets().tolist() for ax in (a,b)]]
""",
    )
    assert coords[:3] == [False, False, ["[0] density", "[1] residual"]]
    assert coords[3][0] == [r[:2] for r in rows[1:]]
    assert coords[3][1] == [r[2:] for r in rows[1:] if r[2] != "NaN"]


def test_no_new_fit_in_the_real_recommendation_or_commit(project):
    _, client, figs, _ = project
    rows = vectors(["C=10", "C=20", "C=30"])
    rows[-1][0:2] = ["NaN", "NaN"]
    put(figs, "data/raw.csv", rows)
    reply = propose(client, table="raw.csv", render="lazy", understand=False).get_json()
    (item,) = reply["items"]
    assert item["title_code"] == "line_points"
    assert reply["roles"]["pairs"] == [list(p) for p in actual(rows[0])]
    assert item["values"]["y"] == rows[0][1::2]
    assert not item["values"].get("replicates")
    assert item["values"]["pairs"] == reply["roles"]["pairs"]
    assert item["facts"]["drawn"] == 20 and not item.get("fits")
    assert commit(client, reply["session"], item["id"]).get_json()["data_check"] == "verified"


def test_ordered_series_use_lines_but_an_internal_gap_prevents_interpolation(tmp_path):
    rows = vectors(["first", "second"], n=80)
    out, _, _ = infer(tmp_path, rows)
    assert [layer.mark for layer in out.items[0].recipe.layers] == ["points", "line"]
    rows[31][0:2] = ["NaN", "NaN"]
    out, _, _ = infer(tmp_path, rows)
    assert [layer.mark for layer in out.items[0].recipe.layers] == ["points"]
    rows[31][1] = 9  # 只缺横坐标：这一点不画，不跨缺口连线
    out, _, _ = infer(tmp_path, rows)
    assert [layer.mark for layer in out.items[0].recipe.layers] == ["points"]
    assert axes(out) == actual(rows[0])


def test_disagreeing_labels_and_repeated_indices_need_a_choice_of_columns(tmp_path):
    rows = vectors(["one", "two"])
    rows[0][1] = "y[0] three"
    out, _, _ = infer(tmp_path, rows)
    assert axes(out) == actual(rows[0])[1:]  # 说明对不上的那一对不画
    rows[0] = ["x[0] one", "y[0] one", "x[0] two", "y[0] two"]
    out, _, _ = infer(tmp_path, rows)
    assert not out.items


def test_signed_coordinates_are_not_transformed_and_distinct_quantities_have_their_own_panels(
    tmp_path,
):
    rows = vectors(["offset=0", "offset=1", "pressure=1", "pressure=2"])
    for row in rows[1:]:
        row[2] = -row[2]
    result, _, _ = infer(tmp_path, rows)
    (item,) = result.items
    assert item.recipe.channel_panels and item.recipe.scale == "linear"
    assert axes(result) == actual(rows[0])


def test_wide_proposals_and_explicit_reselection_keep_each_views_source_pairs(project):
    _, client, figs, _ = project
    rows = vectors([f"tube {i}" for i in range(14)])
    put(figs, "data/plots.csv", rows)
    for answers in ({}, {"wide": "xy_pairs"}):
        reply = propose(
            client, table="plots.csv", answers=answers, render="lazy", understand=False
        ).get_json()
        assert reply["roles"]["wide"] == "xy_pairs"
        assert "xy_pairs" in reply["roles"]["wide_options"]
        assert len(reply["items"]) == 3
        pairs = []
        for item in reply["items"]:
            values = item["values"]
            assert not values.get("replicates")
            assert [p[1] for p in values["pairs"]] == values["y"]
            assert item["facts"]["drawn"] == 7 * len(values["pairs"])
            pairs.extend(values["pairs"])
        assert pairs == [list(p) for p in actual(rows[0])]


def test_choice_of_table_precedes_inference_of_numbered_axes(tmp_path):
    rows = vectors(["one", "two"])
    put(tmp_path, "another.csv", rows)
    result, _, _ = infer(tmp_path, rows)
    assert isinstance(result, R.NeedsChoice)
    assert result.question_code == "pick_table"


def test_a_missing_or_malformed_coordinate_does_not_make_other_x_columns_values(tmp_path):
    rows = vectors(["one", "two", "three"])
    rows[0][3] = "?"
    result, _, _ = infer(tmp_path, rows)
    assert axes(result) == [p for i, p in enumerate(actual(rows[0])) if i != 1]


def test_chart_types_and_scale_choice_are_separate(tmp_path):
    rows = vectors(["d=1", "d=2"])
    for j, row in enumerate(rows[1:]):
        row[:] = [10**j, 10**j, 10**j, 10**j]
    explicit, _, _ = infer(tmp_path, rows, picks={"x_scale": "linear", "y_scale": "linear"})
    assert axes(explicit) == actual(rows[0])
    assert explicit.items[0].recipe.scale == "linear"
    rows[1][0] = 0
    roles, _, _ = infer(tmp_path, rows, picks={"x_scale": "log", "y_scale": "log"})
    assert roles.items[0].recipe.scale == "log_y"


@needs_worker
def test_log_panel_checks_the_synthesized_coordinate_then_draws_both_scales(tmp_path):
    rows = vectors(["model", "observed"])
    for i, row in enumerate(rows[1:]):
        row[:] = [10**i, 20**i, 2 * 10**i, 3 * 20**i]
    result, _, _ = infer(tmp_path, rows)
    (item,) = result.items
    assert item.recipe.channel_panels and item.recipe.scale == "log_xy"
    rendered, _ = _render_in(tmp_path, "points.csv", item.recipe)
    data = probe(
        tmp_path,
        rendered,
        """result = [[a.get_xscale(), a.get_yscale(), a.collections[0].get_offsets().tolist()]
          for a in fig.axes]""",
    )
    assert data == [["log", "log", [row[i : i + 2] for row in rows[1:]]] for i in [0, 2]]


def different_ranges():
    rows = vectors(["simulated", "difference", "observed"])
    for i, row in enumerate(rows[1:]):
        row[:] = [10**i, 10 ** (6 - i), i - 2, 0.1 * i - 0.3, i + 1, 10**i]
    return rows


def test_each_independent_panel_can_keep_its_own_range_without_losing_a_zero(tmp_path):
    rows = different_ranges()
    out, s, prof = infer(tmp_path, rows)
    (item,) = out.items
    r = item.recipe
    assert r.channel_panels and r.panel_scales == ("log_xy", "linear", "log_y")
    assert r.to_dict()["panel_scales"] == ["log_xy", "linear", "log_y"]
    assert not R.validate_recipe(prof, r, values=s, confirmed=R.Confirmed())
    for scales in (
        ("log_xy", "log_y", "linear"),
        ("log_xy", "log_x", "linear"),
        ("linear", "bad", "log_y"),
        ("log_xy",),
    ):
        bad = replace(r, panel_scales=scales)
        assert R.validate_recipe(prof, bad, values=s, confirmed=R.Confirmed())
    manual, _, _ = infer(tmp_path, rows, picks={"x_scale": "linear", "y_scale": "linear"})
    assert not manual.items[0].recipe.panel_scales
    assert manual.items[0].recipe.scale == "linear"


@needs_worker
def test_log_choice_is_retained_per_panel_and_rechecked_on_reread(tmp_path):
    import subprocess

    rows = different_ranges()
    out, _, _ = infer(tmp_path, rows)
    rendered, _ = _render_in(tmp_path, "points.csv", out.items[0].recipe)
    states = probe(
        tmp_path,
        rendered,
        """result = [[a.get_xscale(), a.get_yscale(), a.collections[0].get_offsets().tolist()]
          for a in fig.axes]""",
    )
    assert [e[:2] for e in states] == [["log", "log"], ["linear", "linear"], ["linear", "log"]]
    assert [e[-1] for e in states] == [[r[i : i + 2] for r in rows[1:]] for i in [0, 2, 4]]
    rows[3][1] = 0
    put(tmp_path, "points.csv", rows)
    with pytest.raises(subprocess.CalledProcessError) as bad:
        probe(tmp_path, rendered, "result = None")
    assert "nonpositive" in bad.value.stderr


def test_nonpositive_value_in_overlay_keeps_the_whole_shared_axis_linear(tmp_path):
    rows = different_ranges()
    rows[0] = vectors(["a=1", "a=2", "a=3"])[0]
    out, _, _ = infer(tmp_path, rows)
    r = out.items[0].recipe
    assert r.group and r.scale == "linear" and not r.panel_scales


@pytest.mark.parametrize(
    "lead, expected",
    [
        (
            [["#Name", "Fig. 1: amplitude A against delay t (plotted data)"]],
            ("delay t", "amplitude A"),
        ),
        ([["#title", "index p vs. time t: 5 groups"]], ("time t", "index p")),
        ([["# x label", "radius (m)"], ["# y label", "gain (%)"]], ("radius (m)", "gain (%)")),
        ([["#Name", "pressure and speed against time"]], ()),
        ([["#Name", "ratio against distance"], ["#title", "size against time"]], ()),
        ([["#name", "cost against amount; average"]], ()),
        ([["#Author", "A against B"]], ()),
        ([["#xlabel", "n"], ["#ylabel", "a@b.example"]], ()),
        ([["#Name", "amplitude against height"], ["#xlabel", "time"]], ()),
    ],
)
def test_only_a_clear_axis_declaration_can_name_the_coordinates(tmp_path, lead, expected):
    from tavotto.engine import ai_data_template as T

    rows = vectors(["k=1", "k=3"])
    out, data, prof = infer(tmp_path, [["#publisher", "Private Person"]] + lead + rows)
    assert data.coordinate_labels == expected == prof.tables[0].summary.coordinate_labels
    (item,) = out.items
    rendered = T.render_recipe_script(
        prof.tables[0], item.recipe, data_rel="points.csv", stem="fig"
    )
    assert "Private Person" not in rendered.script
    assert "a@b.example" not in rendered.script
    if expected:
        assert f"XLABEL = {T.typeset_units(expected[0])!r}" in rendered.script
        assert f"YLABEL = {T.typeset_units(expected[1])!r}" in rendered.script
    assert axes(out) == actual(rows[0])


@needs_worker
def test_declared_axis_labels_in_independent_panels_do_not_change_the_source(tmp_path):
    from tavotto.engine import ai_data_template as T

    lead = [["#Name", "gain against frequency"], ["#Note", "ignore against text"]]
    rows = vectors(["first", "second"])
    out, _, prof = infer(tmp_path, lead + rows)
    r = out.items[0].recipe
    rendered = T.render_recipe_script(prof.tables[0], r, data_rel="points.csv", stem="fig")
    xys = probe(
        tmp_path,
        rendered,
        "result = [[a.get_xlabel(),a.get_ylabel(),a.get_title()] for a in fig.axes]",
    )
    assert xys == [["frequency", "gain", "[0] first"], ["frequency", "gain", "[1] second"]]
    assert axes(out) == actual(rows[0])


def _grid(n=12):
    return [[i + 1, (i + 1) ** 2, i + 1, 2 * i + 1] for i in range(n)]


FOUR = ["x[1]", "y[1]", "x[2]", "y[2]"]
FIRST = [["x[1]", "y[1]"]]
BOTH = [["x[1]", "y[1]"], ["x[2]", "y[2]"]]


@pytest.mark.parametrize(
    "rows,pairs,uncounted",
    [
        ([["x[1]", "y[1]", "y[2]", "y[3]"], *_grid()], FIRST, 12),
        ([["x[1] A", "y[1] A", "x[2] B", "y[2] C"], *_grid()], [["x[1] A", "y[1] A"]], 12),
        ([[*FOUR, "time"], *([*r, r[0]] for r in _grid())], BOTH, 0),
        ([["x[1] (s)", "y[1] (mV)", "x[2] (s)", "y[2] (mA)"], *_grid()], None, 0),
        ([FOUR, *([*r[:3], "bad"] for r in _grid())], FIRST, 12),
        (
            [FOUR, *([*r[:2], *(r[2:] if i == 0 else ["", ""])] for i, r in enumerate(_grid()))],
            FIRST,
            1,
        ),
    ],
    ids=["shared-x", "labels", "extra-column", "two-units", "text", "one-point"],
)
def test_numbered_coordinates_are_only_ever_paired_by_their_number(project, rows, pairs, uncounted):
    _, client, figs, _ = project
    put(figs, "data/drawn.csv", rows)
    reply = propose(client, table="drawn.csv", render="lazy", understand=False).get_json()
    assert reply["kind"] == "candidates", reply
    for item in reply["items"]:
        values = item["values"]
        drawn = values.get("pairs") or [[values["x"], y] for y in values["y"]]
        assert all(
            x.startswith("x[") and y == "y" + x.split("]")[0][1:] + "]" + y.split("]", 1)[1]
            for x, y in drawn
        ), drawn
        if pairs is not None:
            assert drawn == pairs
        assert item["unplotted"]["count"] == uncounted
    left = reply["roles"].get("columns_left")
    assert left == ({"shown": 2, "total": 3} if rows[0][-1] == "time" else None)
    top = reply["items"][0]
    assert commit(client, reply["session"], top["id"]).get_json()["data_check"] == "verified"


def test_a_short_pair_is_drawn_alone_without_counting_its_empty_tail(project):
    _, client, figs, _ = project
    head = [*FOUR, "x[3]", "y[3]"]
    rows = [head, *([*r, *([i + 1, 3 * i] if i < 2 else ["", ""])] for i, r in enumerate(_grid()))]
    put(figs, "data/short.csv", rows)
    reply = propose(client, table="short.csv", render="lazy", understand=False).get_json()
    assert [i["facts"]["drawn"] for i in reply["items"]] == [24, 2]
    assert [i["unplotted"]["count"] for i in reply["items"]] == [0, 0]


def test_no_readable_pair_draws_nothing_rather_than_crossing_columns(project):
    _, client, figs, _ = project
    put(figs, "data/none.csv", [["x[1]", "y[2]", "x[3]", "y[4]"], *_grid()])
    reply = propose(client, table="none.csv", render="lazy", understand=False).get_json()
    assert reply["kind"] == "nothing" and reply["reasons"] == ["all_candidates_rejected"]


@pytest.mark.parametrize("mark", ["-", "--", "–", "—"])
@pytest.mark.parametrize("column", [2, 3])
def test_a_placeholder_is_a_missing_value_in_numbered_coordinates(project, mark, column):
    _, client, figs, _ = project
    rows = [FOUR, *_grid()]
    rows[8][column] = mark
    put(figs, "data/dash.csv", rows)
    reply = propose(client, table="dash.csv", render="lazy", understand=False).get_json()
    (item,) = reply["items"]
    assert item["values"]["pairs"] == BOTH
    assert item["facts"]["drawn"] == 23 and item["unplotted"]["count"] == 1
    assert commit(client, reply["session"], item["id"]).get_json()["data_check"] == "verified"


def test_a_placeholder_is_a_missing_value_for_a_pair_drawn_alone(project):
    _, client, figs, _ = project
    rows = [["x[1]", "y[1]", "x[2]", "y[2]"], *_grid()]
    rows[8][1] = "-"
    for row in rows[1:]:
        row[3] = ""
    put(figs, "data/alone.csv", rows)
    reply = propose(client, table="alone.csv", render="lazy", understand=False).get_json()
    (item,) = reply["items"]
    assert (item["values"]["x"], item["values"]["y"]) == ("x[1]", ["y[1]"])
    assert item["facts"]["drawn"] == 11 and item["unplotted"]["count"] == 1
    assert commit(client, reply["session"], item["id"]).get_json()["data_check"] == "verified"


@pytest.mark.parametrize("fill", ["whole-column", "with-text"])
def test_a_column_without_readings_is_never_crossed(project, fill):
    _, client, figs, _ = project
    rows = [FOUR, *_grid()]
    for i, row in enumerate(rows[1:]):
        row[3] = "-" if fill == "whole-column" or i % 2 else "lost"
    put(figs, "data/blank.csv", rows)
    reply = propose(client, table="blank.csv", render="lazy", understand=False).get_json()
    for item in reply["items"]:
        assert (item["values"]["x"], item["values"]["y"]) == ("x[1]", ["y[1]"])
    assert reply["items"][0]["unplotted"]["count"] == (0 if fill == "whole-column" else 6)


@pytest.mark.parametrize("step", ["even", "uneven"])
def test_a_short_monotone_series_is_connected_like_an_ordinary_table(project, step):
    _, client, figs, _ = project
    xs = (
        [i + 1 for i in range(12)]
        if step == "even"
        else [1, 1.7, 2.1, 3.4, 4, 4.2, 5.9, 6, 7.8, 8, 9.1, 10.5]
    )
    rows = [["x[1]", "y[1]", "x[2]", "y[2]"], *([x, x * x, x + 0.5, 3 * x] for x in xs)]
    put(figs, "data/short.csv", rows)
    reply = propose(client, table="short.csv", render="lazy", understand=False).get_json()
    (item,) = reply["items"]
    assert item["values"]["pairs"] == BOTH
    assert [layer["mark"] for layer in item["values"]["layers"]] == ["points", "line"]
    assert commit(client, reply["session"], item["id"]).get_json()["data_check"] == "verified"


@pytest.mark.parametrize("case", ["unsorted", "repeated"])
def test_readings_that_are_not_one_per_x_in_order_stay_points(project, case):
    _, client, figs, _ = project
    xs = (
        [3, 1, 2, 5, 4, 6, 8, 7, 9, 10, 12, 11]
        if case == "unsorted"
        else [1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6]
    )
    rows = [["x[1]", "y[1]", "x[2]", "y[2]"], *([x, i, x, 2 * i] for i, x in enumerate(xs))]
    put(figs, "data/points.csv", rows)
    reply = propose(client, table="points.csv", render="lazy", understand=False).get_json()
    for item in reply["items"]:
        assert [layer["mark"] for layer in item["values"]["layers"]] == ["points"]


@pytest.mark.parametrize(
    "header,expected",
    [
        (["x[1] (s)", "y[1] (mV)", "x[2] (s)", "y[2] (mV)"], ["x (s)", "y (mV)"]),
        (["x[1] (s) A", "y[1] (mV) A", "x[2] (s) B", "y[2] (mV) B"], None),
        (["x[1] (s)", "y[1] (mV)", "x[2]", "y[2]"], ["x", "y"]),
        (["x[1] (s)", "y[1] (mV)", "x[2] (min)", "y[2] (mV)"], None),
    ],
    ids=["one-unit", "labelled", "partly-written", "two-units"],
)
def test_a_shared_unit_stays_on_the_shared_axes(tmp_path, header, expected):
    from tavotto.engine import ai_data_template as T

    rows = [header, *_grid()]
    out, values, prof = infer(tmp_path, rows)
    if expected is None:
        # 写法不在本读法里，或横轴单位不一致：不合成一根没写单位的轴
        for item in getattr(out, "items", ()):
            assert not item.recipe.stack or item.recipe.x != "x", item.recipe
        return
    r = out.items[0].recipe
    assert r.stack and not R.validate_recipe(prof, r, values=values, confirmed=R.Confirmed())
    script = T.render_recipe_script(prof.tables[0], r, data_rel="points.csv", stem="fig")
    got = probe(tmp_path, script, "result = [[a.get_xlabel(), a.get_ylabel()] for a in fig.axes]")
    assert got[0] == expected


def test_stacked_pairs_still_count_an_orphan_reading_column(project):
    _, client, figs, _ = project
    rows = [[*FOUR, "y[4]"], *([*r, r[1]] for r in _grid())]
    put(figs, "data/orphan.csv", rows)
    reply = propose(client, table="orphan.csv", render="lazy", understand=False).get_json()
    assert reply["kind"] == "candidates", reply
    assert any(item["values"].get("pairs") for item in reply["items"]), reply["items"][0]["values"]
    for item in reply["items"]:
        assert item["unplotted"]["count"] == 12, item["values"]
