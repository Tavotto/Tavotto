"""数据出图：点很多的折线图不画一串圆点（ADR 0178 修订 2026-12-04，`ai_data_template.dots_apart`）。

判据的主语：

* **量的对象**：生成脚本**跑完之后**的图——每个坐标区里的散点集合（是否可见、有多少个点）与折线（线宽、标记）。
  不量脚本文本里有没有某个函数（那种断言恒真）；也不做像素比较、不计时。
* **画法不是数据**：脚本里的散点集合仍然在（`visible=False`），它的 `offsets` 与期望指纹逐字节相同——数据核对读的就是它。
  `_matches` 照 manifest 的口径（散点取 `offsets`、折线取 `xy`，同一个 `adf.digest`）逐项比对 `tpl.expected_fingerprints`。
* **阈值**：一条序列沿横轴的不同位置数 × 3 pt（`scatter(s=9)` 的圆点直径）≤ 坐标区的物理宽度（图宽 × 子图占比）才画圆点。
  宽度取脚本里 `dots_apart` 被调用那一刻量到的值（用例包一层记录，不另算）。
* 数据全是**人工合成的小表**（中性列名与取值），不含任何真实文件的内容。
* 反证：把 `dots_apart` 打成恒真 / 恒假（`NEUTRALISE`）后，「密时无圆点」与「疏时有圆点」两类断言各自变红；
  把「隐藏」换成「不画散点」后，指纹核对变红（说明核对确实靠那个看不见的散点）。
"""

from __future__ import annotations

import ast
import csv
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_propose as P,
    ai_data_template as tpl,
)

DOT = 3.0  # `scatter(s=9)` 的圆点直径（pt）
THICK, MID = 1.5, 0.75  # 内置默认规范的线宽预设：趋势线用最粗一档，密时退到第二档

# 在子进程里量：跑生成的脚本、取最后那张图。`NEUTRALISE`：`on` 恒真（反证）/ `off` 恒假（反证）/ `none` 不动。
_MEASURE = r"""
import glob, importlib, json, os, runpy, sys
sys.path.insert(0, sys.argv[2])
import matplotlib.pyplot as plt
name = os.path.basename(glob.glob(os.path.join(sys.argv[2], "tavotto_plot_*.py"))[0])[:-3]
tp = importlib.import_module(name)
calls = []
_orig = tp.dots_apart
mode = sys.argv[3]
def spy(xs, ax, diameter=3.0):
    r = _orig(xs, ax, diameter)
    calls.append({"distinct": len({x for x in xs if x == x}),
                  "width_pt": ax.get_position().width * ax.figure.get_figwidth() * 72.0})
    return True if mode == "on" else False if mode == "off" else r
tp.dots_apart = spy
runpy.run_path(sys.argv[1], run_name="__main__")
fig = plt.gcf(); fig.draw_without_rendering()
out = {"calls": calls, "axes": []}
for ax in fig.axes:
    out["axes"].append({
        "scatters": [{"label": c.get_label(), "visible": c.get_visible(), "offsets": c.get_offsets().tolist(),
                      "size": float(c.get_sizes()[0]), "alpha": c.get_alpha()} for c in ax.collections if len(c.get_offsets()) and len(c.get_sizes())],
        "lines": [{"label": l.get_label(), "lw": l.get_linewidth(), "marker": l.get_marker(),
                   "xy": l.get_xydata().tolist()} for l in ax.lines],
    })
print(json.dumps(out))
"""


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


def _series(n: int, k: int = 0, step: float = 1.0):
    return [round(10 + 3 * math.sin(i * step / 9 + k) + 0.01 * k * i, 4) for i in range(n)]


