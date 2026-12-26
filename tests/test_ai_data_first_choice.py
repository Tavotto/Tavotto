"""首选图排得对不对的三条证据（ADR 0178 修订 2026-12-23）：横轴没有顺序就不先连线、误差列的几种写法、并列的组不拿第一组当横轴。
每条都带反例：真的有序横轴、名字像误差词的测量值、时间 × 组别的曲线都照旧。"""

from __future__ import annotations

import random

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_propose as P,
)


def _items(tmp_path, header, rows, hint=None):
    text = "\n".join(",".join(map(str, r)) for r in [header, *rows])
    (tmp_path / "t.csv").write_text(text, encoding="utf-8")
    return _proposed_items(tmp_path, hint=hint)


def _proposed_items(tmp_path, **kwargs):
    """仅取备选元数据的测试不应把会话和候选目录留给后续用例。"""
    out = P.propose(
        tmp_path, project=str(tmp_path), folder=None, render="lazy", understand=False, **kwargs
    )
    if session := out.get("session"):
        assert P.discard(str(tmp_path), session)
    return out["items"]


def _noise(mean, sd=0.5, _rng=random.Random(3)):
    return round(_rng.gauss(mean, sd), 3)


SHUFFLED = [1, 50, 5, 100, 10, 20, 2, 75, 30, 60]


def test_an_unordered_measurement_is_a_scatter_first_and_the_line_stays_available(tmp_path):
    items = _items(tmp_path, ["load_N", "ext_mm"], [[i, _noise(3 * i)] for i in SHUFFLED])
    codes = [i["title_code"] for i in items]
    assert codes[0] == "scatter_fit"
    assert "line_points" in codes


@pytest.mark.parametrize(
    ("x", "order"),
    [
        ("load_N", sorted(SHUFFLED)),  # 从小到大排好的
        ("load_N", sorted(SHUFFLED, reverse=True)),
        ("conc", SHUFFLED),  # 名字说是有序的量：打乱了顺序也照旧连线
        ("load_N", [*range(1, 9), *range(8, 0, -1)]),  # 来回扫描
    ],
)
def test_an_ordered_axis_still_gets_the_line_first(tmp_path, x, order):
    items = _items(tmp_path, [x, "ext_mm"], [[i, _noise(3 * i)] for i in order])
    assert items[0]["values"]["family"] == "trend"


@pytest.mark.parametrize("name", ["S.D", "S.D.", "s.d.", "S.E.M.", "S.E.M"])
def test_dotted_error_names_are_errors(name):
    kind, partners = adf.error_match(name, ["Mean", "sample"])
    assert kind in ("sd", "sem")
    assert partners == ["Mean"]


@pytest.mark.parametrize("name", ["U.S. dollars", "S.Dakota", "Mr.S.Dean", "O.S.D.P"])
def test_other_dotted_names_are_not_errors(name):
    assert adf.error_match(name, ["Mean", "sample"])[0] is None


def test_an_error_column_finds_its_measure_by_the_shared_stem():
    others = ["sp", "leaf_total_ions", "root_total_ions"]
    assert adf.error_match("leaf_total_SE", others) == ("sem", ["leaf_total_ions"])


@pytest.mark.parametrize(
    ("name", "others"),
    [
        ("soil_total_Se", ["soil_total_As"]),  # 硒
        ("soil_total_se", ["soil_total_as"]),
        ("leaf_total_SE", ["leaf_total_N", "leaf_total_P"]),  # 说不清是谁的误差
        ("leaf_SE", ["leaf_mass"]),  # 只共用一个词，证据不够
    ],
)
def test_a_stem_match_does_not_guess(name, others):
    assert adf.error_match(name, others)[0] is None


def test_doses_that_start_at_zero_are_groups(tmp_path):
    header = ["0 ng/ml Dox", "0.5 ng/mL Dox", "1 ng/mL Dox"]
    items = _items(
        tmp_path, header, [[_noise(5, 1), _noise(6, 1), _noise(8, 1)] for _ in range(10)]
    )
    assert items[0]["title_code"] == "points_mean"
    assert items[0]["values"]["y"] == header


