# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""排序点图第二期（ADR 0178 修订 2026-12-05）：名字每行一个、被**点名**的 2–3 个同量纲数值列画成同一行多个颜色的点（按第一个点名的列排序）。

判据的主语（量的是谁、什么时候量）：

* **量的对象**：`propose` 的响应（候选的 `title_code` / 配方 `y` / `roles.y` / 顶层 `group_levels` / `nothing` 的 `reasons`）、生成脚本**跑完之后**图上的点（每一系列 scatter 的 offsets）、
  图例与名字的外接框（真 matplotlib / Agg，量图子进程里拿掉系统字体：用例不取决于机器装了哪些字体）、数据核对的结论（真 safe worker 走 `commit`）。
* **只在点名时才这样画**：`answers.x`（文字列）与 `answers.y`（2–3 个列名）都得有；没点名文字横轴的多列纵轴仍是「几列当分组」；规则从不自己去挑多列。
* **不成立时退回从前的做法**（当没给 `picks.y`、只画一列并如实在 `roles.y` 里报）：4 列及以上、量纲不同（列名后缀里的单位不同）、有分组列、表里有误差列、名字有重复（每名多行）。
* 数据全是手写的合成表，列名 / 名字都是 ASCII；不调用任何外部模型。
"""

from __future__ import annotations

import csv
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_template as tpl,
)
from tavotto.engine.agent_runner import wires
from tests.test_ai_data_propose import (  # noqa: F401
    checks_of,
    commit,
    needs_worker,
    project,
    propose,
    put,
)


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


COLS = ["a_mM", "b_mM", "c_mM"]


def _names(n: int, label="item_{:03d}") -> list[str]:
    """n 个互不相同、行序被打乱（不是编号样）的名字；11 与 12 / 30 / 31 / 35 / 71 / 97 / 201 互质。"""
    return [label.format((i * 11) % n) for i in range(n)]


def _table(tmp_path: Path, name: str, header: list[str], rows: list[list]) -> Path:
    f = tmp_path / ("proj_" + name) / "g"
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    return f


def _wide(n: int, cols=COLS) -> list[list]:
    """第一列随行序升高（越靠后越大）、第二列随行序**降低**、第三列居中的乱序值：按第一列排与按第二列排 / 按和排的结果互不相同。"""
    names = _names(n)
    rows = []
    for i, nm in enumerate(names):
        vals = [10 + i * 0.5, 80 - i * 0.4 + (i % 3), 40 + ((i * 13) % 17)]
        rows.append([nm, *[round(v, 3) for v in vals[: len(cols)]]])
    return rows


def _run(f: Path, answers: dict | None = None) -> dict:
    return P.propose(
        f.parent, project="p", folder="g", render="lazy", understand=False, answers=answers or {}
    )


def _named(n: int, tmp_path: Path, cols=COLS, name="t", answers=None) -> tuple[Path, dict]:
    f = _table(tmp_path, f"{name}{n}", ["name", *cols], _wide(n, cols))
    return f, _run(f, answers or {"x": "name", "y": list(cols)})


def _shapes(out: dict) -> list[str]:
    return [i["title_code"] for i in out.get("items", [])]


def _recipe_of(resp: dict, code: str) -> R.FigureRecipe:
    (it,) = [i for i in resp["items"] if i["title_code"] == code]
    _sess, item = P.get_item("p", resp["session"], it["id"])
    return item.recipe


def _script_of(resp: dict, code: str) -> Path:
    (it,) = [i for i in resp["items"] if i["title_code"] == code]
    sess, item = P.get_item("p", resp["session"], it["id"])
    return sess.dir / "tavotto_figures" / f"{item.stem}.py"


# =========================================================================== 同一行多个颜色的点
@pytest.mark.parametrize(
    ("n", "cols", "code", "orient"),
    [
        (97, COLS, "ranking_dots", "h"),
        (35, COLS[:2], "ranking_dots", "h"),
        (71, COLS, "ranking_dots", "h"),
        (12, COLS, "ranking_points", "v"),
        (30, COLS[:2], "ranking_points", "v"),
        (31, COLS[:2], "ranking_dots", "h"),
    ],
)
def test_named_x_and_two_or_three_columns_draw_all_of_them(tmp_path, n, cols, code, orient):
    f, out = _named(n, tmp_path, cols)
    assert out["kind"] == "candidates", out.get("reasons")
    assert _shapes(out)[0] == code and _shapes(out).count(code) == 1
    rec = _recipe_of(out, code)
    assert list(rec.y) == cols and rec.orient == orient and rec.x == "name"
    assert out["roles"]["y"] == cols  # 响应如实报全部画出的列
    assert out["items"][0]["values"]["y"] == cols
    # 画不全这几列的备选（直方图等只有第一列）不给：不再悄悄丢列
    assert set(_shapes(out)) == {code}


def test_the_default_20_are_the_highest_by_the_first_named_column_and_it_orders_the_rows(tmp_path):
    n = 97
    f, out = _named(n, tmp_path)
    rows = _wide(n)
    first = {r[0]: r[1] for r in rows}
    top20 = sorted(first, key=lambda k: (-first[k], k.casefold(), k))[:20]
    gl = out["group_levels"]
    assert gl["rank"] is True and gl["mode"] == "default" and gl["shown"] == 20 and gl["total"] == n
    assert gl["keep"] == top20  # 按第一列取最高的 20 个
    sec = {r[0]: r[2] for r in rows}
    assert gl["keep"] != sorted(sec, key=lambda k: (-sec[k], k.casefold(), k))[:20]  # 不是按第二列
    # 点名的顺序决定排序列：把 b 放前面，缺省的 20 个与排序随之换成按 b
    out_b = _run(f, {"x": "name", "y": ["b_mM", "a_mM", "c_mM"]})
    assert (
        out_b["group_levels"]["keep"] == sorted(sec, key=lambda k: (-sec[k], k.casefold(), k))[:20]
    )
    assert out_b["roles"]["y"] == ["b_mM", "a_mM", "c_mM"]


def test_default_20_up_to_30_and_at_least_2_work_with_several_columns_too(tmp_path):
    n = 97
    f, out = _named(n, tmp_path)
    names = [r[0] for r in _wide(n)]
    thirty = _run(f, {"x": "name", "y": COLS, "group_keep": names[:30]})
    assert thirty["group_levels"]["shown"] == 30 and thirty["group_levels"]["mode"] == "chosen"
    assert _recipe_of(thirty, "ranking_dots").y == tuple(COLS)
    two = _run(f, {"x": "name", "y": COLS, "group_keep": names[:2]})
    assert two["kind"] == "candidates" and _shapes(two) == ["ranking_dots"]
    with pytest.raises(P.ProposeError):
        _run(f, {"x": "name", "y": COLS, "group_keep": names[:1]})
    with pytest.raises(P.ProposeError):
        _run(f, {"x": "name", "y": COLS, "group_keep": names[:31]})


# =========================================================================== 只在点名时、成立时才这样画；不成立回到从前
def test_only_one_column_named_is_exactly_the_single_column_chart(tmp_path):
    """对照：只点名一列（`y` 是字符串）= 第一期的单列横向图，脚本里没有多列的任何痕迹。"""
    f = _table(tmp_path, "one", ["name", *COLS], _wide(97))
    out = _run(f, {"x": "name", "y": "a_mM"})
    assert _shapes(out)[0] == "ranking_dots" and out["roles"]["y"] == ["a_mM"]
    rec = _recipe_of(out, "ranking_dots")
    assert rec.y == ("a_mM",)
    text = _script_of(out, "ranking_dots").read_text(encoding="utf-8")
    for word in ("YS =", "rank_more_cells", "Line2D", "build_legend"):
        assert word not in text, word
    assert text.count("fit_rank_rows(fig,") == 1


def test_without_a_named_text_x_several_columns_are_still_the_columns_as_groups(tmp_path):
    f = _table(tmp_path, "nox", ["name", *COLS], _wide(12))
    out = _run(f, {"y": COLS})
    assert out["kind"] == "candidates"
    assert not {"ranking_dots", "ranking_points"} & set(_shapes(out))
    assert all(i["values"].get("stack") == COLS for i in out["items"])


def test_four_columns_named_fall_back_to_the_old_single_column(tmp_path):
    cols = ["a_mM", "b_mM", "c_mM", "d_mM"]
    rows = [[r[0], *r[1:], r[1] + 1] for r in _wide(12)]
    f = _table(tmp_path, "four", ["name", *cols], rows)
    out = _run(f, {"x": "name", "y": cols})
    assert out["kind"] == "candidates" and _shapes(out)[0] == "ranking_points"
    assert out["roles"]["y"] == [
        "d_mM"
    ]  # 最多 3 列：不是「取前 3 个」，沿用多列纵轴「不合格当没给」的既有做法，只画最后一列并如实报


def test_columns_with_different_units_are_not_drawn_together(tmp_path):
    cols = ["a_mM", "b_K"]
    f = _table(tmp_path, "units", ["name", *cols], _wide(40, cols))
    out = _run(f, {"x": "name", "y": cols})
    assert out["kind"] == "candidates" and _shapes(out)[0] == "ranking_dots"
    assert out["roles"]["y"] == ["b_K"] and _recipe_of(out, "ranking_dots").y == ("b_K",)


def test_a_group_column_an_error_column_or_repeated_names_keep_the_old_behaviour(tmp_path):
    # 分组列（4 个水平、有重复）：名字列不是每行一个
    rows = [
        [f"item_{(i * 7) % 40:03d}", ["g1", "g2", "g3", "g4"][i % 4], 1 + i, 2 + i]
        for i in range(40)
    ]
    f = _table(tmp_path, "grp", ["name", "kind", "a_mM", "b_mM"], rows)
    out = _run(f, {"x": "name", "y": ["a_mM", "b_mM"]})
    assert "ranking_dots" not in _shapes(out) or len(_recipe_of(out, "ranking_dots").y) == 1
    # 表里有误差列（名字说「我是误差量」）：有现成误差列的表不碰
    rows = [[nm, r1, 0.5, r2] for nm, r1, r2 in ((r[0], r[1], r[2]) for r in _wide(40))]
    f = _table(tmp_path, "err", ["name", "a_mM", "a_mM_sd", "b_mM"], rows)
    out = _run(f, {"x": "name", "y": ["a_mM", "b_mM"]})
    assert all(len(i["values"]["y"]) == 1 for i in out.get("items", []))
    # 每名多行的长表：名字有重复，仍是 `x_not_categorical`
    rows = [[f"lv_{(i * 7) % 40:02d}", 1.0 + i, 2.0 + i, 3.0 + i] for i in range(120)]
    f = _table(tmp_path, "rep", ["name", *COLS], rows)
    out = _run(f, {"x": "name", "y": COLS})
    assert out["kind"] == "nothing" and out["reasons"] == ["x_not_categorical"]


def test_serial_names_and_too_many_names_are_refused_with_the_same_words(tmp_path):
    rows = [[f"run_{i:03d}", 1 + (i * 13) % 17, 2 + i % 5, 3 + i % 7] for i in range(1, 121)]
    f = _table(tmp_path, "ser", ["name", *COLS], rows)
    out = _run(f, {"x": "name", "y": COLS})
    assert out["kind"] == "nothing" and out["reasons"] == ["x_serial_like"]
    f = _table(tmp_path, "many", ["name", *COLS], _wide(201))
    out = _run(f, {"x": "name", "y": COLS})
    assert out["kind"] == "nothing" and out["reasons"] == ["rank_too_many_labels"]


# =========================================================================== 没画的行与缺值
def test_a_missing_second_value_only_drops_that_colour_and_a_missing_first_value_drops_the_row(
    tmp_path,
):
    rows = _wide(40)
    rows[3][2] = ""  # 第二列缺：这一行仍画着（少一个颜色的点）
    rows[5][1] = ""  # 第一列缺：这一行没有排序依据、没有位置
    f = _table(tmp_path, "gaps", ["name", *COLS], rows)
    out = _run(f, {"x": "name", "y": COLS})
    item = out["items"][0]
    assert item["facts"]["drawn"] == 20 and out["roles"]["y"] == COLS
    all_rows = _run(f, {"x": "name", "y": COLS, "group_keep": [r[0] for r in rows[:30]]})["items"][
        0
    ]
    miss = all_rows["unplotted"]
    assert miss["code"] is not None
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    rec = _recipe_of(out, "ranking_dots")
    from tavotto.engine import ai_data_propose as PP

    got = PP.unplotted_rows(
        values,
        R.FigureRecipe.from_dict({**rec.to_dict(), "keep_levels": [r[0] for r in rows[:30]]}),
    )
    reasons = {(g["row"], g["reason"]) for g in got if g["reason"] != "group_not_selected"}
    assert reasons == {
        (rows.index(rows[5]) + 2, "y_missing")
    }  # 只有第一列缺的那一行；第二列缺的不记


# =========================================================================== 配方校验
def _entry(tmp_path, cols=COLS, n=97):
    f = _table(tmp_path, f"v{n}{len(cols)}", ["name", *cols], _wide(n, cols))
    prof = adf.profile_folder(f)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True, allow_large=True)
    return prof, values


def _rec(prof, y, **over):
    t = prof.tables[0]
    base = dict(
        table=t.path,
        sheet=t.sheet,
        family="comparison",
        layers=(R.Layer("points", "none", "main"),),
        y=tuple(y),
        why="ranking_dots",
        x="name",
        order="value_desc",
        orient="h",
    )
    base.update(over)
    return R.FigureRecipe(**base)


def test_validate_accepts_two_or_three_columns_and_refuses_the_rest(tmp_path):
    prof, values = _entry(tmp_path)
    keep = tuple(r[0] for r in values.rows[:25])
    ok = _rec(prof, COLS, keep_column="name", keep_levels=keep)
    assert R.validate_recipe(prof, ok, confirmed=R.Confirmed(), values=values) == []
    assert R.FigureRecipe.from_dict(ok.to_dict()) == ok
    cols4 = [*COLS, "d_mM"]
    prof4, values4 = _entry(tmp_path / "x", cols4)
    five = _rec(prof4, cols4, keep_column="name", keep_levels=keep)
    assert R.validate_recipe(
        prof4, five, confirmed=R.Confirmed(), values=values4
    )  # 4 列不放行（横向的形状本身就过不了 `_horizontal_ok`）
    five_v = _rec(prof4, cols4, orient="v")
    assert ("roles_invalid", "y") in [
        (p.code, p.field)
        for p in R.validate_recipe(prof4, five_v, confirmed=R.Confirmed(), values=values4)
    ]
    bar = _rec(prof, COLS, orient="v", order="value_desc", layers=(R.Layer("bar", "none", "main"),))
    assert R.validate_recipe(prof, bar, confirmed=R.Confirmed(), values=values)  # 几个量的柱不放行
    mixed_prof, mixed_values = _entry(tmp_path / "u", ["a_mM", "b_K"])
    units = _rec(mixed_prof, ["a_mM", "b_K"], keep_column="name", keep_levels=keep)
    got = R.validate_recipe(mixed_prof, units, confirmed=R.Confirmed(), values=mixed_values)
    assert "dual_axis_unsupported" in [p.code for p in got]  # 同量纲沿用多纵轴既有的判据，不新造


# =========================================================================== 脚本跑出来的图
_MEASURE = r"""
import json, runpy, sys
import matplotlib.pyplot as plt
from matplotlib import font_manager as _fm
_fm.fontManager.ttflist[:] = [f for f in _fm.fontManager.ttflist if f.name.startswith(("DejaVu", "STIX", "cm", "Liberation", "Times", "Tinos"))]
runpy.run_path(sys.argv[1], run_name="__main__")
fig = plt.gcf(); fig.draw_without_rendering()
ax = fig.axes[0]
W, H = fig.bbox.width, fig.bbox.height
leg = ax.get_legend()
lb = leg.get_window_extent() if leg is not None else None
cols = []
for c in ax.collections:
    cols.append({"offsets": [list(map(float, o)) for o in c.get_offsets()],
                 "px": [list(map(float, p)) for p in c.get_offset_transform().transform(c.get_offsets())],
                 "face": c.get_facecolors().tolist(), "edge": c.get_edgecolors().tolist(),
                 "width": float(c.get_linewidths()[0]), "diameter": float(c.get_sizes()[0] ** 0.5),
                 "label": c.get_label()})
