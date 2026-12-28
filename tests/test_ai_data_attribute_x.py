"""摆放位置与每条记录各自的计数不当默认横轴（下拉里照旧可选、点名照用）。表都是这里现造的。"""

from __future__ import annotations

import random

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as r


def entry(tmp_path, header, rows):
    path = tmp_path / "t.csv"
    text = "\n".join([",".join(header), *(",".join(map(str, x)) for x in rows)]) + "\n"
    path.write_text(text, encoding="utf-8")
    s = adf.inspect_data_source(path, None, v2=True)
    return s, adf.TableEntry(path.name, None, False, s)


def roles(tmp_path, header, rows, **picks):
    s, e = entry(tmp_path, header, rows)
    got = r._resolve_roles_raw(e, None, {"y": "unsure", "x": "unsure", "group": "unsure", **picks})
    return s, got


def rnd(k):
    return round(random.Random(k).uniform(0.1, 9.9), 3)


def plate(name):
    """处理组是文字，摆放位置打乱、每个位置重复出现。"""
    spots = [3, 7, 1, 8, 2, 6, 4, 5]
    return ["strain", name, "OD600"], [
        [("mutant", "parent")[i % 2], spots[(i * 3) % 8], rnd(i)] for i in range(48)
    ]


def records(count_name):
    """一行一位受访者：计数列很偏，其余是连续测量。"""
    tallies = [0] * 30 + [1] * 24 + [2] * 14 + [3] * 8 + [4] * 2
    random.Random(7).shuffle(tallies)
    return ["Age", count_name, "BMI", "Glucose"], [
        [20 + (i * 17) % 41, n, rnd(i), rnd(i + 500)] for i, n in enumerate(tallies)
    ]


@pytest.mark.parametrize("name", ["well_row", "Plot no", "pos_x", "Lane", "孔位"])
def test_a_place_on_the_bench_is_not_the_default_x(tmp_path, name):
    header, rows = plate(name)
    s, got = roles(tmp_path, header, rows)
    assert s.attributes == [name]
    assert got.x_ord != name and name in got.options["x"]
    _s, picked = roles(tmp_path, header, rows, x=name)
    assert picked.x_ord == name


@pytest.mark.parametrize("name", ["Siblings", "Prior admissions", "Number of falls", "孕次"])
def test_a_per_record_tally_is_not_the_default_x(tmp_path, name):
    header, rows = records(name)
    s, got = roles(tmp_path, header, rows)
    assert s.attributes == [name]
    assert got.x_ord != name and name in got.options["x"]
    _s, picked = roles(tmp_path, header, rows, x=name)
    assert picked.x_ord == name


@pytest.mark.parametrize(
    "name,levels",
    [
        ("Dose", [0, 1, 2]),  # 均衡的处理水平
        ("Column temperature", [25, 30, 35]),  # 带到「列」字样的实验条件
        ("Temperature", [4, 25, 37]),
    ],
)
def test_a_designed_factor_stays_on_x(tmp_path, name, levels):
    rows = [[levels[(i * 2) % 3], rnd(i)] for i in range(36)]
    s, got = roles(tmp_path, [name, "Activity"], rows)
    assert s.attributes == [] and got.x_ord == name


def test_a_scan_along_position_stays_on_x(tmp_path):
    """沿样品扫描：位置逐行递增，是真的横轴。"""
    rows = [[i * 0.5, rnd(i)] for i in range(40)]
    s, got = roles(tmp_path, ["position", "intensity"], rows)
    assert s.attributes == [] and got.x_ord == "position"


def condition(name):
    """实验条件：对照组条数多、行序打乱，分布像计数，但列名不是。"""
    levels = [0] * 24 + [1] * 6 + [5] * 6 + [10] * 6
    random.Random(3).shuffle(levels)
    return [name, "Activity"], [[v, rnd(i)] for i, v in enumerate(levels)]


