"""没有名字证据、但数据本身说得清的几种表（ADR 0178 修订 2026-12-25）：各列互不相关的宽表按「每列是一组」画，「组别」1 / 2 / 3 当分组，
火山图认得更多列名写法。每条都带反例。"""

from __future__ import annotations

import random

import pytest

from tavotto.engine import (
    ai_data_conventions as conventions,
    ai_data_figure as adf,
    ai_data_recipe as R,
    ai_data_special as special,
)


def summary(tmp_path, header, rows):
    p = tmp_path / "t.csv"
    p.write_text("\n".join(",".join(map(str, r)) for r in (header, *rows)) + "\n", encoding="utf-8")
    return adf.inspect_data_source(p, v2=True)


def independent(n=20, k=3, seed=4):
    rng = random.Random(seed)
    return [[round(rng.gauss(10 + j, 2), 3) for j in range(k)] for _ in range(n)]


def test_unrelated_columns_with_telling_names_are_groups(tmp_path):
    s = summary(tmp_path, ["NP", "Stroma", "Marrow"], independent())
    assert R.named_groups(s) == ("NP", "Stroma", "Marrow")


@pytest.mark.parametrize("header", [["A", "B", "C"], ["rep1", "rep2", "rep3"]])
def test_names_that_say_nothing_stay_an_alternative(tmp_path, header):
    assert R.named_groups(summary(tmp_path, header, independent())) is None


def test_related_columns_are_measurements_of_one_object(tmp_path):
    rng = random.Random(1)
    rows = []
    for _ in range(30):
        base = rng.gauss(60, 12)
        rows.append([round(base + rng.gauss(0, 5), 2) for _ in range(3)])
    s = summary(tmp_path, ["rating", "complaints", "learning"], rows)
    assert R.groups_reading(s) and R.named_groups(s) is None


def test_two_unrelated_columns_stay_an_alternative(tmp_path):
    assert R.named_groups(summary(tmp_path, ["Stroma", "Marrow"], independent(k=2))) is None


CODED = [[g, round(5 + g + i * 0.37 % 1, 2)] for g in (1, 2, 3) for i in range(6)]


@pytest.mark.parametrize("name", ["组别", "Group", "Treatment group"])
def test_codes_under_a_group_heading_are_groups(tmp_path, name):
    assert R.coded_group(summary(tmp_path, [name, "price"], CODED)) == name


def test_codes_are_not_groups_without_the_heading_or_the_run_of_codes(tmp_path):
    assert R.coded_group(summary(tmp_path, ["score", "price"], CODED)) is None
    gaps = [[{1: 1, 2: 5, 3: 9}[g], v] for g, v in CODED]
    assert R.coded_group(summary(tmp_path, ["Group", "price"], gaps)) is None


def test_a_text_group_column_wins_over_its_codes(tmp_path):
    rows = [[g, "young" if g == 1 else "old", v] for g, v in CODED if g < 3]
    assert R.coded_group(summary(tmp_path, ["group", "age_class", "slope"], rows)) is None


def test_group_heading_is_the_whole_name():
    assert not conventions.group_heading("Group size") and not conventions.group_heading("组数")


def test_more_ways_to_write_the_volcano_columns():
    assert special._LOG_FC.match("Log2(Fold-change) treated vs control")
    assert special._LOG_P.search("-Log10 (Student's T-test p-value) treated vs control")
    assert not special._LOG_P.search("log10 (cells per ml)")
    assert not special._LOG_P.search("Log10 (protein)")
