"""平面分布图（`relationship` 一族的 `field_map` 画法，ADR 0178 修订 2026-12-11）。

判据的主语：
* 「画的就是这份数据」量的是**真 safe worker 里跑出来的 manifest 数据指纹**，与父进程用同一批函数算出的期望值逐项相等
  （完整网格 = pcolormesh 的 `array`；错位 / 缺格 = scatter 的 `offsets` + `array`）；
* 规则识别量的是 `default_candidates` 的**结果码**，既有正例也有一串反例（身高—体重、浓度—吸光度、时间序列、长宽表、轨迹、误差列、拟合列、重复位置）；
* 答案链量的是 `suggested_answers` / `merge_suggested` / `confirmed_from` / 候选字典里的 `color`。
全部合成数据（规则网格 / 六角错位晶格 / 缺格网格），写在 tmp_path，不碰任何真实文件。
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import replace
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_template as T,
)
from test_ai_data_template import WORKER_PY, needs_worker, run_in_worker


# --------------------------------------------------------------------------- 合成数据
def surface(x: float, y: float) -> float:
    return 40 + 1.2 * math.sin(x / 9) * math.cos(y / 7) + 0.5 * math.sin(x / 3.1 + y / 2.3)


def regular(n=14, a=3.0):
    return [(i * a, j * a) for j in range(n) for i in range(n)]


def staggered(nx=16, ny=10, a=3.6):
    return [(i * a + (a / 2 if j % 2 else 0), j * a * 0.866) for j in range(ny) for i in range(nx)]


def gappy(n=14, a=3.0, seed=3):
    r = random.Random(seed)
    return [p for p in regular(n, a) if r.random() > 0.08]


def write_field(path: Path, pts, names=("x_A", "y_A", "h_A", "h_rel_mean_A", "n_atoms")):
    mean = sum(surface(x, y) for x, y in pts) / len(pts)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(names)
        for x, y in pts:
            h = surface(x, y)
            w.writerow(
                [
                    round(x, 4),
                    round(y, 4),
                    round(h, 4),
                    round(h - mean, 4),
                    1 + int(abs(h * 10)) % 3,
                ]
            )


def write_rows(path: Path, header, rows):
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("field")
    write_field(d / "regular.csv", regular())
    write_field(d / "hex.csv", staggered())
    write_field(d / "holes.csv", gappy())
    r = random.Random(1)
    n = 60
    write_rows(
        d / "height.csv",
        ["height_cm", "weight_kg", "age_y"],
        [
            [round(160 + r.random() * 30, 1), round(55 + r.random() * 35, 1), 20 + i % 40]
            for i in range(n)
        ],
    )
    write_rows(
        d / "calib.csv",
        ["conc_mM", "absorbance", "temp_C"],
        [
            [
                round(i * 0.1, 2),
                round(0.05 + 0.8 * i * 0.1 + r.random() * 0.02, 3),
                round(25 + r.random() * 0.5, 2),
            ]
            for i in range(n)
        ],
    )
    write_rows(
        d / "ts.csv",
        ["time_s", "signal", "temp_C"],
        [
            [i, round(math.sin(i / 5) + r.random() * 0.1, 3), round(20 + i * 0.01, 3)]
            for i in range(n)
        ],
    )
    write_rows(
        d / "shape.csv",
        ["length_mm", "width_mm", "mass_g"],
        [
            [round(10 + r.random() * 5, 2), round(4 + r.random() * 2, 2), round(1 + r.random(), 3)]
            for _ in range(n)
        ],
    )
    write_rows(
        d / "xyerr.csv",
        ["x", "y", "yerr"],
        [[i, round(i * 2 + r.random(), 3), round(r.random() * 0.2, 3)] for i in range(n)],
    )
    write_rows(
        d / "xyfit.csv",
        ["x", "y", "y_fit"],
        [[i, round(i * 2 + r.random(), 3), i * 2.0] for i in range(n)],
    )
    write_rows(
        d / "traj.csv",
        ["x_nm", "y_nm", "t_s"],
        [
            [
                round(math.cos(i / 9) * 10 + r.random(), 3),
                round(math.sin(i / 9) * 10 + r.random(), 3),
                i,
            ]
            for i in range(n)
        ],
    )
    write_rows(
        d / "xy2.csv",
        ["x", "y"],
        [[round(r.random() * 9, 2), round(r.random() * 9, 2)] for _ in range(n)],
    )
    # 每个位置重复测了好几次：不是铺满平面的场
    write_rows(
        d / "rep.csv",
        ["x_A", "y_A", "h_A"],
        [[i % 6 * 3, (i // 6 % 6) * 3, round(r.random(), 3)] for i in range(n * 3)],
    )
    # 只有一对坐标和一个数：没有第三个量可着色
    write_rows(
        d / "two.csv", ["x_A", "y_A"], [[i * 3, j * 3] for j in range(10) for i in range(12)]
    )
    write_rows(
        d / "lonlat.csv",
        ["lon", "lat", "temp_C"],
        [
            [100 + i * 0.5, 30 + j * 0.5, round(15 + i * 0.2 - j * 0.1, 2)]
            for j in range(8)
            for i in range(9)
        ],
    )
    return d


@pytest.fixture(scope="module")
def profile(folder) -> adf.FolderProfile:
    return adf.profile_folder(folder)


def codes_of(folder, profile, name, picks=None) -> list[str]:
    values = adf.inspect_data_source(folder / name, None)
    res = R.default_candidates(
        profile, table=name, confirmed=R.Confirmed(), values=values, picks=picks
    )
    return [c.code for c in res.items] if hasattr(res, "items") else [type(res).__name__]


def field_recipe(table, color="h_rel_mean_A", x="x_A", y="y_A") -> R.FigureRecipe:
    return R.FigureRecipe.from_dict(
        {
            "table": table,
            "family": "relationship",
            "layers": [{"mark": "field_map"}],
            "x": x,
            "y": [y],
            "color": color,
            "why": "x",
        }
    )


# --------------------------------------------------------------------------- 配方
def test_color_is_optional_and_does_not_change_old_recipes():
    old = {
        "table": "t.csv",
        "family": "relationship",
        "layers": [{"mark": "points"}],
        "x": "a",
        "y": ["b"],
        "why": "x",
    }
    assert "color" not in R.FigureRecipe.from_dict(old).to_dict()
    assert R.FigureRecipe.from_dict({**old, "color": "c"}).to_dict()["color"] == "c"


@pytest.mark.parametrize("name", ["regular", "hex", "holes"])
def test_a_field_recipe_validates_on_every_lattice(folder, profile, name):
    values = adf.inspect_data_source(folder / f"{name}.csv", None)
    assert (
        R.validate_recipe(
            profile, field_recipe(f"{name}.csv"), confirmed=R.Confirmed(), values=values
        )
        == []
    )


def test_a_color_outside_a_field_map_is_rejected_and_roles_must_be_distinct(folder, profile):
    values = adf.inspect_data_source(folder / "hex.csv", None)
    plain = R.FigureRecipe.from_dict(
        {
            "table": "hex.csv",
            "family": "relationship",
            "layers": [{"mark": "points"}],
            "x": "x_A",
            "y": ["y_A"],
            "color": "h_A",
            "why": "x",
        }
    )
    assert R.validate_recipe(profile, plain, confirmed=R.Confirmed(), values=values)
    same = field_recipe("hex.csv", color="x_A")
    assert R.validate_recipe(profile, same, confirmed=R.Confirmed(), values=values)
    text = field_recipe("hex.csv", color="n_atoms", x="x_A", y="x_A")
    assert R.validate_recipe(profile, text, confirmed=R.Confirmed(), values=values)


def test_repeated_positions_are_not_planar(folder, profile):
    values = adf.inspect_data_source(folder / "rep.csv", None)
    problems = R.validate_recipe(
        profile, field_recipe("rep.csv", color="h_A"), confirmed=R.Confirmed(), values=values
    )
    assert "field_not_planar" in [p.code for p in problems]


# --------------------------------------------------------------------------- 规则识别：正例
@pytest.mark.parametrize("name", ["regular", "hex", "holes"])
def test_the_rule_gives_a_field_map_first_and_a_histogram_of_the_color(folder, profile, name):
    values = adf.inspect_data_source(folder / f"{name}.csv", None)
    res = R.default_candidates(profile, table=f"{name}.csv", confirmed=R.Confirmed(), values=values)
    assert [c.code for c in res.items] == ["field_map", "hist"]
    fm, hist = res.items
    assert fm.recipe.color == "h_A" and (fm.recipe.x, fm.recipe.y) == ("x_A", ("y_A",))
    assert hist.recipe.y == (fm.recipe.color,)  # 直方图画的就是同一个量
    roles = res.roles
    assert (
        roles["field"] is True
        and roles["color"] == "h_A"
        and roles["x"] == "x_A"
        and roles["y"] == ["y_A"]
    )


def test_lon_lat_with_a_value_is_a_field_map(folder, profile):
    assert codes_of(folder, profile, "lonlat.csv") == ["field_map", "hist"]


def test_the_models_scatter_pick_of_coordinate_vs_height_becomes_a_field_map(folder, profile):
    """模型建议 x=x_A、y=h_A（没有颜色）也不许画成散点 + 拟合线：表里有成对的坐标，按平面场处理。"""
    assert codes_of(folder, profile, "hex.csv", {"x": "x_A", "y": "h_A"})[0] == "field_map"
    assert codes_of(folder, profile, "hex.csv", {"x": "x_A", "y": ["h_A"]})[0] == "field_map"


def test_a_pick_of_only_the_color_column_is_honored(folder, profile):
    values = adf.inspect_data_source(folder / "hex.csv", None)
    res = R.default_candidates(
        profile,
        table="hex.csv",
        confirmed=R.Confirmed(),
        values=values,
        picks={"color": "h_rel_mean_A"},
    )
    assert res.items[0].recipe.color == "h_rel_mean_A"


# --------------------------------------------------------------------------- 规则识别：反例（保守）
@pytest.mark.parametrize(
    ("name", "must_not"),
    [
        ("height.csv", "field_map"),  # 身高 vs 体重
        ("calib.csv", "field_map"),  # 浓度 vs 吸光度
        ("ts.csv", "field_map"),  # 时间序列
        ("shape.csv", "field_map"),  # 长 / 宽 / 质量的表（同是长度单位）
        ("xyerr.csv", "field_map"),  # x / y / yerr
        ("xyfit.csv", "field_map"),  # x / y / y_fit
        ("traj.csv", "field_map"),  # 轨迹：x、y 随时间
        ("xy2.csv", "field_map"),  # 只有两列散点
        ("rep.csv", "field_map"),  # 位置重复测量
        ("two.csv", "field_map"),  # 没有可着色的第三个量
    ],
)
def test_counterexamples_are_not_field_maps(folder, profile, name, must_not):
    assert must_not not in codes_of(folder, profile, name)


@pytest.mark.parametrize("name", ["height.csv", "calib.csv", "ts.csv", "shape.csv", "rep.csv"])
def test_the_models_scatter_pick_stays_a_scatter_when_there_is_no_planar_pair(
    folder, profile, name
):
    first = {
        "height.csv": {"x": "height_cm", "y": "weight_kg"},
        "calib.csv": {"x": "conc_mM", "y": "absorbance"},
        "ts.csv": {"x": "time_s", "y": "signal"},
        "shape.csv": {"x": "length_mm", "y": "width_mm"},
        "rep.csv": {"x": "x_A", "y": "h_A"},
    }[name]
    assert "field_map" not in codes_of(folder, profile, name, first)


# --------------------------------------------------------------------------- 真 worker：画的就是这份数据
@needs_worker
@pytest.mark.parametrize("name", ["regular", "hex", "holes"])
@pytest.mark.parametrize("color", ["h_rel_mean_A", "h_A"])
def test_the_worker_draws_exactly_the_table(folder, profile, tmp_path, name, color):
    csv_name = f"{name}.csv"
    (entry,) = [t for t in profile.tables if t.path == csv_name]
    values = adf.inspect_data_source(folder / csv_name, None)
    rec = field_recipe(csv_name, color=color)
    assert R.validate_recipe(profile, rec, confirmed=R.Confirmed(), values=values) == []
    work = tmp_path / "w"
    work.mkdir()
    (work / csv_name).write_bytes((folder / csv_name).read_bytes())
    rendered = T.render_recipe_script(entry, rec, data_rel=csv_name, stem="fig")
    man = run_in_worker(work, rendered, "fig")
    got = {}
    for el in man["elements"]:
        fp = el.get("data_fingerprint")
        if isinstance(fp, dict):
            label = next(
                (f.get("value") for f in el.get("editable", []) if f.get("prop") == "label"), None
            )
            got[label] = fp
    expected = T.expected_fingerprints(values, rec)
    assert expected
    for exp in expected:
        fp = got[exp["label"]]
        assert fp["parts"][exp["part"]] == exp["digest"], (name, color, exp["label"], exp["part"])
    shapes = {k: v["shape"] for fp in got.values() for k, v in fp["parts"].items()}
    if name == "regular":
        assert shapes["array"] == [14, 14]  # 完整网格：一张 (ny, nx) 的网格色块
    else:
        assert shapes["offsets"][1] == 2 and shapes["array"] == [shapes["offsets"][0]]
    assert not man.get("warnings")


@needs_worker
def test_the_script_is_plain_editable_python_with_the_color_choices_up_front(folder, profile):
    (entry,) = [t for t in profile.tables if t.path == "hex.csv"]
    script = T.render_recipe_script(
        entry, field_recipe("hex.csv"), data_rel="hex.csv", stem="fig"
    ).script
    for needle in (
        "COLOR = 'h_rel_mean_A'",
        "EQUAL_AXES",
        "RASTER_ABOVE",
        "SEQUENTIAL_CMAP",
        "DIVERGING_CMAP",
        "colorbar",
    ):
        assert needle in script
    compile(script, "fig.py", "exec")


# --------------------------------------------------------------------------- 色图选择与取值
def test_the_runtime_helpers_pick_the_grid_and_the_colormap_without_interpolating():
    xs, ys = [0, 1, 2] * 3, [0] * 3 + [1] * 3 + [2] * 3
    cs = [float(i) for i in range(9)]
    g = T.field_grid(xs, ys, cs)
    assert g["z"] == [[0.0, 1.0, 2.0], [3.0, 4.0, 5.0], [6.0, 7.0, 8.0]]  # 原值，不插值
    assert (g["x"], g["y"]) == ([0, 1, 2], [0, 1, 2])
    assert g["x_edges"] == g["y_edges"] == [-0.5, 0.5, 1.5, 2.5]
    stag = [x + y / 2 for x, y in zip(xs, ys)]
    assert T.field_grid(stag, ys, cs) is None  # 错位：不是规则网格
    assert T.field_grid(xs[:-1], ys[:-1], cs[:-1]) is None  # 缺一格
    assert T.field_grid([*xs, 1], [*ys, 1], [*cs, 5.0]) is None  # 同一位置多行
    assert T.field_limits([-1.0, 3.0]) == (-3.0, 3.0, True)  # 有正有负：以 0 为中心的发散色图
    assert T.field_limits([1.0, 3.0]) == (1.0, 3.0, False)  # 否则按数据范围的顺序色图


# --------------------------------------------------------------------------- 答案链
COLS = ("x_A", "y_A", "h_A", "n_atoms")


def summary_of(folder) -> adf.DataSummary:
    return adf.inspect_data_source(folder / "hex.csv", None)


def test_suggested_answers_carry_a_valid_color_only_with_both_coordinates(folder):
    s = summary_of(folder)
    got = P.suggested_answers(s, {"x": "x_A", "y": ["y_A"], "color": "h_A"})
    assert got == {"x": "x_A", "y": "y_A", "color": "h_A"}
    # 颜色不是数值列 / 与坐标同列 / 纵轴不止一列 / 没有 x：整项丢掉，x、y 照旧
    assert "color" not in P.suggested_answers(s, {"x": "x_A", "y": ["y_A"], "color": "ghost"})
    assert "color" not in P.suggested_answers(s, {"x": "x_A", "y": ["y_A"], "color": "x_A"})
    assert "color" not in P.suggested_answers(
        s, {"x": "x_A", "y": ["y_A", "h_A"], "color": "n_atoms"}
    )
    assert "color" not in P.suggested_answers(s, {"y": ["y_A"], "color": "h_A"})
    assert "color" not in P.suggested_answers(s, {"x": "x_A", "y": ["y_A"]})


def test_merge_suggested_keeps_the_users_color_and_does_not_double_book_a_column(folder):
    sug = {"x": "x_A", "y": "y_A", "color": "h_A"}
    assert P.merge_suggested({}, sug) == sug
    assert P.merge_suggested({"color": "n_atoms"}, sug) == {"x": "x_A", "y": "y_A"}
    # 用户把 h_A 当了横轴：建议里的颜色让位（一列不担两个角色）
    assert "color" not in P.merge_suggested({"x": "h_A"}, sug)


def test_confirmed_from_passes_color_as_a_pick():
    _conf, picks = P.confirmed_from({"x": "x_A", "y": "y_A", "color": "h_A"})
    assert picks == {"y": "y_A", "x": "x_A", "color": "h_A"}


def test_the_candidate_dict_reports_the_color_in_values(folder, profile):
    values = adf.inspect_data_source(folder / "hex.csv", None)
    res = R.default_candidates(profile, table="hex.csv", confirmed=R.Confirmed(), values=values)
    item = res.items[0]
    assert item.recipe.to_dict()["color"] == "h_A"
    assert item.code == "field_map"


def test_the_unplotted_rows_include_rows_missing_the_color(folder):
    d = folder
    path = d / "miss.csv"
    pts = regular(6)
    write_field(path, pts)
    text = path.read_text().splitlines()
    cells = text[3].split(",")
    cells[2] = ""  # h_A 缺一格
    text[3] = ",".join(cells)
    path.write_text("\n".join(text) + "\n")
    values = adf.inspect_data_source(path, None)
    rows = P.unplotted_rows(values, field_recipe("miss.csv", color="h_A"))
    assert len(rows) == 1 and rows[0]["reason"] == "y_missing"


# --------------------------------------------------------------------------- 单位 Å（2026-12-11 第二轮）
@pytest.mark.parametrize(
    ("x", "y", "c", "want"),
    [
        ("x_A", "y_A", "h_A", ("x (Å)", "y (Å)", "h (Å)")),
        ("x_A", "y_A", "h_rel_mean_A", ("x (Å)", "y (Å)", "h_rel_mean (Å)")),
        ("x_A", "y_A", "Height_A", ("x (Å)", "y (Å)", "Height (Å)")),
        ("x_A", "y_A", "roughness_A", ("x (Å)", "y (Å)", "roughness (Å)")),
        # 主名像电流 / 不认识：颜色列保持既有写法（不猜；既有规则把 `_A` 读成安培），坐标仍是 Å
        ("x_A", "y_A", "I_A", ("x (Å)", "y (Å)", "I (A)")),
        ("x_A", "y_A", "current_A", ("x (Å)", "y (Å)", "current (A)")),
        ("x_A", "y_A", "foo_A", ("x (Å)", "y (Å)", "foo (A)")),
        # 坐标不是 Å：颜色列不按 Å 写
        ("x_nm", "y_nm", "h_A", ("x (nm)", "y (nm)", "h_A")),
        # 颜色列不是 `_A` 后缀：既有规则
        ("x_A", "y_A", "temp_K", ("x (Å)", "y (Å)", "temp (K)")),
    ],
)
def test_angstrom_labels_for_the_field_map(x, y, c, want):
    assert R.field_labels(x, y, c) == want


def test_the_field_script_and_the_color_histogram_write_angstrom(folder, profile):
    (entry,) = [t for t in profile.tables if t.path == "hex.csv"]
    script = T.render_recipe_script(
        entry, field_recipe("hex.csv", color="h_rel_mean_A"), data_rel="hex.csv", stem="f"
    ).script
    assert "XLABEL = 'x (Å)'" in script and "CLABEL = 'h_rel_mean (Å)'" in script
    values = adf.inspect_data_source(folder / "hex.csv", None)
    res = R.default_candidates(profile, table="hex.csv", confirmed=R.Confirmed(), values=values)
    hist = res.items[1]
    hs = T.render_recipe_script(entry, hist.recipe, data_rel="hex.csv", stem="h").script
    assert "XLABEL = 'h (Å)'" in hs


def test_other_tables_keep_the_existing_unit_rules_for_a_histogram(folder, profile):
    # 没有成对的 `_A` 位置坐标：`h_A` 的直方图标题仍按既有规则（不拆单位）
    (entry,) = [t for t in profile.tables if t.path == "two.csv"]
    assert R.field_value_label("x_A", entry.summary) == adf.axis_label("x_A", entry.summary)


@needs_worker
def test_the_font_has_the_angstrom_glyph_and_the_worker_reports_no_warning(
    folder, profile, tmp_path
):
    (entry,) = [t for t in profile.tables if t.path == "hex.csv"]
    values = adf.inspect_data_source(folder / "hex.csv", None)
    rec = field_recipe("hex.csv", color="h_rel_mean_A")
    work = tmp_path / "w"
    work.mkdir()
    (work / "hex.csv").write_bytes((folder / "hex.csv").read_bytes())
    rendered = T.render_recipe_script(entry, rec, data_rel="hex.csv", stem="fig")
    man = run_in_worker(work, rendered, "fig")
    assert not man.get("warnings")
    assert values.rows
    # Å（U+00C5）在 Latin-1 里：脚本实际选中的字体必须有这个字形
    import subprocess
    import sys

    code = (
        "import matplotlib; matplotlib.use('Agg'); import fig, matplotlib.font_manager as fm;"
        "import matplotlib.pyplot as plt; fig.main();"
        "from matplotlib.ft2font import FT2Font;"
        "f=plt.gcf() if plt.get_fignums() else None;"
        "name=matplotlib.rcParams['font.family'];"
        "path=fm.findfont(fm.FontProperties(family=name));"
        "print(FT2Font(path).get_char_index(0xC5))"
    )
    out = subprocess.run(
        [WORKER_PY or sys.executable, "-c", code],
        cwd=work,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert out.returncode == 0, out.stderr[-400:]
    assert int(out.stdout.strip().splitlines()[-1]) > 0


# --------------------------------------------------------------------------- 尊重用户的明确选择（2026-12-11 第二轮）
def test_a_user_pick_of_coordinate_vs_height_stays_a_scatter(folder, profile):
    """右栏里用户亲手选的横轴 / 纵轴（`answers.axes = user`）：按用户选的画，不改成平面分布图。"""
    _conf, picks = P.confirmed_from({"x": "x_A", "y": "h_A", "axes": "user"})
    assert picks["axes"] == "user"
    assert "field_map" not in codes_of(folder, profile, "hex.csv", picks)


def test_the_same_pick_without_the_user_mark_is_still_rewritten(folder, profile):
    """模型建议 / 前端自动套用的（没有 `axes`）照旧改写；`parse_answers` 只认 `user`。"""
    _conf, picks = P.confirmed_from({"x": "x_A", "y": "h_A"})
    assert codes_of(folder, profile, "hex.csv", picks)[0] == "field_map"
    assert P.parse_answers({"x": "x_A", "axes": "model"}) == {"x": "x_A"}
    assert P.parse_answers({"x": "x_A", "axes": "user"}) == {"x": "x_A", "axes": "user"}


def test_the_prepare_suggestion_path_does_not_carry_the_user_mark(folder):
    """finish(plot) 的建议经 `merge_suggested` 进 answers：不带 `axes`，所以会被改写成平面分布图。"""
    s = summary_of(folder)
    sug = P.merge_suggested({}, P.suggested_answers(s, {"x": "x_A", "y": ["h_A"]}))
    assert "axes" not in sug


@pytest.mark.parametrize(
    "answers, want",
    [
        ({"x": "x_A", "y": "y_A", "axes": "user"}, ("x_A", "y_A", "h_A")),
        ({"y": "y_A", "axes": "user"}, ("x_A", "y_A", "h_A")),
        ({"x": "y_A", "axes": "user"}, ("y_A", "x_A", "h_A")),
        ({"y": "y_A", "axes": "user", "color": "h_rel_mean_A"}, ("x_A", "y_A", "h_rel_mean_A")),
    ],
)
def test_picking_the_coordinates_back_returns_to_the_field_map(folder, profile, answers, want):
    """纵轴改成高度、再改回 y 坐标：回到平面分布图，而不是两个位置互画的散点。"""
    _conf, picks = P.confirmed_from(answers)
    s = summary_of(folder)
    got = R.field_pick(s, s, picks)
    assert got is not None and (got["x"], got["y"], got["color"]) == want
    assert codes_of(folder, profile, "hex.csv", picks)[0] == "field_map"
    assert R.field_pick(s, s, {**picks, "group": "n_atoms"}) is None, "点了分组：不是平面分布图"


@pytest.mark.parametrize(
    "picks",
    [
        {"y": ["h_A", "h_rel_mean_A"]},
        {"x": "x_A", "y": ["h_A", "h_rel_mean_A"]},
        {"y": ["h_A", "h_rel_mean_A"], "color": "h_A"},
    ],
)
def test_several_picked_y_columns_are_never_reduced_to_one(folder, profile, picks):
    """点名了几列一起画：不拿其中一列去画平面分布图（#2750 评审）。"""
    s = summary_of(folder)
    assert R.field_pick(s, s, picks) is None
    assert "field_map" not in codes_of(folder, profile, "hex.csv", picks)