@pytest.mark.parametrize(
    "cols", [("0", "10", "20"), ("1 h", "2 h"), ("0 h", "2 mg"), ("0 h", "signal"), ("time", "0 h")]
)
def test_zero_level_needs_a_shared_unit_and_a_zero(cols):
    assert not conventions.zero_level(cols)


def test_a_number_column_beside_the_groups_is_not_an_axis(tmp_path):
    rows = [[i + 1, _noise(5, 1), _noise(6, 1), _noise(8, 1)] for i in range(10)]
    items = _items(tmp_path, ["Mouse #", "Control", "Drug A", "Drug B"], rows)
    assert items[0]["title_code"] == "points_mean"
    assert items[0]["values"]["y"] == ["Control", "Drug A", "Drug B"]


@pytest.mark.parametrize("x", ["Day", "Time (h)", "Cycle", "Generation", "天数", "Trial"])
def test_a_time_like_column_beside_the_groups_is_still_the_axis(tmp_path, x):
    rows = [[i + 1, _noise(5, 1), _noise(6, 1), _noise(8, 1)] for i in range(10)]
    items = _items(tmp_path, [x, "Control", "Drug A", "Drug B"], rows)
    assert items[0]["values"]["family"] == "trend"
    assert items[0]["values"]["x"] == x


def test_layered_headers_that_form_a_grid_are_two_factors():
    cols = [f"{g} · {c}" for g in ("ANT1", "ANT2") for c in ("PBMC", "Leukemia")]
    assert conventions.two_factors(cols)[0] == ("ANT1", "PBMC")


@pytest.mark.parametrize(
    "leaves", [("1", "2"), ("x", "y"), ("Time (h)", "OD"), ("Mean", "SD"), ("n", "value")]
)
def test_layered_replicates_axes_and_statistics_are_not_factors(leaves):
    cols = [f"{g} · {c}" for g in ("Sham", "Injured") for c in leaves]
    assert conventions.two_factors(cols) is None


def test_rounded_observations_keep_raw_pairs_by_group(tmp_path):
    rows = [
        [x, i * 2 + j, g]
        for i, x in enumerate(SHUFFLED + [5, 1, 20, 1])
        for j, g in enumerate(("A", "B"))
    ]
    items = _items(tmp_path, ["width", "mass", "species"], rows)
    assert items[0]["title_code"] == "scatter"
    assert items[0]["values"]["group"] == "species"
    assert {"scatter_fit", "line_points"} <= {i["title_code"] for i in items}


@pytest.mark.parametrize("other", [sorted(SHUFFLED), SHUFFLED[:7], [1, 2, 1, 3, 4, 5] * 3])
def test_only_one_unordered_group_is_insufficient(tmp_path, other):
    rows = [
        [x, i + j, g]
        for j, (g, xs) in enumerate([("A", SHUFFLED * 2 + [1]), ("B", other)])
        for i, x in enumerate(xs)
    ]
    assert _items(tmp_path, ["width", "mass", "species"], rows)[0]["values"]["family"] == "trend"


@pytest.mark.parametrize(
    "axis,xs",
    [
        ("dose", SHUFFLED + [1, 5, 1]),
        ("position", [1, 4, 3, 8, 5, 7, 2, 6, 3, 4, 3]),
        ("width", SHUFFLED * 2),
    ],
)
def test_ordered_or_balanced_levels_are_not_rounded_measurements(tmp_path, axis, xs):
    assert (
        _items(tmp_path, [axis, "mass"], [[x, i % 7] for i, x in enumerate(xs)])[0]["values"][
            "family"
        ]
        == "trend"
    )


def test_rounded_pairs_are_verified_in_worker(tmp_path):
    rows = SHUFFLED + [5, 1, 20, 1]
    (tmp_path / "samples.csv").write_text(
        "width,mass\n" + "".join(f"{x},{(i * 7) % 19}\n" for i, x in enumerate(rows)),
        encoding="utf-8",
    )
    out = P.propose(tmp_path, project=str(tmp_path), folder=None, render="lazy", understand=False)
    try:
        top = out["items"][0]
        assert top["title_code"] == "scatter"
        assert top["coverage"]["raw_checked"] and top["facts"]["drawn"] == len(rows)
        assert P.ensure_thumbnail(str(tmp_path), out["session"], top["id"]).is_file()
    finally:
        P.discard(str(tmp_path), out["session"])