def _shown(axis, lim):
    lo, hi = sorted(lim)
    return [t for t, loc in zip(axis.get_ticklabels(), axis.get_majorticklocs()) if t.get_text() and lo - 1e-9 <= loc <= hi + 1e-9]
# 视野之外的刻度（matplotlib 照样建了文字对象、但不画）不算
texts = _shown(ax.yaxis, ax.get_ylim()) + _shown(ax.xaxis, ax.get_xlim())
yl = [t for t in ax.get_yticklabels() if t.get_text()]
boxes = [t.get_window_extent() for t in yl]
gaps = [boxes[i].y0 - boxes[i + 1].y1 for i in range(len(boxes) - 1)]
print(json.dumps({
    "collections": cols, "ylim": list(ax.get_ylim()), "canvas": [W, H], "inches": list(fig.get_size_inches()),
    "legend": [t.get_text() for t in leg.get_texts()] if leg is not None else None,
    "handles": [[h.get_marker(), h.get_markersize(), h.get_markerfacecolor(), h.get_markeredgecolor()] for h in leg.get_lines()] if leg else [],
    "legend_box": [lb.x0, lb.y0, lb.x1, lb.y1] if lb is not None else None,
    "inside": bool(all(t.get_window_extent().x0 >= -1 and t.get_window_extent().x1 <= W + 1 and t.get_window_extent().y0 >= -1 and t.get_window_extent().y1 <= H + 1 for t in texts)
              and (lb is None or (lb.x0 >= -1 and lb.x1 <= W + 1 and lb.y0 >= -1 and lb.y1 <= H + 1))),
    "min_gap": min(gaps) if gaps else None, "line": max((b.height for b in boxes), default=0),
    "axes_box": [ax.bbox.x0, ax.bbox.y0, ax.bbox.x1, ax.bbox.y1],
}))
"""


def _measure(script: Path, tmp_path: Path) -> dict:
    pytest.importorskip("matplotlib")
    proc = subprocess.run(
        [sys.executable, "-c", _MEASURE, str(script)],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Warning" not in proc.stderr, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _legend_clear_of_points(m) -> bool:
    x0, y0, x1, y1 = m["legend_box"]
    return not any(
        x0 <= px <= x1 and y0 <= py <= y1 for c in m["collections"] for px, py in c["px"]
    )


def test_horizontal_three_colours_are_at_value_by_row_and_the_legend_names_the_columns(tmp_path):
    n = 97
    f, out = _named(n, tmp_path)
    m = _measure(_script_of(out, "ranking_dots"), tmp_path)
    rows = _wide(n)
    keep = out["group_levels"]["keep"]
    by_name = {r[0]: r for r in rows}
    assert len(m["collections"]) == 3 and m["legend"] == COLS
    for k, c in enumerate(m["collections"]):
        got = [(round(v, 3), int(p)) for v, p in c["offsets"]]
        want = [(by_name[nm][1 + k], i) for i, nm in enumerate(keep)]
        assert got == want, k  # 值在横轴、位置是按第一列排好的行号（第 0 行 = 第一列最高的在最上）
    assert m["ylim"] == [19.5, -0.5] and m["inside"]
    assert m["min_gap"] >= m["line"] / 3 - 0.5  # 行距仍按名字高度定
    assert m["inches"][1] * 25.4 <= tpl.RANK_MAX_HEIGHT_MM + 0.5
    assert _legend_clear_of_points(m)


def test_vertical_three_colours_share_the_category_position(tmp_path):
    n = 12
    f, out = _named(n, tmp_path)
    m = _measure(_script_of(out, "ranking_points"), tmp_path)
    rows = {r[0]: r for r in _wide(n)}
    order = [nm for nm, _ in sorted(((r[0], r[1]) for r in rows.values()), key=lambda t: -t[1])]
    assert len(m["collections"]) == 3 and m["legend"] == COLS and m["inside"]
    for k, c in enumerate(m["collections"]):
        got = [(int(p), round(v, 3)) for p, v in c["offsets"]]
        assert got == [(i, rows[nm][1 + k]) for i, nm in enumerate(order)], k
    assert _legend_clear_of_points(m)


@pytest.mark.parametrize("n, count, code", [(6, 2, "ranking_points"), (35, 3, "ranking_dots")])
def test_coincident_points_share_coordinates_but_leave_all_series_visible(tmp_path, n, count, code):
    from matplotlib.colors import to_rgba

    names = _names(n)
    cols = COLS[:count]
    f = _table(
        tmp_path, "ties", ["name", *cols], [[v, *([1 + i] * count)] for i, v in enumerate(names)]
    )
    out = _run(f, {"x": "name", "y": cols})
    m = _measure(_script_of(out, code), tmp_path)
    parts = m["collections"]
    assert len(parts) == len(m["handles"]) == count
    assert m["legend"] == cols and m["inside"] and _legend_clear_of_points(m)
    assert parts[0]["face"] and parts[0]["offsets"]
    assert all(c["offsets"] == parts[0]["offsets"] for c in parts[1:])
    assert all(not c["face"] and c["edge"] and c["width"] > 0 for c in parts[1:])
    for inner, outer in zip(parts, parts[1:]):
        assert inner["diameter"] + inner["width"] < outer["diameter"] - outer["width"]
    for i, (part, (marker, size, face, edge)) in enumerate(zip(parts, m["handles"])):
        assert marker == ("s" if i == 2 else "o")
        assert size == pytest.approx(part["diameter"])
        if i:
            assert to_rgba(face)[-1] == 0
            assert to_rgba(edge) == pytest.approx(part["edge"][0])
        else:
            assert to_rgba(face) == pytest.approx(part["face"][0])


def test_names_are_not_clipped_with_the_legend_present(tmp_path):
    long = [f"very_long_force_field_term_name_{i:02d}_" + "x" * 15 for i in range(40)]
    rows = [[nm, 100 - i, 50 + (i * 7) % 11, 20 + i % 5] for i, nm in enumerate(long)]
    rows = [rows[(i * 7) % 40] for i in range(40)]
    f = _table(tmp_path, "longleg", ["name", *COLS], rows)
    out = _run(f, {"x": "name", "y": COLS})
    m = _measure(_script_of(out, "ranking_dots"), tmp_path)
    assert m["inside"] and m["min_gap"] >= m["line"] / 3 - 0.5 and _legend_clear_of_points(m)
    assert m["axes_box"][2] - m["axes_box"][0] >= 0.25 * m["canvas"][0]


# =========================================================================== 数据核对
def test_expected_fingerprints_cover_every_series_in_the_order_the_script_draws(tmp_path):
    n = 40
    f, out = _named(n, tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    rec = _recipe_of(out, "ranking_dots")
    got = tpl.expected_fingerprints(values, rec)
    assert [g["label"] for g in got] == ["points", "points | b_mM", "points | c_mM"]
    rows = {r[0]: r for r in _wide(n)}
    keep = out["group_levels"]["keep"]
    for k, g in enumerate(got):
        flat = [v for i, nm in enumerate(keep) for v in (rows[nm][1 + k], float(i))]
        assert g["digest"] == adf.digest(flat, (len(keep), 2)), k


@needs_worker
def test_end_to_end_commit_verifies_all_three_series(project):
    _, client, figs, _ = project
    put(figs, "data/params.csv", [["parameter", *COLS], *_wide(97)])
    out = propose(client, render="lazy", answers={"x": "parameter", "y": COLS}).get_json()
    assert out["kind"] == "candidates" and out["items"][0]["title_code"] == "ranking_dots", out
    assert out["roles"]["y"] == COLS
    first = out["items"][0]
    thumb = client.get(first["thumbnail_url"])
    assert thumb.status_code == 200 and thumb.data.startswith(b"\x89PNG")
    done = commit(client, out["session"], first["id"]).get_json()
    assert done["task"]["outcome"] == "completed" and done["data_check"] == "verified", done
    assert checks_of(done["task"]["task_id"])["render.figure"] == ("verified", None)
    script = (figs / done["script"]).read_text(encoding="utf-8")
    assert "YS = ['a_mM', 'b_mM', 'c_mM']" in script and "KEEP = [" in script


# =========================================================================== 反证
def test_counter_proof_without_the_named_pick_rule_only_the_last_column_is_drawn(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(R, "_multi_rank_pick", lambda s, res, picks: False)
    f, out = _named(97, tmp_path)
    assert (
        len(out["roles"]["y"]) == 1
    )  # 撤回后：回到「只画一列、悄悄丢掉另外两列」（`roles.y` 如实只报那一列）


def test_counter_proof_the_three_column_cap_is_what_stops_a_fourth(tmp_path, monkeypatch):
    f, out = _named(97, tmp_path)
    assert out["roles"]["y"] == COLS
    monkeypatch.setattr(R, "RANK_MULTI_MAX", 2)
    f2, out2 = _named(97, tmp_path, name="cap")
    assert len(out2["roles"]["y"]) == 1


def test_counter_proof_without_the_extra_fingerprints_the_check_would_not_cover_series_two_and_three(
    tmp_path, monkeypatch
):
    f, out = _named(40, tmp_path)
    values = adf.inspect_data_source(f / "t.csv", None, v2=True)
    rec = _recipe_of(out, "ranking_dots")
    monkeypatch.setattr(tpl, "rank_more_cells", lambda *a, **k: [])
    assert [g["label"] for g in tpl.expected_fingerprints(values, rec)] == ["points"]


# =========================================================================== 点名的横轴已被采用时，不再附「未采用」那句（`x_not_usable` / `id_like`）
def _x_not_usable(out: dict) -> list[dict]:
    return [d for d in out.get("dropped", []) if d.get("reason_code") == "x_not_usable"]


@pytest.mark.parametrize(
    ("n", "label", "y", "code"),
    [
        (
            40,
            "specimen",
            ["energy_kJ", "temp_K"],
            "ranking_dots",
        ),  # 名字叫 specimen = 个体编号一类的列名（`id_like`），横向、多列（量纲不同只画 temp_K）
        (40, "specimen", "temp_K", "ranking_dots"),  # 横向、单列
        (12, "sample", "temp_K", "ranking_points"),  # 竖向、单列
        (12, "sample", ["a_mM", "b_mM"], "ranking_points"),  # 竖向、多列
    ],
)
def test_a_named_text_x_that_is_used_as_the_category_axis_carries_no_not_used_note(
    tmp_path, n, label, y, code
):
    cols = ["a_mM", "b_mM"] if y == ["a_mM", "b_mM"] else ["energy_kJ", "temp_K"]
    rows = [
        [
            f"S{(i * 11) % n:02d}x",
            *[round(5 + (i * 7 + j * 3) % 31 + i * 0.1, 2) for j, _ in enumerate(cols)],
        ]
        for i in range(n)
    ]
    f = _table(tmp_path, f"idn{n}{label}", [label, *cols], rows)
    out = _run(f, {"x": label, "y": y})
    assert out["kind"] == "candidates" and _shapes(out)[0] == code
    assert _recipe_of(out, code).x == label  # 图确实用它当类别轴
    assert _x_not_usable(out) == []  # 所以不许再说「指定的横轴未采用」


def test_the_note_stays_when_a_numeric_id_column_is_refused_as_the_axis(tmp_path):
    """原有情形不变：数值样的编号列（个体编号 1..N）被点名当横轴，规则不采用它，说明照旧。"""
    rows = [[i + 1, round(3 + (i * 7) % 11 + i * 0.1, 2)] for i in range(40)]
    f = _table(tmp_path, "numid", ["subject_id", "value"], rows)
    out = _run(f, {"x": "subject_id", "y": "value"})
    notes = _x_not_usable(out)
    assert notes and notes[0]["params"] == {"column": "subject_id", "why": "id_like"}
    assert all(i["values"].get("x") != "subject_id" for i in out.get("items", []))


# =========================================================================== 多列的格子规则（`<0` 这类夹着文字的格子）：每个被画的列都套，刻度 / 取名字 / 单位判断都按真会画的值
def _cells_table(tmp_path, name, n=40, third=False):
    """第一列约 10000、第二列约 1（其中一格是 `<0`）、可选的第三列约 5（其中一格也是 `<0`）：量级差很大，选刻度时 `<0` 是文字还是 0 决定线性 / 对数。"""
    names = _names(n)
    rows = []
    for i, nm in enumerate(names):
        row = [nm, round(10000 + i * 37.5, 2), round(1 + (i % 7) * 0.05, 3)]
        if third:
            row.append(round(5 + (i % 5) * 0.2, 2))
        rows.append(row)
    rows[n - 7][2] = "<0"
    if third:
        rows[n - 4][3] = "<0"
    cols = ["a_mM", "b_mM", *(["c_mM"] if third else [])]
    return _table(tmp_path, name, ["name", *cols], rows), cols


@pytest.mark.parametrize("mode", ["extract", "skip"])
def test_the_other_columns_cell_rules_are_applied_before_the_scale_is_chosen(tmp_path, mode):
    f, cols = _cells_table(tmp_path, f"cells_{mode}")
    out = _run(f, {"x": "name", "y": cols, "cells": {"b_mM": {"mode": mode}}})
    assert out["kind"] == "candidates" and _shapes(out)[0] == "ranking_dots"
    rec = _recipe_of(out, "ranking_dots")
    assert list(rec.y) == cols and out["roles"]["y"] == cols  # 画出两列，没有退回只画第一列
    # 'extract'：`<0` 取出 0，画出的值里有 0 → 不能是对数轴；'skip'：那一格不画，两列相差 4 个数量级 → 对数轴
    assert rec.scale == ("linear" if mode == "extract" else "log_y")
    assert out["items"][0]["values"]["y"] == cols


def test_a_third_columns_cell_rule_counts_too(tmp_path):
    f, cols = _cells_table(tmp_path, "cells3", third=True)
    out = _run(
        f,
        {"x": "name", "y": cols, "cells": {"b_mM": {"mode": "skip"}, "c_mM": {"mode": "extract"}}},
    )
    assert out["kind"] == "candidates" and out["roles"]["y"] == cols
    assert (
        _recipe_of(out, "ranking_dots").scale == "linear"
    )  # 第三列的 `<0.1` 取出 0.1（有限正数）；b 列 skip 不画：这里要看的是三列一起判、不退回单列
    assert [c.column for c in _recipe_of(out, "ranking_dots").cells] == ["b_mM", "c_mM"]


def test_vertical_multi_columns_already_applied_every_rule(tmp_path):
    """对照：≤ 30 个名字的竖向路径本来就逐列套规则（`_ranking_shape`）。"""
    f, cols = _cells_table(tmp_path, "cellsv", n=12)
    out = _run(f, {"x": "name", "y": cols, "cells": {"b_mM": {"mode": "extract"}}})
    assert _shapes(out)[0] == "ranking_points" and out["roles"]["y"] == cols
    assert _recipe_of(out, "ranking_points").scale == "linear"


def test_counter_proof_applying_rules_to_the_first_column_only_falls_back_to_one_column(
    tmp_path, monkeypatch
):
    real = R._rank_wide_stats

    def first_only(values, rw, ys, cells):
        return real(values, rw, ys[:1], cells)

    monkeypatch.setattr(R, "_rank_wide_stats", first_only)
    f, cols = _cells_table(tmp_path, "cells_cp")
    out = _run(f, {"x": "name", "y": cols, "cells": {"b_mM": {"mode": "extract"}}})
    assert (
        out["roles"]["y"] != cols
    )  # 撤回后：选成对数刻度、校验因取出的 0 拒掉多列备选，退回只画第一列（Codex P2-1 的现象）


# =========================================================================== 「不要横轴」+ 多列：纵轴再加一列不能让它变成折线图（前端 P2-2 的后端侧：几列当分组）
def test_no_x_with_three_named_columns_stays_the_columns_as_groups_even_when_a_time_column_exists(
    tmp_path,
):
    rows = [[i, 3 + i * 0.1, 3.2 + i * 0.11, 2.9 + i * 0.09] for i in range(12)]
    f = _table(tmp_path, "nox_time", ["time", "a_mM", "b_mM", "c_mM"], rows)
    for ys in (["a_mM", "b_mM"], ["a_mM", "b_mM", "c_mM"]):
        out = _run(f, {"x": "none", "y": ys})
        assert out["kind"] == "candidates"
        assert all(i["values"].get("stack") == ys for i in out["items"]), [
            i["title_code"] for i in out["items"]
        ]
    # 对照：把 `x: none` 丢掉，`time` 就成了折线图的横轴（P2-2 的现象）
    out = _run(f, {"y": ["a_mM", "b_mM", "c_mM"]})
    assert any(i["title_code"].startswith("line") for i in out["items"])