@pytest.mark.parametrize(
    "picks",
    [
        {},
        {"color": "h_A"},
        {"x": "x_A", "y": "h_A"},
        {"x": "x_A", "y": "y_A"},
        {"x": "x_A", "y": "y_A", "color": "h_A"},
    ],
)
def test_a_picked_group_is_never_dropped_by_the_field_map(tmp_path, picks):
    """点名了分组：四条来路都让路；`none` / `unsure` 不是点名，照旧给平面分布图（#2750 评审）。"""
    pts = regular()
    with (tmp_path / "b.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["x_A", "y_A", "h_A", "batch"])
        w.writerows([x, y, round(surface(x, y), 4), "AB"[i % 2]] for i, (x, y) in enumerate(pts))
    prof = adf.profile_folder(tmp_path)
    s = adf.inspect_data_source(tmp_path / "b.csv", None)
    assert R.field_pick(s, s, {**picks, "group": "batch"}) is None
    got = codes_of(tmp_path, prof, "b.csv", {**picks, "group": "batch"})
    assert "field_map" not in got
    for word in ("none", "unsure"):
        assert R.field_pick(s, s, {**picks, "group": word}) is not None


def test_identical_colours_at_one_site_do_not_hide_a_different_value(tmp_path):
    # 共址且着色值相同的行仍逐行入图；用另一列着色后有冲突，不得用同一结论。
    rows = [[i % 4, i // 4, 0.01 * i, i + 4] for i in range(R.FIELD_MIN_POSITIONS)]
    rows += [[*rows[0][:3], 60], [*rows[1][:3], 80]]
    p = tmp_path / "sites.csv"
    write_rows(p, ["longitude", "latitude", "offset", "size"], rows)
    s = adf.inspect_data_source(p, v2=True)
    got = R.field_pick(s, s, {})
    assert got and (got["x"], got["y"], got["color"]) == ("longitude", "latitude", "offset")
    assert R.field_pick(s, s, {"color": "size"}) is None
    assert len(s.rows) == len(rows)


def test_repeated_rows_do_not_make_a_plane_or_dilute_a_conflict():
    xy = [(i % 4, i // 4, i) for i in range(R.FIELD_MIN_POSITIONS)]
    assert not R.field_planar(*zip(*(xy[:-1] * 10)))
    assert R.field_planar(*zip(*(xy + [(0, 0, None), (0, 0, 0)])))
    assert not R.field_planar(*zip(*(xy + [(0, 0, 1)] + [(1, 0, 1)] * 100)))


# --------------------------------------------------------------------------- 没测的地方不上色（2026-12-29）
def ra(x):
    return 0.2 if x <= 1 else 2.0


#: 44 个 1 nm 的位置，x = 2…8 整列没测（写了位置、数值空着）
BLANK_STRIPE = [(x, y, "" if 2 <= x <= 8 else ra(x)) for y in range(4) for x in range(11)]
#: 同一份测量，没测的位置连行都没有
ABSENT_STRIPE = [r for r in BLANK_STRIPE if r[2] != ""]
ONE_BLANK = [(x, y, "" if (x, y) == (2, 1) else ra(x)) for y in range(4) for x in range(4)]


def painted_cells(grid):
    """有颜色的格子 `(左, 右, 下, 上)`。"""
    xe, ye = grid["x_edges"], grid["y_edges"]
    return [
        (xe[i], xe[i + 1], ye[j], ye[j + 1])
        for j, line in enumerate(grid["z"])
        for i, v in enumerate(line)
        if v == v
    ]


def grid_of(rows):
    d = T.field_data(["x", "y", "c"], [[str(v) for v in r] for r in rows], "x", "y", "c")
    return T.field_grid(d["xs"], d["ys"], d["cs"], d["gap_xs"], d["gap_ys"])


def test_a_blank_stripe_stays_blank_instead_of_stretching_its_neighbours():
    g = grid_of(BLANK_STRIPE)
    assert g["x_edges"] == [x - 0.5 for x in range(12)]
    cells = painted_cells(g)
    assert len(cells) == 16 and all(b <= 1.5 or a >= 8.5 for a, b, _c, _d in cells)
    turned = grid_of([(y, x, c) for x, y, c in BLANK_STRIPE])  # 整行没测，同一判据
    assert all(d <= 1.5 or c >= 8.5 for _a, _b, c, d in painted_cells(turned))
    assert len(painted_cells(grid_of(ONE_BLANK))) == 15


def test_without_regular_spacing_there_is_no_grid():
    assert grid_of(ABSENT_STRIPE) is None
    assert T.field_edges([0, 1, 3, 4]) is None  # 中间缺一列
    assert T.field_edges([0, 2, 3, 4]) is None  # 缺的那一列紧挨着边
    assert T.field_edges([0, 10]) is None  # 只有两列：看不出间距
    assert T.field_edges([0, 1.02, 1.99, 3.0]) is not None  # 采样时间略有抖动
    assert T.field_edges([1.2**i for i in range(12)]) is not None  # 对数间距


def test_a_dilution_series_is_regular_spacing():
    assert T.field_edges([1, 2, 4, 8]) == pytest.approx([2**p for p in (-0.5, 0.5, 1.5, 2.5, 3.5)])
    zero = T.field_edges([0, 1, 2, 4, 8])  # 多一个不加药的 0
    assert zero == pytest.approx([-(2**-0.5), *(2**p for p in (-0.5, 0.5, 1.5, 2.5, 3.5))])
    for doses in ([0.1, 0.3, 1, 3, 10], [1, 2, 5, 10, 20], [0.78, 1.56, 3.13, 6.25, 12.5]):
        for c in (doses, [0, *doses]):
            edges = T.field_edges(c)
            assert all(a < x < b for a, x, b in zip(edges, c, edges[1:])), (
                c
            )  # 每个剂量都在自己格子里
    assert T.field_edges([1, 2, 8, 16, 32]) is None  # 缺了 4
    assert T.field_edges([1, 4, 8, 16, 32]) is None  # 缺了 2
    assert T.field_edges([0, 1, 2, 8, 16]) is None
    assert T.field_edges([1, 2, 4]) is None  # 也可能是 1、2、3、4 缺了 3
    assert T.field_edges([-8, -4, -2, -1]) is None


def test_a_full_dose_matrix_is_still_a_grid_and_a_missing_dose_is_not():
    doses = [0, 1, 2, 4, 8, 16]
    rows = [(x, y, x + y) for y in doses for x in doses]
    assert len(painted_cells(grid_of(rows))) == 36
    blank = grid_of([(x, y, "" if x == 4 else c) for x, y, c in rows])  # 写了剂量、没有读数
    cells = painted_cells(blank)
    assert len(cells) == 30 and not any(a < 4 < b for a, b, _c, _d in cells)
    assert grid_of([r for r in rows if r[0] != 4]) is None


def test_a_position_measured_on_a_second_row_is_not_a_gap():
    g = grid_of([*ONE_BLANK, (2, 1, 5.0)])
    assert g is not None and g["z"][1][2] == 5.0


def test_no_unmeasured_position_is_ever_inside_a_painted_cell():
    """性质：随机网格随机挖掉整行、整列、单格（写空或删行），已知没测的位置都不落在有颜色的格子里。"""
    r = random.Random(20261229)
    grids = 0
    for _ in range(600):
        nx, ny = r.randint(3, 9), r.randint(3, 9)
        px, py, x0 = r.choice([0.1, 1, 2.5]), r.choice([0.1, 1, 3.3]), r.choice([-7, 0, 100])
        cut_x = set(r.sample(range(nx), r.randint(0, nx - 1)))
        cut_y = set(r.sample(range(ny), r.randint(0, ny - 1)))
        holes = {(r.randrange(nx), r.randrange(ny)) for _ in range(r.randint(0, 2))}
        keep_rows = r.random() < 0.5
        rows, missing, measured = [], [], 0
        for j in range(ny):
            for i in range(nx):
                x, y = x0 + i * px, j * py
                gone = i in cut_x or j in cut_y or (i, j) in holes
                measured += not gone
                if gone:
                    missing.append((x, y))
                if keep_rows or not gone:
                    rows.append((x, y, "" if gone else r.random()))
        g = grid_of(rows) if measured else None
        if keep_rows and measured:
            assert g is not None  # 位置都写了：一定画得成留白的网格
        if g is None:
            continue
        grids += 1
        cells = painted_cells(g)
        assert len(cells) == measured
        if keep_rows:
            for x, y in missing:
                assert not any(a < x < b and c < y < d for a, b, c, d in cells), (x, y)
    assert grids > 200


@needs_worker
@pytest.mark.parametrize("shading", [None, "nearest", "gouraud"])
@pytest.mark.parametrize(
    ("rows", "is_grid"), [(BLANK_STRIPE, True), (ONE_BLANK, True), (ABSENT_STRIPE, False)]
)
def test_the_worker_leaves_unmeasured_positions_blank(tmp_path, rows, is_grid, shading):
    write_rows(tmp_path / "t.csv", ["x_nm", "y_nm", "Ra_nm"], rows)
    prof = adf.profile_folder(tmp_path)
    (entry,) = prof.tables
    values = adf.inspect_data_source(tmp_path / "t.csv", None)
    rec = field_recipe("t.csv", color="Ra_nm", x="x_nm", y="y_nm")
    assert R.validate_recipe(prof, rec, confirmed=R.Confirmed(), values=values) == []
    work = tmp_path / "w"
    work.mkdir()
    (work / "t.csv").write_bytes((tmp_path / "t.csv").read_bytes())
    rendered = T.render_recipe_script(entry, rec, data_rel="t.csv", stem="fig")
    if shading:  # 用户自己的 matplotlib 设置不能让脚本画错或报错
        setting = f'import matplotlib\nmatplotlib.rcParams["pcolor.shading"] = {shading!r}\n'
        rendered = replace(
            rendered,
            script=rendered.script.replace("def main():", f"{setting}\n\ndef main():", 1),
        )
    man = run_in_worker(work, rendered, "fig")
    (fp,) = [
        el["data_fingerprint"]
        for el in man["elements"]
        if {"edges", "offsets"} & set((el.get("data_fingerprint") or {}).get("parts") or {})
        and "array" in el["data_fingerprint"]["parts"]
        and any(f.get("prop") == "label" for f in el.get("editable", []))
    ]
    expected = T.expected_fingerprints(values, rec)
    assert {e["part"]: e["digest"] for e in expected} == fp["parts"]
    assert ("edges" in fp["parts"]) is is_grid
    assert fp["parts"]["array"]["finite"] == sum(c != "" for _x, _y, c in rows)
