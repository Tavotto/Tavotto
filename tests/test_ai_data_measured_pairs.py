"""两个观测量的表，列序、记录顺序和取整后重复的位置各说明什么。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_recipe as R
from tests.test_ai_data_first_choice import _proposed_items

# 两列一一对应。模拟分辨率有限的测量，横坐标间距和每个位置的记录数都不相等。
READINGS = [
    (x, round(5 * x - (j + 1) ** 2 + i / 10, 2))
    for i, x in enumerate([1, 1.4, 1.9, 2.8, 3, 4.3, 4.8, 6.4, 7.5, 8.3, 9.1, 12])
    for j in range(1 + i % 3)
]


def write(tmp_path, headers, rows):
    data = ",".join(headers) + "\n" + "".join(f"{x},{y}\n" for x, y in rows)
    (tmp_path / "measurements.csv").write_text(data, encoding="utf-8")


def views(tmp_path, headers, rows=READINGS, **kwargs):
    write(tmp_path, headers, rows)
    return _proposed_items(tmp_path, **kwargs)


@pytest.mark.parametrize(
    "headers",
    [
        ("speed", "distance"),
        ("直径", "质量"),
        ("width (mm)", "weight (kg)"),
        ("wt", "height"),
    ],
)
@pytest.mark.parametrize("order", [READINGS, READINGS[::-1], READINGS[::2] + READINGS[1::2]])
def test_rounded_measurements_keep_the_raw_pairs_in_either_order(tmp_path, headers, order):
    out = views(tmp_path, headers, order)
    first = out[0]
    v = first["values"]
    assert first["title_code"] == "scatter"
    assert (v["x"], v["y"]) == (headers[0], [headers[1]])
    assert [q["mark"] for q in v["layers"]] == ["points"]
    assert first["facts"]["drawn"] == len(order) and first["coverage"]["raw_checked"]
    assert not any(q["values"].get("stack") for q in out)


def levels():
    return [
        (round(3 + (j * 31 + i * 23) % 43 + i / 50, 3), y)
        for i, y in enumerate([1.5, 9.4, 3.2, 12, 2.3, 8, 13.4, 0.5, 3.4, 11.5])
        for j in range(4)
    ]


def test_a_repeated_physical_reading_is_not_a_reason_to_swap_axes(tmp_path):
    items = views(tmp_path, ("volume", "density"), levels())
    assert items[0]["title_code"] == "scatter"
    assert all(v["values"]["x"] == "volume" for v in items)
    assert all(v["values"]["y"] == ["density"] for v in items)


@pytest.mark.parametrize("right", ["KO", "Mutant", "drug B", "case"])
def test_a_wild_type_control_still_starts_with_groups(tmp_path, right):
    rows = [(2 + ((i * 17) % 23) / 10, 3 + ((i * 7) % 19) / 9) for i in range(21)]
    items = views(tmp_path, ("wt", right), rows)
    assert items[0]["values"]["family"] == "comparison"


@pytest.mark.parametrize("x", ["time", "dose", "temperature", "Cycle", "年", "Velocity setting"])
def test_distinct_levels_or_an_explicit_setting_are_not_overruled(tmp_path, x):
    assert views(tmp_path, (x, "mass"))[0]["values"]["family"] == "trend"


@pytest.mark.parametrize("cols", [("diameter", "mass"), ("width", "weight")])
def test_a_fixed_grid_and_deliberate_repeats_are_still_a_series(tmp_path, cols):
    for xs in [list(range(1, 12)), [1.3, 4.2, 5.3, 7.2, 11, 15, 19, 26, 27, 35]]:
        rows = [(x, i * 4 + j) for i, x in enumerate(xs) for j in range(3)]
        assert views(tmp_path, cols, rows)[0]["values"]["family"] == "trend"


def test_no_name_evidence_and_no_duplicates_still_give_the_previous_view(tmp_path):
    assert views(tmp_path, ("A", "B"))[0]["values"]["family"] == "trend"
    distinct = [row for row, nxt in zip(READINGS, READINGS[1:]) if row[0] != nxt[0]]
    assert views(tmp_path, ("length", "mass"), distinct)[0]["values"]["family"] == "trend"


def test_gaps_and_two_sweeps_are_not_rounded_observation_pairs(tmp_path):
    outward = [(x, y + 1) for x, y in reversed(READINGS)]
    assert (
        views(tmp_path, ("speed", "distance"), READINGS + outward)[0]["values"]["family"] == "trend"
    )
    # 第一列缺了记录，不可据另一列推断一一对应。
    missing = [(x if i != 1 else "", y) for i, (x, y) in enumerate(READINGS)]
    assert views(tmp_path, ("speed", "distance"), missing)[0]["values"]["family"] == "trend"


def test_user_columns_and_distribution_choice_take_precedence(tmp_path):
    cols = ("wt", "height")
    items = views(tmp_path, cols, answers={"wide": "groups"})
    assert items[0]["values"]["family"] == "comparison"
    items = views(tmp_path, cols, answers={"x": "height", "y": ["wt"]})
    assert items[0]["values"]["x"] == "height" and items[0]["values"]["y"] == ["wt"]


@pytest.mark.parametrize(
    "cols",
    [
        ("speed", "velocity"),
        ("weight", "mass"),
        ("WT", "height"),
        ("Mass A (kg)", "width"),
        ("depth", "mean ± SD"),
    ],
)
def test_same_quantity_or_ambiguous_headings_are_insufficient(tmp_path, cols):
    write(tmp_path, cols, READINGS)
    s = adf.inspect_data_source(tmp_path / "measurements.csv", v2=True)
    assert not R._measured_pair(s)


def test_identical_repetitions_do_not_make_an_ordered_curve_a_scatter(tmp_path):
    exact = [(x, 2 * x) for x, _ in READINGS]
    assert views(tmp_path, ("width", "mass"), exact)[0]["values"]["family"] == "trend"


def test_unbalanced_physical_pair_without_wide_groups(tmp_path):
    rows = [(2 + i * 7 % 21 + i / 100, 180 - (i * 3 % 17)) for i in range(26)]
    out = views(tmp_path, ("wt", "height"), rows)
    assert out[0]["title_code"] == "scatter"
    assert not any(q["values"].get("stack") for q in out)


def test_render_measured_pair_without_implied_replicates(tmp_path):
    write(tmp_path, ("area", "pressure"), levels())
    project = str(tmp_path)
    got = P.propose(tmp_path, project=project, folder=None, render="lazy", understand=False)
    try:
        first = got["items"][0]
        assert first["title_code"] == "scatter" and first["facts"]["drawn"] == len(levels())
        assert got["roles"].get("x_basis") != "picked_user"
        # 横轴选项按约定排除当前纵轴，两个量在纵轴选择器中都可用。
        assert got["roles"]["options"]["x"] == ["area"]
        assert set(got["roles"]["options"]["y"]) == {"area", "pressure"}
        assert first["coverage"]["raw_checked"]
        assert P.ensure_thumbnail(project, got["session"], first["id"]).is_file()
    finally:
        P.discard(project, got["session"])