@pytest.mark.parametrize(
    "name",
    [
        "dose_mg",
        "Concentration (uM)",
        "freeze_thaw_cycles",
        "number of doses",
        "number_of_layers",
        "num_of_pulses",
        "cell_count",
    ],
)
def test_a_skewed_condition_stays_on_x(tmp_path, name):
    header, rows = condition(name)
    s, got = roles(tmp_path, header, rows)
    assert s.attributes == [] and got.x_ord == name


def test_a_control_group_listed_last_stays_on_x(tmp_path):
    values = [1] * 6 + [5] * 6 + [10] * 6 + [0] * 24
    rows = [[v, rnd(i)] for i, v in enumerate(values)]
    s, got = roles(tmp_path, ["Concentration (uM)", "Activity"], rows)
    assert s.attributes == [] and got.x_ord == "Concentration (uM)"


def test_days_with_dropout_by_subject_stay_on_x(tmp_path):
    """按受试者排列、后期脱落：靠后的天数条数少。"""
    rows = [[day, rnd(n * 10 + day)] for n in range(12) for day in range(1, 7 if n < 2 else 4)]
    s, got = roles(tmp_path, ["day", "weight"], rows)
    assert s.attributes == [] and got.x_ord == "day"


@pytest.mark.parametrize("name", ["spikes", "spike count"])
def test_a_count_column_does_not_change_how_the_rest_is_read(tmp_path, name):
    times = [0, 1, 2, 4, 8, 12, 16, 24, 36, 48, 60, 72] * 2
    tallies = [0] * 12 + [1] * 8 + [2] * 3 + [3]
    random.Random(5).shuffle(tallies)
    times.sort()
    rows = [
        [t, rnd(i), rnd(i + 100), rnd(i + 200), n] for i, (t, n) in enumerate(zip(times, tallies))
    ]
    s, got = roles(tmp_path, ["time_h", "sampleA", "sampleB", "sampleC", name], rows)
    assert got.x_ord == "time_h" and {"sampleA", "sampleB", "sampleC"} <= set(got.ys)


@pytest.mark.parametrize("name", ["position", "row", "位置"])
def test_a_bare_position_tested_in_random_order_stays_on_x(tmp_path, name):
    spots = [1, 2, 3, 4, 5, 6] * 6
    random.Random(11).shuffle(spots)
    s, got = roles(tmp_path, [name, "signal"], [[p, rnd(i)] for i, p in enumerate(spots)])
    assert s.attributes == [] and got.x_ord == name


@pytest.mark.parametrize("name", ["position_x", "pos_x", "Position Y", "位置X"])
def test_a_coordinate_with_no_group_to_compare_stays_on_x(tmp_path, name):
    """随机顺序测几个位置：没有文字分组可比时，坐标就是自变量。"""
    spots = [1, 2, 3, 4, 5, 6] * 6
    random.Random(11).shuffle(spots)
    s, got = roles(tmp_path, [name, "intensity"], [[p, rnd(i)] for i, p in enumerate(spots)])
    assert s.attributes == [] and got.x_ord == name


def test_picking_the_attribute_as_x_keeps_the_wide_series(tmp_path):
    """宽表第一列是孔位：默认不当横轴；点名选回来时，系列与没有这条规则时一样。"""
    spots = [1, 2, 3, 4, 5, 6] * 6
    random.Random(11).shuffle(spots)
    rows = [[p, *(rnd(i + 100 * k) for k in range(4))] for i, p in enumerate(spots)]
    series = ["sampleA", "sampleB", "sampleC", "sampleD"]
    s, got = roles(tmp_path, ["well", *series], rows)
    assert s.attributes == ["well"] and got.x_ord != "well"
    _s, picked = roles(tmp_path, ["well", *series], rows, x="well")
    _s, plain = roles(
        tmp_path, ["position", *series], rows, x="position"
    )  # 不受这条规则影响的同一张表
    assert picked.x_ord == "well" and picked.ys == plain.ys and len(picked.ys) > 1
