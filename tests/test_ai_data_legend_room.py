"""数据出图：图例多时不把绘图区挤扁（ADR 0178 修订 2026-12-04，`ai_data_template.relieve_legend`）。

判据的主语：

* **量的对象**：生成脚本**跑完之后**的图——坐标区占画布高度的比例、图例的外接框与画布 / 各坐标区的关系、纵轴标题的字号、图例条目数。
  不量脚本文本里有没有某个函数（那种断言恒真）。
* **量的时刻**：脚本自己的最后一步（`fit_fonts`）之后；用例用真 matplotlib（Agg）真画，不 sleep。
* **「放得下就不动」**：图例少、挪到图外后坐标区仍够高的图，画布大小与图例位置（仍在坐标区正上方）都不变；逐像素对比在 PR 说明里（评测与合成语料前后各一批）。
* 数据全是**人工合成的小表**（列名、取值都是中性的），不含任何真实文件的内容。
* 反证：把 `relieve_legend` 打成空操作（`_NEUTRALISED`）后，下面「不挤扁」的几条变红（`test_counter_proof_*`）。
"""

from __future__ import annotations

import copy
import csv
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import ai_data_propose as P, profiles

#: 与 `relieve_legend` 的 `least` 同值：绘图区高度占画布高度的下限
LEAST = 0.40
STAGES = ["warm_up", "ramp_up", "plateau_hold", "ramp_down", "cool_off", "diagnostic_run"]

# 在子进程里量：跑生成的脚本、取最后那张图。`NEUTRALISE` 为真时先把 `relieve_legend` 换成空操作（反证用）
_MEASURE = r"""
import importlib, json, runpy, sys
sys.path.insert(0, sys.argv[2])
import matplotlib.pyplot as plt
if sys.argv[3] in ("1", "2"):
    import glob, os
    name = os.path.basename(glob.glob(os.path.join(sys.argv[2], "tavotto_plot_*.py"))[0])[:-3]
    tp = importlib.import_module(name)
    if sys.argv[3] == "1":
        tp.relieve_legend = lambda fig, ax, floor=None, least=0.4, max_width=None: ax
    else:  # 只去掉宽度上限（反证：没有上限时带期刊规范的图也会被加宽到超出）
        _orig = tp.fit_fonts
        tp.fit_fonts = lambda fig, floor=None, step=0.5, max_width=None: _orig(fig, floor, step)
runpy.run_path(sys.argv[1], run_name="__main__")
fig = plt.gcf(); fig.draw_without_rendering()
W, H = fig.bbox.width, fig.bbox.height
axes = [a for a in fig.axes]
legs = [(a, a.get_legend()) for a in axes if a.get_legend() is not None]
out = {
    "size_in": list(fig.get_size_inches()), "canvas": [W, H],
    "axes": [[a.bbox.x0, a.bbox.y0, a.bbox.x1, a.bbox.y1] for a in axes],
    "ylabel_size": axes[0].yaxis.label.get_fontsize(),
    "legends": [],
}
for a, leg in legs:
    b = leg.get_window_extent()
    out["legends"].append({
        "box": [b.x0, b.y0, b.x1, b.y1],
        "texts": [t.get_text() for t in leg.get_texts() if t.get_text().strip()],
        "size": min(t.get_fontsize() for t in leg.get_texts()),
    })
print(json.dumps(out))
"""


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    yield
    P.reset_for_tests()


def _trend_table(groups: list[str], ys: list[str], facets: list[str] | None = None, steps=20):
    header = ["time_ps", "stage"] if not facets else ["time_ps", "stage", "run"]
    header += ys
    rows = []
    for f in facets or [None]:
        for gi, g in enumerate(groups):
            for t in range(steps):
                row = [t, g] + ([f] if f else [])
                row += [
                    round(100 * (i + 1) + 3 * t + 11 * gi + (t * 7 + gi) % 5, 3)
                    for i in range(len(ys))
                ]
                rows.append(row)
    return header, rows


