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


@pytest.mark.parametrize("name", ["Siblings", "Prior admissions", "吸烟包年档"])
def test_a_per_record_tally_is_not_the_default_x(tmp_path, name):
    header, rows = records(name)
    s, got = roles(tmp_path, header, rows)
    assert s.attributes == [name]
    assert got.x_ord is None and name in got.options["x"]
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
