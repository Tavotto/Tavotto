# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""XLSX 列名行后紧跟一行单位（ADR 0178 修订 2026-12-11）：切掉、记下每列的单位，轴标题补单位，「几列能不能同轴」也看它。

判据的主语：**读出来的那张表**（父进程与生成的脚本必须是同一张）与**写进文件的那张图**。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as R, ai_data_template as tpl
from tests.test_ai_data_profile import make_xlsx
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_template import needs_worker, probe

NAMES = ["Time", "Sample A", "Sample B", "Sample C"]
UNITS = ["min", "a.u.", "a.u.", "a.u."]
DATA = [[k * 3, 0.1 + k * 0.07, 0.1 + k * 0.11, 0.1 + k * 0.15] for k in range(8)]
TITLE = ["Plate reader export 2026-12-11", None, None, None]


def book(tmp_path, *lead, data=DATA, name="t.xlsx"):
    return make_xlsx(tmp_path / name, {"Raw": [*lead, *data]})


def read(path, **kw):
    return adf.inspect_data_source(path, "Raw", v2=True, **kw)


@pytest.mark.parametrize("lead", [(), (TITLE,), (TITLE, [None] * 4)], ids=["plain", "title", "gap"])
def test_the_units_row_is_not_data_and_the_script_reads_the_same_table(tmp_path, monkeypatch, lead):
    path = book(tmp_path, *lead, NAMES, UNITS)
    s = read(path)
    assert s.columns == NAMES and s.units_row and len(s.rows) == len(DATA)
    assert s.layout == "wide" and {c.kind for c in s.per_column.values()} == {"numeric"}
    assert s.col_units == dict(zip(NAMES, UNITS))
    assert s.row_numbers[0] == len(lead) + 3  # 人看到的行号：单位行也占一行
    # 出图 / 提交拿 `header_line` 当 `header_row` 重读：同一张表
    again = read(path, header_row=s.header_line)
    assert (again.rows, again.col_units, again.header_row) == (s.rows, s.col_units, s.header_row)
    header, rows = runtime(tmp_path, monkeypatch).read_xlsx(path, "Raw", s.header_row, True)
    assert header == s.columns and rows == [list(r) for r in s.rows]


@pytest.mark.parametrize(
    "lead",
    [
        (NAMES,),  # 没有单位行
        (NAMES, ["min", "a.u.", "a.u.", "n.d."]),  # 有一格不是单位
        (NAMES, ["(a)", "(b)", "(c)", "(d)"]),  # 括号包着的：可能是列名，不猜
    ],
    ids=["none", "not-a-unit", "bracketed"],
)
def test_anything_else_below_the_names_stays_data(tmp_path, lead):
    s = read(book(tmp_path, *lead))
    assert not s.units_row and not s.col_units and len(s.rows) == len(DATA) + len(lead) - 1


def test_a_units_like_row_without_numbers_below_it_is_kept(tmp_path):
    """全是文字的表里恰好一行都是单位写法：下面没有数，说不准，不丢行。"""
    s = read(book(tmp_path, ["kind", "unit"], ["g", "mm"], data=[["s", "h"], ["min", "K"]]))
    assert not s.units_row and len(s.rows) == 3


def test_a_data_row_that_only_looks_like_a_unit_is_kept(tmp_path):
    """性别 M、数值缺失的一行：`M` 也是摩尔浓度的写法，但它落在文字列上——是观测，不许丢。"""
    s = read(book(tmp_path, ["sex", "mass"], ["M", None], data=[["F", 3.2], ["M", 4.1]]))
    assert not s.units_row and len(s.rows) == 3


@pytest.mark.parametrize(
    ("cell", "ok"),
    [
        *((u, True) for u in ("kN", "mg/mL", "µM", "cm⁻¹", "cm-1", "1/cm", "W m-2", "mol·L-1")),
        *((u, True) for u in ("°C", "Ω", "a.u.", "%")),
        *((u, False) for u in ("control", "n.d.", "1", "", "12 h later", "WT", "s1x")),
    ],
)
def test_what_counts_as_a_unit(cell, ok):
    assert adf._unit_cell(cell) is ok


def test_v1_keeps_the_row(tmp_path):
    s = adf.inspect_data_source(book(tmp_path, NAMES, UNITS), "Raw")
    assert not s.units_row and len(s.rows) == len(DATA) + 1