def _script(
    tmp_path: Path, header, rows, *, answers=None, font_range=None, code="line_points", spec=None
):
    root = tmp_path / "proj"
    (root / "data").mkdir(parents=True, exist_ok=True)
    with open(root / "data" / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    kw = {"font_range": font_range} if font_range is not None else {}
    if spec is not None:
        kw["spec"] = spec
    resp = P.propose(
        root, project="p", folder="data", render="lazy", understand=False, answers=answers, **kw
    )
    assert resp["kind"] == "candidates", resp
    it = next(i for i in resp["items"] if i["title_code"] == code)
    sess, item = P.get_item("p", resp["session"], it["id"])
    return sess.dir / "tavotto_figures" / f"{item.stem}.py"


def _measure(script: Path, tmp_path: Path, neutralise: bool | str = False) -> dict:
    pytest.importorskip("matplotlib")
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            _MEASURE,
            str(script),
            str(script.parent),
            ("2" if neutralise == "cap" else "1") if neutralise else "0",
        ],
        cwd=script.parent,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _share(m: dict) -> float:
    x0, y0, x1, y1 = m["axes"][0]
    return (y1 - y0) / m["canvas"][1]


def _boxes_apart(a, b) -> bool:
    return a[2] <= b[0] + 1 or b[2] <= a[0] + 1 or a[3] <= b[1] + 1 or b[3] <= a[1] + 1


def _legend_clear(m: dict) -> bool:
    """每个图例都在画布里、且与每个坐标区的外接框都不相交。"""
    W, H = m["canvas"]
    for leg in m["legends"]:
        b = leg["box"]
        if b[0] < -1 or b[1] < -1 or b[2] > W + 1 or b[3] > H + 1:
            return False
        if not all(_boxes_apart(b, ax) for ax in m["axes"]):
            return False
    return True


YS3 = ["mobile_temperature_K", "carbon_temperature_K", "titanium_temperature_K"]
FACET_GROUPS = [
    f"{n}_condition_label"
    for n in ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel")
]
LONG_GROUPS = [f"{g}_extended_label" for g in STAGES]


def _eval_shaped(tmp_path):
    """评测里的形状：6 个阶段按颜色分组、3 条纵轴按线型（图例 9 行）。"""
    header, rows = _trend_table(LONG_GROUPS, YS3)
    return _script(tmp_path, header, rows, answers={"y": YS3, "x": "time_ps"})


def test_many_entries_keep_the_plot_area_tall(tmp_path):
    m = _measure(_eval_shaped(tmp_path), tmp_path)
    assert _share(m) >= LEAST
    assert _legend_clear(m)
    # 条目数 = 分组数 + 纵轴数（颜色一组、线型一组），一条不丢
    assert len(m["legends"]) == 1 and len(m["legends"][0]["texts"]) == len(LONG_GROUPS) + len(YS3)
    # 纵轴标题不因图例缩小：仍是脚本给的字号（9 pt），远在可读下限之上
    assert m["ylabel_size"] >= 6.0


def test_widened_canvas_keeps_the_axes_size(tmp_path):
    """图例挪到右侧时坐标区大小保持：画布只在宽度上多出一个图例，高度不变。"""
    script = _eval_shaped(tmp_path)
    m = _measure(script, tmp_path)
    base = _measure(_script_no_legend(tmp_path / "plain"), tmp_path / "plain")
    assert m["size_in"][1] == pytest.approx(base["size_in"][1])
    assert m["size_in"][0] > base["size_in"][0]
    ax_w, base_w = m["axes"][0][2] - m["axes"][0][0], base["axes"][0][2] - base["axes"][0][0]
    assert ax_w == pytest.approx(base_w, rel=0.12)


