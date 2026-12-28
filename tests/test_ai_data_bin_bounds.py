# ruff: noqa: F811 - project 是测试夹具
"""横向的区间有两条边，纵向各项不确定度有自己的正负偏差。"""

from dataclasses import replace

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_propose import commit, project, propose, put  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_template import _render_in, needs_worker, probe


def bins():
    return [
        [
            "Momentum [GeV]",
            "Momentum [GeV] LOW",
            "Momentum [GeV] HIGH",
            "Rate",
            "stat +",
            "stat -",
            "sys,source +",
            "sys,source -",
        ],
        [2, 0, 5, 30, 3, -1, 1, -2],
        [7, 5, 10, 24, 4, -4, 0, 0],
        [11, 10, 19, 8, 2, -3, 1, -1],
    ]


def choices(folder, rows, **kwargs):
    path = put(folder, "trial.csv", rows)
    values = adf.inspect_data_source(path, None, v2=True)
    profile = adf.profile_folder(folder)
    return (
        R.default_candidates(profile, values=values, confirmed=R.Confirmed(), **kwargs),
        values,
        profile,
    )


def test_positive_and_negative_displacements_are_never_joined_across_components(tmp_path):
    result, values, profile = choices(tmp_path, bins())
    assert result.roles["x"] == "Momentum [GeV]"
    assert result.roles["y"] == ["Rate"]
    assert len(result.items) == 2
    for item, stem in zip(result.items, ("stat", "sys,source"), strict=True):
        r = item.recipe
        assert r.x == "Momentum [GeV]" and r.y == ("Rate",)
        assert item.code == "points_err" and r.convention == "binned_errors"
        assert r.err == stem + " +" and r.err_kind == "unknown"
        assert item.quantity == stem
        assert [q.mark for q in r.layers] == ["points"]
        # 只有规则能指定领域画法。来自模型的同名字段仍被拒收。
        with pytest.raises(R.RecipeError, match="recipe_unknown_key"):
            R.FigureRecipe.from_dict(r.to_dict())
        assert not R.validate_recipe(profile, r, confirmed=R.Confirmed(), values=values)
        for fake in (
            replace(r, err="stat -"),
            replace(r, y=("Momentum [GeV] HIGH",)),
            replace(r, x="Rate"),
            replace(r, convention="subjects"),
        ):
            assert R.validate_recipe(profile, fake, confirmed=R.Confirmed(), values=values)


@needs_worker
def test_coordinates_of_the_actual_point_and_four_independent_endpoints(tmp_path):
    result, _, _ = choices(tmp_path, bins())
    rendered, _ = _render_in(tmp_path, "trial.csv", result.items[0].recipe)
    got = probe(
        tmp_path,
        rendered,
        """
ax = fig.axes[0]
err, = ax.containers
hx, vy = err.lines[2]
result = [hx.get_segments()[0].tolist(), vy.get_segments()[0].tolist(),
          hx.get_segments()[2].tolist(), vy.get_segments()[2].tolist(),
          ax.get_title(), ax.get_ylabel()]
""",
    )
    assert got[:4] == [
        [[0, 30], [5, 30]],
        [[2, 29], [2, 33]],
        [[10, 8], [19, 8]],
        [[11, 5], [11, 10]],
    ]
    assert "stat" in got[4] and "Rate" in got[5]


def test_err_sources_in_lazy_preview_and_verified_commit(project):
    _, client, figs, _ = project
    put(figs, "data/bins.csv", bins())
    result = propose(client, table="bins.csv", render="lazy", understand=False).get_json()
    assert [q["quantity"] for q in result["items"]] == ["stat", "sys,source"]
    for q in result["items"]:
        assert q["values"]["bin_bounds"] == bins()[0][1:3]
        assert q["values"]["y"] == ["Rate"] and q["error"] == "unknown"
        assert q["error_column"] == q["quantity"] + " +"
        assert q["error_lower_column"] == q["quantity"] + " -"
        assert q["facts"]["drawn"] == 3
    assert (
        commit(client, result["session"], result["items"][1]["id"]).get_json()["data_check"]
        == "verified"
    )


