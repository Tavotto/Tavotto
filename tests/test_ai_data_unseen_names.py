"""没见过的公开表里常见的列名写法（ADR 0178 修订 2026-12-24「没见过的表」）：每条规则一个正例、一个反例。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_propose as propose,
    ai_data_recipe as recipe,
)


@pytest.fixture(autouse=True)
def _dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "config"))


def _write(tmp_path: Path, header: list[str], rows: list[list]) -> Path:
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    quoted = [f'"{h}"' for h in header]
    lines = [",".join(quoted)] + [",".join("" if v is None else str(v) for v in r) for r in rows]
    (root / "t.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


def _items(root: Path) -> list[dict]:
    out = propose.propose(
        root, project="t", folder="", table="t.csv", render="lazy", understand=False
    )
    return out.get("items") or []


def _top(root: Path) -> dict:
    item = _items(root)[0]
    return {**item["values"], "err": item.get("error_column")}


def _summary(root: Path) -> adf.DataSummary:
    return adf.inspect_data_source(root / "t.csv", v2=True)


# ---- 每两列一组 x / y


def test_pair_axis_names_only_count_inside_pairs():
    cols = ["A · Potential vs Ag/AgCl", "A · Current (mA)", "B · Potential vs Ag/AgCl"]
    assert conventions.named_pairs([*cols, "B · Current (mA)"]) == ("A", "B")
    assert conventions.pair_axis("strain") and conventions.pair_axis("化学位移 (ppm)")
    # 单独出现时「电位」「温度」常是测量值：不放进分层表头的横轴词
    assert conventions._AXIS_LEAF.match("Potential") is None


def test_repeated_axis_header_pairs_columns():
    cols = ["Chemical shift (ppm) (A)", "aged", "Chemical shift (ppm) (C)", "fresh"]
    assert conventions.named_pairs(cols) == ("aged", "fresh")
    assert recipe.stack_x_name(cols[0::2]) == "Chemical shift (ppm)"
    assert conventions.named_pairs(["Weight (A)", "aged", "Weight (C)", "fresh"]) is None


# ---- 仪器连续记录、横坐标取整


def _curve(noise: float):
    rows, k = [], 0
    for i in range(80):
        for _ in range(1 + (i * 7) % 5):
            k += 1
            rows.append((i / 10, i / 10 + noise * math.sin(k * 12.9898) * 3))
    return [r[0] for r in rows], [r[1] for r in rows]


def test_logged_curve_is_not_repeated_measurement():
    xs, ys = _curve(0.0)
    assert recipe.logged_x([()] * len(xs), xs, ys)


def test_scattered_repeats_stay_repeats():
    xs, ys = _curve(1.0)  # 横轴是站点均值、每站几次测量：纵轴不连续
    assert not recipe.logged_x([()] * len(xs), xs, ys)
    even = [i // 3 for i in range(300)]  # 每个横坐标三次重复：各处一样多
    assert not recipe.logged_x([()] * 300, even, [float(v) for v in even])


# ---- 汇总列与个体列


def test_mean_and_its_error_beat_derived_columns(tmp_path):
    header = ["深度/m", "标准差", "均值", "CV变异系数", "平均相对差分"]
    rows = [[i / 10, 1 + i % 3 / 10, 12 + i / 5 + i % 2, 20 + i % 4, i % 5 / 10] for i in range(24)]
    root = _write(tmp_path, header, rows)
    assert recipe.error_owners(_summary(root)) == {"标准差": "均值"}
    top = _top(root)
    assert top["y"] == ["均值"] and top["err"] == "标准差"


def test_two_mean_columns_are_not_guessed(tmp_path):
    header = ["深度/m", "标准差", "产量均值", "株高均值"]
    root = _write(tmp_path, header, [[i, 1, 12 + i % 5, 80 + i % 7] for i in range(24)])
    assert recipe._mean_with_error(_summary(root)) is None


def test_individuals_beside_their_average(tmp_path):
    header = ["time (min)"]
    for g in ("WT", "KO"):
        header += [f"ATP; average · {g} · mean", f"ATP; average · {g} · SEM"]
    for g in ("WT", "KO"):
        header += [f"ATP; individual data · {g} · n = {n}" for n in (1, 2, 3)]
    rows = [[t, 10 + t, 1, 8 + t, 1, 9 + t, 10 + t, 11 + t, 7 + t, 8 + t, 9 + t] for t in range(12)]
    x, members = recipe.replicate_columns(_summary(_write(tmp_path, header, rows)))
    assert x == "time (min)"
    assert [g for _c, g in members] == ["WT"] * 3 + ["KO"] * 3


def test_nth_subjects_need_consecutive_numbers():
    assert conventions.nth_subjects(["WT · n = 1", "WT · n = 2"]) is not None
    assert conventions.nth_subjects(["WT · n = 1", "WT · n = 3"]) is None
    assert conventions.nth_subjects(["WT · n = 12", "KO · n = 9"]) is None  # 样本量，不是第几个


# ---- 每行一项、几次重复横排


def test_repeated_header_names_are_replicates():
    cols = ["Day 0 (B)", "Day 0 (C)", "Day 2 (D)", "Day 2 (E)"]
    assert conventions.repeated_names(cols) == tuple(
        zip(cols, ["Day 0", "Day 0", "Day 2", "Day 2"])
    )
    assert conventions.repeated_names(["Day 0 (B)", "Day 2 (C)", "Day 0 (D)", "Day 2 (E)"]) is None
    assert conventions.repeated_names(["Day 0", "Day 0 (C)"]) is None


def test_row_groups_use_raw_repeats_not_the_average(tmp_path):
    header = ["protein", "n_1", "n_2", "n_3", "n_4", "Average", "SE"]
    rows = [[f"b{i}", 1 + i, 2 + i, 1.5 + i, 1.2 + i, 1.4 + i, 0.2] for i in range(5)]
    label, members = recipe.row_groups_columns(_summary(_write(tmp_path, header, rows)))
    assert label == "protein" and [c for c, _g in members] == ["n_1", "n_2", "n_3", "n_4"]


# ---- 分组与列角色


def test_coded_group_named_in_the_header(tmp_path):
    header = ["Subject", "Group (0:placebo 1:L-Dopa)", "Yes trials", "Missed trials"]
    rows = [[i + 1, i % 2, 5 + i % 9, i % 7 + (i % 2) * 3] for i in range(40)]
    root = _write(tmp_path, header, rows)
    assert recipe.coded_group(_summary(root)) == header[1]
    top = _top(root)
    assert top["family"] == "comparison" and top["x"] == header[1]


def test_codes_must_be_spelled_out_and_cover_the_values(tmp_path):
    assert conventions.coded_levels("Group (0:placebo 1:L-Dopa)") == {0, 1}
    assert conventions.coded_levels("ratio 1:2") == frozenset()
    header = ["Group (0:placebo 1:drug)", "score"]
    root = _write(tmp_path, header, [[i % 3, i % 7] for i in range(30)])
    assert recipe.coded_group(_summary(root)) is None


def test_blank_first_column_does_not_hide_the_groups(tmp_path):
    rows = [[None, 350 + i * 37 % 101, 100 + i * 53 % 97, 420 + i * 71 % 103] for i in range(12)]
    s = _summary(_write(tmp_path, ["col1", "Mock 3h", "SNP", "CPTIO"], rows))
    assert recipe.named_groups(s) == ("Mock 3h", "SNP", "CPTIO")


def test_longitude_latitude_is_a_map_not_a_fit(tmp_path):
    rows = [[110 + i * 7 % 50 / 10, 20 + i * 3 % 40 / 10, "ab"[i % 2]] for i in range(60)]
    root = _write(tmp_path, ["经度 Longitude", "纬度 Latitude", "species"], rows)
    marks = [m["mark"] for m in _top(root)["layers"]]
    assert marks == ["points"]
    assert not conventions.map_points("Longitude", "Length")


def test_counts_of_something_are_not_drawn_first(tmp_path):
    header = ["Species", "velocity (m/s)", "# of beats"]
    rows = [["murre" if i % 2 else "puffin", 8 + i % 5 / 3, 9 + i % 4] for i in range(40)]
    assert _top(_write(tmp_path, header, rows))["y"] == ["velocity (m/s)"]
    assert not conventions.count_of("number")


def test_numbered_object_column_is_an_id():
    assert adf._id_name("Tree No.") and adf._id_name("Plot No.")
    assert not adf._id_name("yes no")