def _script_no_legend(tmp_path: Path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    header, rows = _trend_table(["only_stage"], YS3[:1])
    return _script(tmp_path, header, rows, answers={"y": YS3[0], "x": "time_ps"})


def test_facets_put_the_legend_beside_the_last_panel(tmp_path):
    """多个子图：图例随最右边那一格走，不压在别的子图上，也不把第一格撑宽。"""
    header, rows = _trend_table(
        FACET_GROUPS,
        YS3,
        ["cond_a", "cond_b"],
    )
    # 分组（颜色）在前、分面在后：表头里 stage 在 run 之前
    script = _script(tmp_path, header, rows, answers={"y": YS3, "x": "time_ps"})
    m = _measure(script, tmp_path)
    assert len(m["axes"]) == 2
    assert _share(m) >= LEAST
    assert _legend_clear(m)
    assert len(m["legends"][0]["texts"]) == len(FACET_GROUPS) + len(YS3)
    widths = [a[2] - a[0] for a in m["axes"]]
    assert widths[0] == pytest.approx(widths[1], rel=0.05)  # 两格一样宽（共用 y 的并排子图）
    assert m["legends"][0]["box"][0] >= m["axes"][1][2]  # 图例在最右边那格的右侧


def test_fits_already_means_untouched(tmp_path):
    """4 个分组、一条纵轴：图例放得下（图内），画布大小不变；3 个分组 × 一条线也不换摆法。"""
    header, rows = _trend_table(["warm_up", "plateau", "cool_off", "hold"], YS3[:1])
    m = _measure(_script(tmp_path, header, rows, answers={"y": YS3[0], "x": "time_ps"}), tmp_path)
    assert m["size_in"] == pytest.approx([3.1496062992125986, 2.362204724409449])
    assert _share(m) >= LEAST


def test_above_stays_above_when_the_plot_is_tall_enough(tmp_path):
    """6 个分组、一条纵轴、名字短：图例在坐标区上方排成两列，坐标区仍占画布一半以上——不换摆法。"""
    header, rows = _trend_table(STAGES, YS3[:1])
    m = _measure(_script(tmp_path, header, rows, answers={"y": YS3[0], "x": "time_ps"}), tmp_path)
    assert m["size_in"] == pytest.approx([3.1496062992125986, 2.362204724409449])
    assert m["legends"][0]["box"][1] >= m["axes"][0][3] - 1  # 图例在坐标区上缘之上
    assert _share(m) >= LEAST


def test_legend_font_never_below_the_floor(tmp_path):
    """给了期刊字号范围：图例字号不低于期刊下限（右侧摆法只在名字特别长时才退字号，且不低于下限）。"""
    header, rows = _trend_table(
        [f"{g}_with_a_really_really_long_descriptive_condition_name" for g in STAGES], YS3
    )
    script = _script(
        tmp_path, header, rows, answers={"y": YS3, "x": "time_ps"}, font_range=(6.0, 8.0)
    )
    m = _measure(script, tmp_path)
    assert _share(m) >= LEAST
    assert _legend_clear(m)
    assert m["legends"][0]["size"] >= 6.0
    assert m["ylabel_size"] >= 6.0


def test_counter_proof_without_relief_the_plot_is_squashed(tmp_path):
    """反证：`relieve_legend` 打成空操作，同一张图的坐标区就回到被挤扁的样子（占比远低于下限），上面几条的前提才不是空转。"""
    m = _measure(_eval_shaped(tmp_path), tmp_path, neutralise=True)
    assert _share(m) < LEAST
    assert m["size_in"] == pytest.approx([3.1496062992125986, 2.362204724409449])


def test_counter_proof_without_relief_facets_are_squashed(tmp_path):
    header, rows = _trend_table(
        FACET_GROUPS,
        YS3,
        ["cond_a", "cond_b"],
    )
    m = _measure(
        _script(tmp_path, header, rows, answers={"y": YS3, "x": "time_ps"}),
        tmp_path,
        neutralise=True,
    )
    assert _share(m) < LEAST


def test_a_tiny_figure_whose_top_legend_squashes_the_plot_moves_right():
    """57 mm 宽的小图：三个条目的图例放在上方会把坐标区压到画布高度四成以下，换到右侧（画布加宽、图例在坐标区右边、不压数据）。"""
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import warnings

    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    from tavotto.engine import ai_data_template as tpl

    with plt.rc_context({"font.size": 9, "legend.fontsize": 9}), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fig, ax = plt.subplots(figsize=(57 / 25.4, 57 / 25.4 * 0.75))
        for k, start in enumerate((46.0, 58.0, 71.0)):
            xs = [start + 1.2 * i for i in range(8)]
            ax.step(xs, [(i + 1) / 8 for i in range(8)], where="post", color=f"C{k}")
        names = ("control", "low", "high")
        ax.legend(handles=[Patch(facecolor=f"C{k}", label=n) for k, n in enumerate(names)])
        fig.tight_layout()
        width = fig.get_size_inches()[0]
        tpl.fit_fonts(fig)
        fig.draw_without_rendering()
        leg = ax.get_legend()
        box = leg.get_window_extent()
        assert fig.get_size_inches()[0] > width  # 画布加宽
        assert box.x0 >= ax.bbox.x1 - 1 and box.x1 <= fig.bbox.x1 + 1  # 在坐标区右侧、画布内
        assert not tpl.legend_hits_data(ax, leg)
        assert ax.bbox.height / fig.bbox.height >= LEAST
        assert [t.get_text() for t in leg.get_texts()] == list(names)
        plt.close("all")


def _journal(single_mm: float, double_mm: float) -> dict:
    """期刊中性底 + 这本「期刊」写了的图宽与字号范围（前端按画布绑定解析出来交给后端的就是这种并好的规范）。"""
    spec = copy.deepcopy(profiles.load("journal-base-v1"))
    spec["widths_mm"] = {
        "single": single_mm,
        "double": double_mm,
        "tolerance_mm": 0.5,
        "allow_custom": True,
    }
    spec["min_effective_font_size_pt"] = 6.0
    spec["max_font_size_pt"] = 8.0
    return spec


FONT = (6.0, 8.0)


def _capped(tmp_path, single=60.0, double=90.0, neutralise=False):
    header, rows = _trend_table(LONG_GROUPS, YS3)
    script = _script(
        tmp_path,
        header,
        rows,
        answers={"y": YS3, "x": "time_ps"},
        spec=_journal(single, double),
        font_range=FONT,
    )
    return _measure(script, tmp_path, neutralise)


def test_with_a_journal_spec_the_canvas_never_exceeds_the_widest_width(tmp_path):
    """期刊规范写了最宽 90 mm（双栏）：图例要换到右侧，也只能加宽到 90 mm 以内；坐标区让出之后仍放不下就退回上方并退字号（不低于期刊下限 6 pt）。"""
    cap_px = 90.0 / 25.4 * 100  # fig.dpi = 100
    m = _capped(tmp_path)
    assert m["canvas"][0] <= cap_px + 1
    assert _legend_clear(m)
    assert m["legends"][0]["size"] >= 6.0 and m["ylabel_size"] >= 6.0
    assert len(m["legends"][0]["texts"]) == len(LONG_GROUPS) + len(YS3)


def test_a_roomy_spec_stays_within_its_width_and_keeps_the_plot_tall(tmp_path):
    cap_px = 183.0 / 25.4 * 100
    m = _capped(tmp_path, single=89.0, double=183.0)
    assert m["canvas"][0] <= cap_px + 1
    assert _share(m) >= LEAST and _legend_clear(m)
    assert m["legends"][0]["size"] >= 6.0


def test_without_a_spec_nothing_changes(tmp_path):
    """不带规范（内置默认）：不设上限，与上一版相同——同一张表照旧加宽到 80 mm 之外。"""
    m = _measure(_eval_shaped(tmp_path), tmp_path)
    assert m["canvas"][0] > 90.0 / 25.4 * 100
    assert _share(m) >= LEAST and _legend_clear(m)


def test_counter_proof_without_the_cap_the_narrow_spec_is_exceeded(tmp_path):
    """反证：去掉宽度上限（`fit_fonts` 不收 `max_width`），同一张带窄规范的图被加宽到超出 90 mm。"""
    m = _capped(tmp_path, neutralise="cap")
    assert m["canvas"][0] > 90.0 / 25.4 * 100 + 1


def test_when_even_the_capped_width_cannot_hold_the_legend_it_falls_back_to_above(tmp_path):
    """上限只比原画布宽一点（65 mm）：右侧放不下（坐标区让出后太窄），退回图例在上方；画布仍不超过上限、图例在画布内、字号不低于期刊下限。"""
    cap_px = 65.0 / 25.4 * 100
    m = _capped(tmp_path, single=60.0, double=65.0)
    assert m["canvas"][0] <= cap_px + 1
    assert _legend_clear(m)
    assert m["legends"][0]["box"][1] >= m["axes"][0][3] - 1  # 在坐标区上方
    assert m["legends"][0]["size"] >= 6.0


LONG_NAMES = (
    "normal · % of cells with indicated ER morphology",
    "abnormal · % of cells with indicated ER morphology",
)


def _long_named_figure(max_width=None):
    """两条很长的图例名、几个要斜放的类别名：图例比坐标区宽，坐标区一开始却仍占画布四成以上。返回 (画布 px, 坐标区框, 图例框, 图例字号)。"""
    matplotlib = pytest.importorskip("matplotlib")
    matplotlib.use("Agg")
    import warnings

    import matplotlib.pyplot as plt

    from tavotto.engine import ai_data_template as tpl

    with plt.rc_context({"font.size": 8, "legend.fontsize": 8}), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fig, ax = plt.subplots(figsize=(80 / 25.4, 60 / 25.4))
        for k, name in enumerate(LONG_NAMES):
            ax.plot(range(6), [90 - 80 * ((i + k) % 2) for i in range(6)], "o", label=name)
        ax.set_xticks(range(6))
        ax.set_xticklabels(["WT", "DKO", *(f"DKO+ATL1_{s}" for s in ("a", "S398Y", "N440T", "P"))])
        ax.legend(frameon=False)
        fig.tight_layout()
        tpl.build_legend(ax, outside=True)
        tpl.fit_fonts(fig, None if max_width is None else 6.0, max_width=max_width)
        fig.draw_without_rendering()
        leg = ax.get_legend()
        out = (
            fig.bbox.frozen(),
            ax.bbox.frozen(),
            leg.get_window_extent().frozen(),
            leg.get_texts()[0].get_fontsize(),
        )
        assert [t.get_text() for t in leg.get_texts()] == list(LONG_NAMES)
        plt.close("all")
    return out


def test_long_names_neither_leave_the_canvas_nor_squeeze_the_plot():
    """图例比坐标区宽：每排一次版坐标区就再让出一截，最后缩成一条。换到右侧后坐标区保持宽度、图例整条在画布里。"""
    canvas, plot, box, size = _long_named_figure()
    assert plot.width / canvas.width >= LEAST and plot.height / canvas.height >= LEAST
    assert box.x0 >= plot.x1 - 1 and box.x1 <= canvas.x1 + 1
    assert size >= 6.0


def test_long_names_under_a_width_cap_stay_inside_the_canvas():
    """期刊写了图宽、右侧放不下：图例留在上方，退字号到不低于下限；画布不超过上限。"""
    cap = 84 / 25.4
    canvas, plot, _box, size = _long_named_figure(max_width=cap)
    assert canvas.width <= cap * 100 + 1
    assert size >= 6.0 and plot.width / canvas.width >= LEAST