def test_columns_with_different_units_do_not_share_an_axis(tmp_path):
    s = read(book(tmp_path, ["Time", "Mass", "Length", "Width"], ["h", "g", "mm", "mm"]))
    assert R.multi_y_ok(s, ["Length", "Width"]) and not R.multi_y_ok(s, ["Mass", "Length"])
    assert R.stack_ok(s, ["Length", "Width"]) and not R.stack_ok(s, ["Mass", "Length"])


@pytest.mark.parametrize(
    "below", ["g", None, "mm"]
)  # 单位行里重复写、空着、与列名矛盾：都以列名的 g 为准
def test_a_unit_in_brackets_still_counts_when_sharing_an_axis(tmp_path, below):
    s = read(book(tmp_path, ["Time", "Mass (g)", "Length", "Load [g]"], ["s", below, "mm", "g"]))
    for ok in (R.multi_y_ok, R.stack_ok):
        assert not ok(s, ["Mass (g)", "Length"]) and ok(s, ["Mass (g)", "Load [g]"])
    assert adf.axis_label("Mass (g)", s) == "Mass (g)"  # 标题不重复补单位


def test_brackets_that_are_not_a_unit_fall_back_to_the_units_row(tmp_path):
    s = read(book(tmp_path, ["Time", "Mass (sample 1)", "Length", "Width"], ["s", "g", "mm", "mm"]))
    assert adf.column_unit("Mass (sample 1)", s) == "g"
    assert not R.multi_y_ok(s, ["Mass (sample 1)", "Length"])


def test_only_the_last_brackets_hold_the_unit(tmp_path):
    s = read(book(tmp_path, ["Time", "Mass (dry) (g)", "Length", "Width"], ["s", None, "mm", "mm"]))
    assert adf.column_unit("Mass (dry) (g)", s) == "g"


def test_the_column_name_wins_over_the_units_row(tmp_path):
    s = read(book(tmp_path, ["time_h", "Load [N]", "Gap", "Note"], ["min", "kN", "µm", None]))
    assert [adf.axis_label(c, s) for c in s.columns] == ["time (h)", "Load [N]", "Gap (µm)", "Note"]


def test_text_tables_carry_the_same_units(tmp_path):
    path = tmp_path / "t.csv"
    rows = [NAMES, UNITS, *DATA]
    path.write_text("\n".join(",".join(map(str, r)) for r in rows) + "\n", encoding="utf-8")
    s = adf.read_text_table(path).summary
    assert s.units_row and s.col_units == read(book(tmp_path, NAMES, UNITS)).col_units


def test_other_scripts_do_not_mention_the_units_row(tmp_path):
    book(tmp_path, NAMES, name="plain.xlsx")
    (entry,) = adf.profile_folder(tmp_path).tables
    assert tpl._xlsx_reader_expr(entry, "DATA", "SHEET") == "read_xlsx(DATA, SHEET)"


def test_title_names_units_sheet_is_drawn_and_committed(project):
    """整条链：第一张候选三条线、轴标题带单位；提交后写进项目的脚本真跑，数据逐项核过。"""
    _m, client, figs, _state = project
    (figs / "data").mkdir()
    book(figs / "data", TITLE, NAMES, UNITS)
    resp = propose(client, render="lazy", understand=False).get_json()
    assert resp["kind"] == "candidates", resp
    item = next(i for i in resp["items"] if i["recommended"])
    assert item["values"]["x"] == "Time" and list(item["values"]["y"]) == NAMES[1:]
    assert client.get(item["thumbnail_url"]).status_code == 200
    done = commit(client, resp["session"], item["id"])
    assert done.status_code == 200, done.get_json()
    (script,) = (figs / "data" / "tavotto_figures").glob("*_figure*.py")
    text = script.read_text(encoding="utf-8")
    assert "read_xlsx(DATA, SHEET, 2, True)" in text
    # 只有共同单位、没有共同量名：轴标题留空（#2944，不再写成只有单位的 `(a.u.)`），单位留在图例里不丢
    assert "'Time (min)'" in text and "YLABEL = ''" in text and "YLABEL = '(a.u.)'" not in text
    assert f"YLABELS = {[f'{n} (a.u.)' for n in NAMES[1:]]!r}" in text