def _draw(
    tmp_path: Path,
    header,
    rows,
    answers,
    *,
    code="line_points",
    neutralise="none",
    large=False,
    monkeypatch=None,
):
    """生成脚本、真画、量图；同时用同一份表算期望指纹并逐项比对。返回 `{calls, axes, expected_ok, script, recipe}`。"""
    pytest.importorskip("matplotlib")
    if large:
        monkeypatch.setattr(adf, "SMALL_BYTES", 0)
    root = tmp_path / "proj"
    (root / "data").mkdir(parents=True, exist_ok=True)
    csv_path = root / "data" / "t.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    resp = P.propose(
        root, project="p", folder="data", render="lazy", understand=False, answers=answers
    )
    assert resp["kind"] == "candidates", resp
    it = next(i for i in resp["items"] if i["title_code"] == code)
    sess, item = P.get_item("p", resp["session"], it["id"])
    script = sess.dir / "tavotto_figures" / f"{item.stem}.py"
    proc = subprocess.run(
        [sys.executable, "-c", _MEASURE, str(script), str(script.parent), neutralise],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    vals = adf.inspect_data_source(csv_path, None, v2=True, allow_large=large)
    out["expected"] = tpl.expected_fingerprints(vals, item.recipe)
    out["script"] = script
    out["recipe"] = item.recipe
    return out


def _flat(points):
    return [v for pair in points for v in pair]


def _matches(m: dict, *, drop_hidden: bool = False) -> bool:
    """期望指纹里每一项都能在画出来的图上找到（标签相同、`offsets` / `xy` 的摘要相同）——数据核对读的就是这个，**不看可见与否**。
    `drop_hidden`：把不可见的散点当成没画（反证）。"""
    drawn = []
    for ax in m["axes"]:
        for s in ax["scatters"]:
            if drop_hidden and not s["visible"]:
                continue
            drawn.append((s["label"], "offsets", s["offsets"]))
        for ln in ax["lines"]:
            drawn.append((ln["label"], "xy", ln["xy"]))
    # 误差带没有散点也没有线，由 `test_ai_data_template.py` 过真 worker 核
    checked = [e for e in m["expected"] if "fill_axes" not in e]
    assert checked
    for e in checked:
        if not any(
            lab == e["label"]
            and part == e["part"]
            and adf.digest(_flat(pts), (len(pts), 2)) == e["digest"]
            for lab, part, pts in drawn
        ):
            return False
    return True


def _scatters(m):
    return [s for ax in m["axes"] for s in ax["scatters"]]


def _lines(m):
    return [ln for ax in m["axes"] for ln in ax["lines"]]


def _by_label(items, needle):
    return [i for i in items if needle in i["label"]]


# --------------------------------------------------------------------------- 疏 / 密
def test_sparse_series_keep_their_dots_and_line_width(tmp_path):
    n = 30
    rows = [[i, *(_series(n, k)[i] for k in range(3))] for i in range(n)]
    m = _draw(tmp_path, ["t", "a", "b", "c"], rows, {"x": "t", "y": ["a", "b", "c"]})
    sc = _scatters(m)
    assert len(sc) == 3 and all(s["visible"] and s["size"] == 9 for s in sc)
    assert all(ln["lw"] == THICK for ln in _lines(m))
    assert _matches(m)


def test_dense_series_draw_no_dots_and_a_finer_line(tmp_path):
    n = 576
    rows = [[i, *(_series(n, k, 0.3)[i] for k in range(3))] for i in range(n)]
    m = _draw(tmp_path, ["t", "a", "b", "c"], rows, {"x": "t", "y": ["a", "b", "c"]})
    sc = _scatters(m)
    # 散点集合仍在、点一个不少，只是不可见
    assert len(sc) == 3 and all(not s["visible"] and len(s["offsets"]) == n for s in sc)
    lines = _lines(m)
    assert len(lines) == 3 and all(ln["lw"] == MID and ln["marker"] == "None" for ln in lines)
    assert all(len(ln["xy"]) == n for ln in lines)
    assert _matches(m)  # 数据核对不变


def test_threshold_is_the_physical_width_over_the_dot_diameter(tmp_path):
    """边界：不同位置数 × 3 pt 恰好等于坐标区宽度时仍画，多一个就不画。宽度取脚本里 `dots_apart` 量到的那一个。"""

    def at(n, sub):
        rows = [[i, _series(n)[i]] for i in range(n)]
        return _draw(tmp_path / sub, ["t", "v"], rows, {"x": "t", "y": "v"})

    probe = at(20, "probe")
    width = probe["calls"][0]["width_pt"]
    assert 150 < width < 200  # 80 mm 单栏图 × 子图占比 0.775
    cap = math.floor(width / DOT)
    under, over = at(cap, "under"), at(cap + 1, "over")
    assert [s["visible"] for s in _scatters(under)] == [True]
    assert [s["visible"] for s in _scatters(over)] == [False]
    assert _lines(under)[0]["lw"] == THICK and _lines(over)[0]["lw"] == MID


# --------------------------------------------------------------------------- 各自按自己的点数判
def test_each_group_is_judged_by_its_own_point_count(tmp_path):
    rows = [[i, "sparse", _series(20)[i]] for i in range(20)]
    rows += [[i, "dense", _series(600, 1, 0.3)[i]] for i in range(600)]
    m = _draw(tmp_path, ["t", "grp", "v"], rows, {"x": "t", "y": "v", "group": "grp"})
    sp, de = _by_label(_scatters(m), "sparse"), _by_label(_scatters(m), "dense")
    assert len(sp) == 1 and sp[0]["visible"]
    assert len(de) == 1 and not de[0]["visible"]
    assert _by_label(_lines(m), "sparse")[0]["lw"] == THICK
    assert _by_label(_lines(m), "dense")[0]["lw"] == MID
    assert _matches(m)


def test_each_y_column_is_judged_by_its_own_finite_points(tmp_path):
    """两个 y 列同一张表：一列只有 20 行有值（其余空），一列 600 行都有——前者仍画圆点。"""
    n = 600
    a = _series(n, 0, 0.3)
    rows = [[i, a[i], (_series(n, 1)[i] if i % 30 == 0 else "")] for i in range(n)]
    m = _draw(
        tmp_path, ["t", "dense_y", "sparse_y"], rows, {"x": "t", "y": ["dense_y", "sparse_y"]}
    )
    dense, sparse = _by_label(_scatters(m), "dense_y"), _by_label(_scatters(m), "sparse_y")
    assert len(dense) == 1 and not dense[0]["visible"]
    assert len(sparse) == 1 and sparse[0]["visible"] and len(sparse[0]["offsets"]) == 20
    assert _matches(m)


def test_many_repeats_do_not_cover_the_summary_or_lose_outliers(tmp_path):
    """同一时点有大量观测，保留原坐标和极值。均值与散点指纹仍与原始数据一一吻合。"""
    rows = [[x, x + (r % 13) / 8] for x in range(30) for r in range(90)]
    rows[-1][-1] = -9
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"}, code="line_band")
    (dots,) = _scatters(m)
    assert dots["visible"] and 0 < dots["size"] < DOT**2
    assert 0 < dots["alpha"] < 1 and len(dots["offsets"]) == len(rows)
    assert dots["offsets"][-1] == [29, -9]
    assert _matches(m, drop_hidden=True)


def test_repeated_positions_do_not_crowd_horizontally(tmp_path):
    """同一横轴位置上的重复测量（均值线 + 带那一档）上下错开、不横向挤占：10 个位置 × 12 次重复仍画圆点。"""
    rows = [[x, _series(12, r)[x % 12] + x] for x in range(10) for r in range(12)]
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"}, code="line_band")
    sc = _scatters(m)
    assert len(sc) == 1 and len(sc[0]["offsets"]) == 120 and sc[0]["visible"]
    assert sc[0]["size"] == DOT**2 and sc[0]["alpha"] in (1, None)
    assert _matches(m)


# --------------------------------------------------------------------------- 分面 / 大表
def test_narrower_panels_hide_dots_sooner(tmp_path):
    """3 个分面时每个坐标区更窄：同样 45 个位置，单图仍画圆点、分面后不画。分组（颜色）列在前、分面列在后。"""
    n = 45
    one = [[i, f"grp{k}", _series(n, k)[i]] for k in range(2) for i in range(n)]
    m1 = _draw(tmp_path / "one", ["t", "grp", "v"], one, {"x": "t", "y": "v"})
    rows = [
        [i, f"grp{g}", f"run{k}", _series(n, 2 * k + g)[i]]
        for k in range(3)
        for g in range(2)
        for i in range(n)
    ]
    m3 = _draw(tmp_path / "three", ["t", "grp", "run", "v"], rows, {"x": "t", "y": "v"})
    assert len(m1["axes"]) == 1 and all(s["visible"] for s in _scatters(m1))
    s3 = _scatters(m3)
    assert len(m3["axes"]) == 3 and len(s3) == 6 and not any(s["visible"] for s in s3)
    assert all(ln["lw"] == MID for ln in _lines(m3))
    assert m3["calls"][0]["width_pt"] < m1["calls"][0]["width_pt"]
    assert _matches(m1) and _matches(m3)


def test_large_table_sampled_points_follow_the_same_rule(tmp_path, monkeypatch):
    """大表：画的是缩减后的点；密则同样不画圆点、核对仍对得上缩减后的那一批。"""
    n = 30000
    rows = [[i, round(math.sin(i / 700) + ((i * 7919) % 101) / 400, 4)] for i in range(n)]
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"}, large=True, monkeypatch=monkeypatch)
    assert "REDUCE = " in m["script"].read_text(encoding="utf-8")
    sc = _scatters(m)
    assert len(sc) == 1 and 100 < len(sc[0]["offsets"]) < n
    assert not sc[0]["visible"] and _lines(m)[0]["lw"] == MID
    assert _matches(m)


# --------------------------------------------------------------------------- 只动折线类；其它图的脚本不变
def test_only_lines_with_points_change_the_script_text(tmp_path):
    n = 40
    rows = [[i, _series(n)[i]] for i in range(n)]
    with_line = _draw(tmp_path / "a", ["t", "v"], rows, {"x": "t", "y": "v"})
    text = with_line["script"].read_text(encoding="utf-8")
    assert "visible=dots_apart(xs, ax)" in text or "visible=tp.dots_apart(xs, ax)" in text
    # 没有折线的趋势图（只有点）不带这个判断：`scatter` 的参数与此前逐字相同
    from tavotto.engine import ai_data_recipe as R

    lines = tpl._trend_layer_lines(
        R.Layer("points", "none", "main"), "points", [0.5, 0.75, 1.0, 1.5], with_line=False
    )
    assert not any("visible" in ln or "dots_apart" in ln for ln in lines)


# --------------------------------------------------------------------------- 生成脚本的 API 范围（matplotlib ≥ 3.8）
_SCATTER_KWARGS_3_8 = {
    "s",
    "color",
    "linewidths",
    "visible",
    "label",
}  # 都是 3.8 里 `Axes.scatter` / Artist 的参数
_FIGURE_CALLS_3_8 = {
    "get_position",
    "get_figwidth",
}  # `dots_apart` 用到的 Axes / Figure 方法（matplotlib 1.x 起就有）


def test_generated_dense_line_calls_stay_inside_the_matplotlib_3_8_api(tmp_path):
    n = 40
    rows = [[i, _series(n)[i]] for i in range(n)]
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"})
    tree = ast.parse(m["script"].read_text(encoding="utf-8"))
    scatter_calls = [
        c
        for c in ast.walk(tree)
        if isinstance(c, ast.Call)
        and isinstance(c.func, ast.Attribute)
        and c.func.attr == "scatter"
    ]
    assert scatter_calls
    for c in scatter_calls:
        assert {k.arg for k in c.keywords} <= _SCATTER_KWARGS_3_8
    # 公共模块里 `dots_apart` 只用上面那两个方法
    _name, data = tpl.runtime_module()
    mod = ast.parse(data.decode("utf-8"))
    fn = next(
        n_ for n_ in ast.walk(mod) if isinstance(n_, ast.FunctionDef) and n_.name == "dots_apart"
    )
    attrs = {a.attr for a in ast.walk(fn) if isinstance(a, ast.Attribute)}
    assert _FIGURE_CALLS_3_8 <= attrs and attrs <= _FIGURE_CALLS_3_8 | {"figure", "width"}
    assert not re.search(
        r"\b(get_layout_engine|set_layout_engine|get_tightbbox)\b", ast.unparse(fn)
    )


# --------------------------------------------------------------------------- 反证
def test_counter_proof_without_the_rule_dense_dots_come_back(tmp_path):
    """把判断打成恒真：密的图又有圆点、线又回到最粗——「密时无圆点」那几条断言量的确实是这条规则。"""
    n = 576
    rows = [[i, _series(n, 0, 0.3)[i]] for i in range(n)]
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"}, neutralise="on")
    assert [s["visible"] for s in _scatters(m)] == [True]
    assert _lines(m)[0]["lw"] == THICK


def test_counter_proof_a_rule_that_always_hides_breaks_the_sparse_case(tmp_path):
    n = 30
    rows = [[i, _series(n)[i]] for i in range(n)]
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"}, neutralise="off")
    assert [s["visible"] for s in _scatters(m)] == [False]  # 疏的图被误藏——「疏时有圆点」那条会红


def test_counter_proof_dropping_the_scatter_would_fail_the_data_check(tmp_path):
    """如果「不画圆点」做成不画散点，期望指纹里的 `offsets` 就找不到——数据核对会变成不一致。所以脚本只把它设成不可见。"""
    n = 576
    rows = [[i, _series(n, 0, 0.3)[i]] for i in range(n)]
    m = _draw(tmp_path, ["t", "v"], rows, {"x": "t", "y": "v"})
    assert any(e["part"] == "offsets" for e in m["expected"])
    assert _matches(m)
    assert not _matches(m, drop_hidden=True)
