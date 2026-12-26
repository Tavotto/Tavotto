"""每行是一个有名字的对象（物种、变量、盐）的表：首选图按名字比较，不拿另一列测量值当横轴（ADR 0178 修订 2026-12-24）。"""

from __future__ import annotations

import random

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R
from tests.test_ai_data_first_choice import _items, _proposed_items

SALTS = ["Na2SO4", "MgSO4", "MgCl2", "CaCl2", "NaCl", "LiCl", "KCl", "K2SO4", "ZnCl2", "CuSO4"]
SPECIES = ["maple", "oak", "pine", "birch", "elm", "ash", "beech", "larch", "yew", "fir"]


def _mess(k, lo, hi, seed=5):
    rng = random.Random(seed)
    return [round(rng.uniform(lo, hi), 3) for _ in range(k)]


def _top(items):
    v = items[0]["values"]
    return items[0]["title_code"], v.get("x"), v.get("y")


# --------------------------------------------------------------------------- error bar
@pytest.mark.parametrize("name", ["error bar", "Error bars", "errorbar", "err_bar"])
def test_error_bar_is_an_error_column(name):
    assert adf.error_kind(f"Rejection · {name}", ["Salt", "Rejection · R average"]) == "unknown"
    assert adf.error_kind(f"yield {name}", ["yield"]) == "unknown"


@pytest.mark.parametrize("name", ["bar", "pressure bar", "terror bar", "errand bar"])
def test_other_bars_are_not_errors(name):
    assert adf.error_kind(name, ["Salt", "pressure"]) is None


def test_the_error_bar_column_is_drawn_as_error_bars(tmp_path):
    rows = [[s, a, e] for s, a, e in zip(SALTS, _mess(10, 20, 99), _mess(10, 0.4, 3, 6))]
    items = _items(tmp_path, ["Salts", "Rejection average", "Rejection error bar"], rows)
    assert _top(items) == ("points_err", "Salts", ["Rejection average"])
    assert "Rejection error bar" in str(items[0])


# --------------------------------------------------------------------------- 名字当类别轴
def _coef(names=SPECIES, seed=5):
    n = len(names)
    cols = zip(names, _mess(n, -1, 1, seed), _mess(n, -3, 3, seed + 1), _mess(n, 0, 1, seed + 2))
    return [list(r) for r in cols]


def test_named_rows_are_ranked_by_the_first_result_not_by_the_p_value(tmp_path):
    items = _items(tmp_path, ["term", "coef", "tval", "pval"], _coef())
    assert _top(items) == ("ranking_points", "term", ["coef"])
    codes = [i["title_code"] for i in items]
    assert not any(c.startswith("line") for c in codes) and any("scatter" in c for c in codes)


def test_a_column_with_its_own_error_is_the_result(tmp_path):
    names = [f"{a}{b}" for a in SPECIES for b in ("ella", "ossa", "ina", "ula")]
    n = len(names)
    cols = [_mess(n, 3, 40, 1), _mess(n, 5, 9, 2), _mess(n, 0.1, 0.4, 3), _mess(n, 90, 400, 4)]
    rows = [list(r) for r in zip(names, *cols)]
    items = _items(tmp_path, ["species", "leaf number", "height", "height sd", "mass"], rows)
    assert _top(items) == ("ranking_dots", "species", ["height"])


def test_columns_named_by_two_factors_are_compared_as_groups(tmp_path):
    head = ["state", "Urban.M", "Urban.F", "Rural.M", "Rural.F"]
    rows = [[s, *v] for s, v in zip(SPECIES, zip(*(_mess(10, 2, 9, k) for k in range(4))))]
    items = _items(tmp_path, head, rows)
    assert items[0]["title_code"] == "points_mean" and items[0]["values"]["y"] == head[1:]


@pytest.mark.parametrize(
    ("head", "why"),
    [
        (["state", "Urban", "Rural"], "数值相近，说不准是两组还是两个量"),
        (["gene", "WT_1", "WT_2", "WT_3"], "同一个量的重复，不能只拿第一列排序"),
        (["sample", "mg", "ca"], "样品编号：看两个量的关系是合理的"),
        (["note", "time", "signal"], "横轴叫时间"),
    ],
)
def test_without_evidence_the_choice_stays(tmp_path, head, why):
    cols = [_mess(10, 2, 9, k) for k in range(len(head) - 1)]
    rows = [[s, *v] for s, v in zip(SPECIES, zip(*cols))]
    code, x, _y = _top(_items(tmp_path, head, rows))
    assert not code.startswith("ranking") and x != head[0] and code != "points_mean", why


def test_a_sorted_axis_with_unique_notes_keeps_its_line(tmp_path):
    rows = [[k * 2.5, y, n] for k, (y, n) in enumerate(zip(_mess(10, 1, 900), SPECIES))]
    assert _top(_items(tmp_path, ["depth", "count", "remark"], rows))[1] == "depth"


