"""附着在观测上下的汇总行，名字看不出横轴的几组观测，与三层表头各画各的（ADR 0178 修订 2026-12-25 五）。

判据的主语：读进来的表（汇总行不是观测）与什么都没点时的首选图（不同的量不共用一根轴）。
"""

from __future__ import annotations

import pytest

from tavotto.engine import (
    ai_data_conventions as C,
    ai_data_figure as adf,
    ai_data_layout as layout,
    ai_data_recipe as R,
)

OBS = [("23", "26", "24"), ("22", "25", "28"), ("29", "22", "23"), ("25", "31", "21")]
STATS = [("Mean", "24.75", "26", "24"), ("SEM", "1.5", "1.8", "1.4"), ("n", "4", "4", "4")]


def read(tmp_path, lines, name="t.csv"):
    p = tmp_path / name
    p.write_text("\n".join(",".join(r) for r in lines) + "\n", encoding="utf-8")
    return p, adf.inspect_data_source(p, v2=True)


def first(values):
    entry = adf.TableEntry(values.path_name, values.sheet, False, values)
    got = R.default_candidates(
        adf.FolderProfile((entry,), (), False, None),
        table=values.path_name,
        sheet=values.sheet,
        confirmed=R.Confirmed(),
        values=values,
    )
    return got.items


HEAD = ("Statistic", "Sham", "MCAO", "Drug")
BODY = [("", *r) for r in OBS]


@pytest.mark.parametrize("top", [True, False])
def test_summary_rows_are_not_observations(tmp_path, top):
    p, s = read(tmp_path, [HEAD, *(STATS + BODY if top else BODY + STATS)])
    assert [r[1:] for r in s.rows] == [list(r) for r in OBS]
    assert [n for n, _line in s.stat_rows] == ["Mean", "SEM", "n"] and s.stat_column == 0
    if s.row_numbers:
        assert len(s.row_numbers) == len(s.rows)
    items = first(s)
    assert items[0].recipe.stack == ("Sham", "MCAO", "Drug")
    assert "drop_stat_rows(" in layout._call(s, p, "rt")


def test_prism_names_count_as_summary_rows(tmp_path):
    names = ["Number of values", "Mean", "Std. Deviation", "Std. Error of Mean", "Lower 95% CI"]
    _p, s = read(tmp_path, [HEAD, *BODY, *((n, "1", "2", "3") for n in names)])
    assert len(s.rows) == len(OBS) and [n for n, _ in s.stat_rows] == names


@pytest.mark.parametrize(
    "rows",
    [
        [("ALI", *OBS[0]), ("SEM", *OBS[1]), ("AMO", *OBS[2]), ("BAE", *OBS[3])],  # 物种缩写
        [*BODY[:2], ("Mean", "1", "2", "3"), *BODY[2:]],  # 夹在中间：两段观测
        [*BODY[:3], ("Mean", "1", "2", "3"), *BODY, ("Mean", "4", "5", "6")],  # 每段各一份
        [*BODY, ("SD", "1", "2", "3")],  # 只有离散度，没有均值
        [*BODY[:2], *STATS],  # 去掉之后剩不下几行
        [*BODY, ("Mean", "1", "2", "3"), ("Dose 5", "1", "2", "3")],  # 还写着别的
    ],
)
def test_without_full_evidence_every_row_is_kept(tmp_path, rows):
    _p, s = read(tmp_path, [HEAD, *rows])
    assert s.stat_column is None and s.stat_rows == () and len(s.rows) == len(rows)


def test_the_script_reads_the_same_rows(tmp_path):
    p, s = read(tmp_path, [HEAD, *STATS, *BODY])
    from tavotto.engine import ai_data_template as rt

    got: dict = {"rt": rt, "path": str(p)}
    exec(layout._call(s, p, "rt"), got)  # noqa: S102 - 自己生成的那一句
    header, rows = got["header"], got["rows"]
    assert list(header) == s.columns and [list(r) for r in rows] == s.rows


# --------------------------------------------------------------------------- 名字看不出横轴
def test_three_alike_columns_are_groups_not_a_curve(tmp_path):
    """维护者 2026-12-25 改判：三列以上、看不出横轴的，首选图按组比较。"""
    _p, s = read(tmp_path, [("Crtx", "Cb", "BS"), *OBS])
    assert first(s)[0].recipe.family == "comparison"


@pytest.mark.parametrize(
    ("head", "rows"),
    [
        (("Time", "A", "B"), OBS),  # 横轴的叫法
        (("Length (mm)", "Mass (g)", "Width (mm)"), OBS),  # 单位不同
        (("a", "b", "c"), sorted(OBS)),  # 第一列排好了序
        (("a", "b"), [r[:2] for r in OBS]),  # 两列：可能是散点关系
        (("a", "b", "c"), [(x, y, str(float(z) * 500)) for x, y, z in OBS]),  # 量级差得远
    ],
)
def test_other_wide_tables_are_left_alone(tmp_path, head, rows):
    _p, s = read(tmp_path, [head, *rows])
    assert R.named_groups(s) is None


def test_two_columns_of_one_quantity_need_a_control(tmp_path):
    unit = "Recoil velocity (µm/s)"
    assert C.quantity_pair((f"Control · {unit}", f"Ablated · {unit}"))
    assert not C.quantity_pair((f"Method A · {unit}", f"Method B · {unit}"))
    assert not C.quantity_pair(("Control · Time (s)", "Ablated · Time (s)"))


def test_different_outer_headings_do_not_share_an_axis():
    cols = [f"{q} · {t} · {c}" for q in ("accuracy", "rt") for t in ("color", "word") for c in "ab"]
    values = [[str(0.6 + ((i * 7 + j * 3) % 11) / 40) for j in range(8)] for i in range(9)]
    s = adf._summarize([cols, *values], path_name="t.csv", sha256="0", size=1, parse=adf.parse_cell)
    got = first(s)
    assert [c.recipe.stack for c in got[:2]] == [tuple(cols[:4]), tuple(cols[4:])]
    assert [c.quantity for c in got[:2]] == ["accuracy", "rt"]  # 界面靠它分开同名的两张
    assert all(
        set(c.recipe.stack) <= set(cols[:4]) or set(c.recipe.stack) <= set(cols[4:])
        for c in got
        if c.recipe.stack
    )