@pytest.mark.parametrize(
    ("i", "j", "v"),
    [
        (1, 1, 3),
        (1, 2, 6),
        (1, 1, 5),
        (2, 4, -2),
        (1, 7, 5),
        (1, 3, "NaN"),
        (1, 2, "NaN"),
        (2, 7, "missing"),
        (3, 0, 7),
        (1, 5, "-2%"),
    ],
)
def test_inconsistent_signs_bounds_and_gaps_never_get_an_error_chart(tmp_path, i, j, v):
    rows = bins()
    rows[i][j] = v
    result, _, _ = choices(tmp_path, rows)
    assert isinstance(result, R.Candidates)
    assert result.items or result.reasons == ("all_candidates_rejected",)
    for q in result.items:
        assert not q.recipe.err and not q.recipe.convention
        assert q.recipe.x == rows[0][0] and q.recipe.y == ("Rate",)
        assert [layer.mark for layer in q.recipe.layers] == ["points"]


@pytest.mark.parametrize(
    ("j", "v"),
    [
        (1, "Aux LOW"),
        (5, "sys -"),
        (2, "Momentum [MeV] HIGH"),
        (4, "Efficiency +"),
        (6, "sys,other +"),
        (4, "stat % +"),
    ],
)
def test_names_must_specify_the_same_axis_and_error_component(tmp_path, j, v):
    rows = bins()
    rows[0][j] = v
    result, _, _ = choices(tmp_path, rows)
    assert not any(q.recipe.convention == "binned_errors" for q in getattr(result, "items", ()))


def test_user_chosen_columns_are_not_replaced(tmp_path):
    result, _, _ = choices(tmp_path, bins(), picks={"x": "Rate", "y": "stat +"})
    assert result.items[0].recipe.x == "Rate"
    assert result.items[0].recipe.y == ("stat +",)
    assert not any(q.recipe.convention == "binned_errors" for q in result.items)


def test_runtime_uses_new_widths_and_rejects_stale_or_reversed_ranges(tmp_path, monkeypatch):
    mod = runtime(tmp_path, monkeypatch)
    header, *rows = bins()
    rows = [list(map(str, row)) for row in rows]

    def widths():
        return mod.bin_error_geometry(header, rows, header[0], "Rate", "sys,source +")

    xs, ys, horizontal, vertical = widths()
    assert xs == [2, 7, 11] and ys == [30, 24, 8]
    assert horizontal == ([2, 2, 1], [3, 3, 8])
    assert vertical == ([2, 0, 1], [1, 0, 1])
    rows[0][7] = "-4"
    assert widths()[-1][0][0] == 4
    rows[0][7] = "4"
    with pytest.raises(ValueError, match="signs"):
        widths()
    rows[0][7] = "-4"
    rows[1][1] = "3"
    with pytest.raises(ValueError, match="limits"):
        widths()
    header[7] = "sys,total -"
    with pytest.raises(ValueError, match="columns"):
        widths()


def test_never_truncate_the_error_components_or_infer_errors_from_one_pair_of_bounds(tmp_path):
    rows = bins()
    for i in range(3):
        rows[0].extend([f"sys,extra{i} +", f"sys,extra{i} -"])
        for row in rows[1:]:
            row.extend([1, -1])
    result, _, _ = choices(tmp_path, rows)
    (single,) = result.items
    assert single.code == "scatter" and single.recipe.y == ("Rate",)
    assert not adf.bin_error_columns(rows[0][:4])


def test_bin_validation_is_anchored_in_the_actual_header_without_row_values(tmp_path):
    result, _, profile = choices(tmp_path, bins())
    r = result.items[0].recipe
    assert not R.validate_recipe(profile, r, confirmed=R.Confirmed())
    for fake in (
        replace(r, x="Momentum [GeV] LOW"),
        replace(r, err="stat -"),
        replace(r, scale="log_x"),
    ):
        assert R.validate_recipe(profile, fake, confirmed=R.Confirmed())