def test_shared_unit_without_shared_name_leaves_the_axis_title_empty(tmp_path):
    """#2944：轴标题不能只写一个单位——单位行里共同的 a.u. 仍判得出能同轴，但标题留空；有共同量名才「量名 (单位)」。"""
    s = read(book(tmp_path, NAMES, UNITS))
    ys = NAMES[1:]
    assert adf.shared_row_unit(ys, s) == "a.u."  # 单位仍用来判能否同轴（#2766）
    assert tpl._shared_label(ys, s) == ""
    named = ["temperature_K", "carbon_temperature_K", "titanium_temperature_K"]
    assert tpl._shared_label(named, s) == "temperature (K)"
    assert tpl._composition_label(["A (%)", "B (%)", "C (%)"], s) == ""


def _rendered(tmp_path, names, units, family, mark, y, **kw):
    book(
        tmp_path,
        names,
        units,
        data=[[f"S{k}", 40 + k, 35 - k, 25] for k in range(6)],
    )
    (entry,) = adf.profile_folder(tmp_path).tables
    recipe = R.FigureRecipe.from_dict(
        {
            "table": entry.path,
            "sheet": entry.sheet,
            "family": family,
            "layers": [{"mark": mark}],
            "y": y,
            "x": names[0],
            "why": "说明",
            **kw,
        }
    )
    return tpl.render_recipe_script(entry, recipe, data_rel=entry.path, stem="fig")


def _script(*args, **kwargs):
    return _rendered(*args, **kwargs).script


PHASES_NAMES = ["sample", "anatase", "rutile", "brookite"]


def test_composition_legend_keeps_the_unit_when_the_title_is_empty(tmp_path):
    """#2944 Codex P2：单位只写在单位行里、轴标题留空 → 图例带单位（`anatase (%)`）；轴标题有量名时图例不重复单位。"""
    text = _script(
        tmp_path,
        PHASES_NAMES,
        [None, "%", "%", "%"],
        "composition",
        "stacked_bar",
        PHASES_NAMES[1:],
    )
    assert "YLABEL = ''" in text
    assert "PART_NAMES = ['anatase (%)', 'rutile (%)', 'brookite (%)']" in text
    assert "enumerate(PART_NAMES)" in text
    named = ["anatase_mass_g", "rutile_mass_g", "brookite_mass_g"]
    sub = tmp_path / "named"
    sub.mkdir()
    text = _script(
        sub, ["sample", *named], [None, "g", "g", "g"], "composition", "stacked_bar", named
    )
    assert "YLABEL = 'mass (g)'" in text and "PART_NAMES" not in text


def test_comparison_legend_keeps_the_unit_when_the_title_is_empty(tmp_path):
    text = _script(
        tmp_path, PHASES_NAMES, [None, "%", "%", "%"], "comparison", "points", PHASES_NAMES[1:]
    )
    assert "YLABEL = ''" in text
    assert "YS_NAMES = ['anatase (%)', 'rutile (%)', 'brookite (%)']" in text
    named = ["anatase_mass_g", "rutile_mass_g", "brookite_mass_g"]
    sub = tmp_path / "named"
    sub.mkdir()
    text = _script(sub, ["sample", *named], [None, "g", "g", "g"], "comparison", "points", named)
    assert "YLABEL = 'mass (g)'" in text and "YS_NAMES" not in text


@needs_worker
def test_comparison_units_and_marker_keys_reach_the_rendered_legend(tmp_path):
    # 直接核对落图的三个图例项，防止名称与标记配对时少一项、串色或丢失单位。
    rendered = _rendered(
        tmp_path, PHASES_NAMES, [None, "%", "%", "%"], "comparison", "points", PHASES_NAMES[1:]
    )
    actual = probe(
        tmp_path,
        rendered,
        """
from matplotlib.colors import to_rgba
ax = fig.axes[0]
legend = ax.get_legend()
handles = legend.legend_handles
points = [c for c in ax.collections if c.get_label().startswith("points")]
result = dict(
    labels=[t.get_text() for t in legend.get_texts()],
    marks=[h.get_marker() for h in handles],
    hollow=[h.get_markerfacecolor() == "none" for h in handles],
    colors=[to_rgba(h.get_color()) for h in handles],
    plotted=[list((c.get_facecolor() if len(c.get_facecolor()) else c.get_edgecolor())[0]) for c in points],
)
""",
    )
    assert actual["labels"] == ["anatase (%)", "rutile (%)", "brookite (%)"]
    assert actual["marks"] == ["o", "o", "s"]
    assert actual["hollow"] == [False, True, True]
    assert actual["colors"] == actual["plotted"]