def test_a_column_named_by_the_user_is_kept(tmp_path):
    head = ["term", "coef", "tval", "pval"]
    assert _top(_items(tmp_path, head, _coef(), hint="plot pval against coef"))[1] == "coef"


# --------------------------------------------------------------------------- 名字只是编号
def test_many_coded_names_show_the_distribution_first(tmp_path):
    rng = random.Random(9)
    codes = rng.sample(range(100, 999), 40)
    rows = [[f"T{c}", v] for c, v in zip(codes, _mess(40, 200, 600))]
    items = _items(tmp_path, ["tree", "density"], rows)
    assert items[0]["title_code"] == "hist" and "ranking_dots" in [i["title_code"] for i in items]


@pytest.mark.parametrize(
    ("name", "cells", "coded"),
    [
        ("tree", ["5-3-22", "5-3-24", "5-16-26"], True),
        ("Subject ID", ["anna", "bob", "cleo"], True),
        ("Sample Label", ["anna", "bob", "cleo"], True),
        ("gene", ["TP53", "CDK4", "MYC", "KRAS"], False),
        ("salt", SALTS, False),
        ("species", SPECIES, False),
    ],
)
def test_what_counts_as_a_code(name, cells, coded):
    assert R.coded_names(name, cells) is coded


def test_enrichment_is_the_quantity_not_the_reference_count_or_fdr(tmp_path):
    rows = [[term, 20 + i, "+", 3.5 - i / 4, 0.003 * i] for i, term in enumerate(SPECIES)]
    head = ["Term", "Reference count", "Direction", "Fold enrichment", "FDR"]
    items = _items(tmp_path, head, rows)
    assert _top(items) == ("ranking_points", "Term", ["Fold enrichment"])
    assert all(item["values"]["y"] == ["Fold enrichment"] for item in items)
    explicit = _items(tmp_path, head, rows, hint="plot FDR against Reference count")
    assert _top(explicit)[1:] == ("Reference count", ["FDR"])


def test_different_indices_do_not_share_a_color_scale_or_imply_a_fit(tmp_path):
    head = ["Sample ID", "Chao1", "Shannon", "Simpson", "InvSimpson"]
    rows = []
    for i in range(45):
        fraction = 0.1 + (i * 3 % 47) / 55
        rows.append([f"A{i * 7 % 61}", 70 + i * 9 % 61, 2.1 + i / 90, fraction, 1 / fraction])
    items = _items(tmp_path, head, rows)
    assert items[0]["values"]["family"] == "distribution"
    assert all(item["values"]["y"] == ["Chao1"] for item in items)
    assert all(item["values"]["x"] in (None, head[0]) for item in items)
    assert "ranking_dots" in [item["title_code"] for item in items]

    # 数值差异本身不作判据。同一组数换成多个样本，或用户明说要热图，都仍可选。
    generic = _items(tmp_path, ["Sample ID", "X1", "X2", "X3", "X4"], rows)
    assert "heatmap" in [item["title_code"] for item in generic]
    assert _top(_items(tmp_path, head, rows, hint="heatmap")) == ("heatmap", head[0], head[1:])
    again = _proposed_items(tmp_path, answers={"x": head[0], "y": head[1:], "group": "none"})
    assert _top(again)[1:] == (head[0], ["Chao1"])
    assert _top(again[-1:]) == ("heatmap", head[0], head[1:])
    explicit = _items(tmp_path, head, rows, hint="plot Simpson against Chao1")
    assert _top(explicit)[1:] == ("Chao1", ["Simpson"])


def test_diversity_estimators_show_every_sample_before_a_shortlist(tmp_path):
    head = ["Sample ID", "Chao1", "Shannon", "Simpson"]
    rows = [[f"A{i * 7 % 61}", 70 + i * 9 % 61, 2.1 + i / 90, i / 52] for i in range(45)]
    top = _items(tmp_path, head, rows)[0]
    assert top["values"]["family"] == "distribution"
    assert top["values"]["y"] == ["Chao1"]
    assert top["facts"]["drawn"] == len(rows)


@pytest.mark.parametrize(
    "labels,entries",
    [
        (["Name", "Fold enrichment", "FDR"], [[s, 2 + i, 2.3] for i, s in enumerate(SPECIES)]),
        (["Name", "Fold enrichment", "FDR"], [["same", 2 + i, 0.1] for i in range(6)]),
        (
            ["Name", "Fold enrichment", "Fold_enrichment", "FDR"],
            [[s, 3, 2 + i, 0.2] for i, s in enumerate(SPECIES)],
        ),
        (["Sample", "Chao1", "Time"], [[f"Z{i}", v, i] for i, v in enumerate(_mess(9, 1, 9))]),
        (["Sample", "Height", "Weight"], [[f"Z{i}", v, i] for i, v in enumerate(_mess(9, 1, 9))]),
    ],
)
def test_no_summary_preference_for_ambiguous_results(tmp_path, labels, entries):
    _items(tmp_path, labels, entries)
    s = adf.inspect_data_source(tmp_path / "t.csv", v2=True)
    assert R._reported_quantity(s) is None
