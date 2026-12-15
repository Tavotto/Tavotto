"""V-018「画着数据、刻度是数字的坐标轴没有标题」（`axis-label-missing`）：真 worker 的事实 + 同一条规则（#2861）。

手写的 golden 向量（`tests/golden/preflight_vectors.json` 的 `axis-label-*`）只证明两个求值器对同一份 manifest 结论一致；
这里证明**事实本身**来自真实 matplotlib：坐标轴标题元素（空标题不登记）、刻度文字、共享轴 `peers` 都从真 worker 量出来，
再交给 `preflight.run`。每个「不报」的边界都配了会报的对照；数据出图模板按 growth.csv 的配方真跑一遍。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_recipe as recipe_mod,
    ai_data_template as tpl,
    pool,
    preflight,
    profiles,
)
from tests.test_preflight_bar_baseline import _spec

RULE = "axis-label-missing"

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

HEAD = """\
import matplotlib.pyplot as plt


def main():
"""

# 每个用例是 main() 的函数体；值是应当报出的方向（按 gid 顺序），空 = 不报
CASES = {
    "titled_both": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_xlabel("time (h)")\nax.set_ylabel("OD600 (a.u.)")',
        [],
    ),
    "y_missing": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_xlabel("time (h)")',
        ["axisLabelMissingY"],
    ),
    "x_missing": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_ylabel("OD600 (a.u.)")',
        ["axisLabelMissingX"],
    ),
    "both_missing_y_first": (
        "fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])",
        ["axisLabelMissingY"],
    ),
    "empty_string_title_is_missing": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_xlabel("time (h)")\nax.set_ylabel("")',
        ["axisLabelMissingY"],
    ),
    "categorical_bar_x": (
        'fig, ax = plt.subplots()\nax.bar(["WT", "KO", "OE"], [3, 5, 4])\nax.set_ylabel("count")',
        [],
    ),
    # 分组的图整张不报（用户 12-14 裁决）：类别轴一根就够，两根轴都不判
    "categorical_bar_y_missing_grouped_no_report": (
        'fig, ax = plt.subplots()\nax.bar(["WT", "KO", "OE"], [3, 5, 4])',
        [],
    ),
    "grouped_boxplot_no_report": (
        'fig, ax = plt.subplots()\nax.boxplot([[1, 2, 3, 4], [2, 3, 4, 8]], tick_labels=["A", "B"])',
        [],
    ),
    "grouped_violin_no_report": (
        'fig, ax = plt.subplots()\nax.violinplot([[1, 2, 3, 4], [2, 3, 4, 8]])\nax.set_xticks([1, 2], ["A", "B"])',
        [],
    ),
    "year_axis": (
        'fig, ax = plt.subplots()\nax.plot([2018, 2019, 2020, 2021], [1, 2, 4, 3])\nax.set_xticks([2018, 2019, 2020, 2021])\nax.set_ylabel("papers")',
        [],
    ),
    "log_axis_missing": (
        'fig, ax = plt.subplots()\nax.plot([1, 2, 3], [10, 1000, 100000])\nax.set_yscale("log")\nax.set_xlabel("n")',
        ["axisLabelMissingY"],
    ),
    "shared_y_one_titled": (
        'fig, axs = plt.subplots(1, 2, sharey=True)\naxs[0].plot([0, 5, 10], [1, 2, 4])\naxs[1].plot([0, 5, 10], [2, 3, 1])\naxs[0].set_ylabel("OD600 (a.u.)")\naxs[0].set_xlabel("time (h)")\naxs[1].set_xlabel("time (h)")',
        [],
    ),
    "shared_y_none_titled_once": (
        'fig, axs = plt.subplots(1, 2, sharey=True)\naxs[0].plot([0, 5, 10], [1, 2, 4])\naxs[1].plot([0, 5, 10], [2, 3, 1])\naxs[0].set_xlabel("time (h)")\naxs[1].set_xlabel("time (h)")',
        ["axisLabelMissingY"],
    ),
    "shared_x_stacked": (
        'fig, axs = plt.subplots(2, 1, sharex=True)\naxs[0].plot([0, 5, 10], [1, 2, 4])\naxs[1].plot([0, 5, 10], [2, 3, 1])\naxs[0].set_ylabel("a (a.u.)")\naxs[1].set_ylabel("b (a.u.)")\naxs[1].set_xlabel("time (h)")',
        [],
    ),
    # Codex P2：sharex 时只有底下一格画 x 刻度，两格都没有 x 标题也要报（代表只从满足条件的成员里挑）
    "shared_x_stacked_none_titled": (
        'fig, axs = plt.subplots(2, 1, sharex=True)\naxs[0].plot([0, 5, 10], [1, 2, 4])\naxs[1].plot([0, 5, 10], [2, 3, 1])\naxs[0].set_ylabel("a (a.u.)")\naxs[1].set_ylabel("b (a.u.)")',
        ["axisLabelMissingX"],
    ),
    "unshared_second_panel": (
        'fig, axs = plt.subplots(1, 2)\naxs[0].plot([0, 5, 10], [1, 2, 4])\naxs[1].plot([0, 5, 10], [2, 3, 1])\naxs[0].set_ylabel("a (a.u.)")\naxs[0].set_xlabel("time (h)")\naxs[1].set_xlabel("time (h)")',
        ["axisLabelMissingY"],
    ),
    "image_only": ("fig, ax = plt.subplots()\nax.imshow([[0, 1], [2, 3]])", []),
    "ticks_hidden": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_xlabel("time (h)")\nax.set_yticks([])',
        [],
    ),
    "twin_axes_second_untitled": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_xlabel("time (h)")\nax.set_ylabel("OD600 (a.u.)")\ntw = ax.twinx()\ntw.plot([0, 5, 10], [100, 200, 400])',
        ["axisLabelMissingY"],
    ),
    "inset_untitled": (
        'fig, ax = plt.subplots()\nax.plot([0, 5, 10], [1, 2, 4])\nax.set_xlabel("time (h)")\nax.set_ylabel("OD600 (a.u.)")\nin_ax = ax.inset_axes([0.5, 0.5, 0.4, 0.4])\nin_ax.plot([0, 1, 2], [0, 1, 4])',
        [],
    ),
}


def _manifest(tmp: Path, name: str, body: str) -> dict:
    source = (
        HEAD + "".join(f"    {ln}\n" for ln in body.splitlines()) + '    fig.savefig("F.pdf")\n'
    )
    (tmp / f"{name}.py").write_text(source, encoding="utf-8")
    w = pool.one_shot(f"{name}.py", str(tmp), "main")
    try:
        w.ensure_built()
        return w.override("F", [])["manifest"]
    finally:
        pool.discard(w)


def _reported(manifest: dict) -> list[str]:
    issues = preflight.run(_spec(manifest), profiles.load("lab-publication-v1"))
    return [i["message"]["key"] for i in issues if i["id"] == RULE]


@pytest.mark.parametrize("name", sorted(CASES))
def test_axis_title_judgement_on_real_figures(tmp_path, name):
    body, want = CASES[name]
    assert _reported(_manifest(tmp_path, name, body)) == want, name


def test_a_rule_hit_names_the_axes_and_is_only_a_suggestion(tmp_path):
    manifest = _manifest(tmp_path, "hit", CASES["unshared_second_panel"][0])
    issues = [
        i
        for i in preflight.run(_spec(manifest), profiles.load("lab-publication-v1"))
        if i["id"] == RULE
    ]
    assert [i["gids"] for i in issues] == [["axes_1"]]
    assert issues[0]["severity"] == "suggestion"


def _render_growth(tmp: Path, y: list[str], header: str) -> tuple[str, dict]:
    rows = [header] + [f"{t},{0.05 + t * 0.01},{0.04 + t * 0.008}" for t in range(0, 26, 2)]
    (tmp / "growth.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    profile = adf.profile_folder(tmp)
    (entry,) = [t for t in profile.tables if t.path == "growth.csv"]
    recipe = recipe_mod.FigureRecipe.from_dict(
        {
            "table": "growth.csv",
            "family": "trend",
            "layers": [{"mark": "line"}, {"mark": "points", "summary": "none", "role": "overlay"}],
            "y": y,
            "x": "time_h",
            "why": "说明",
        }
    )
    rendered = tpl.render_recipe_script(entry, recipe, data_rel="growth.csv", stem="growth_figure")
    (tmp / "growth_figure.py").write_text(rendered.script, encoding="utf-8")
    (tmp / rendered.runtime_name).write_bytes(rendered.runtime)
    w = pool.one_shot("growth_figure.py", str(tmp), "main")
    try:
        w.ensure_built()
        return rendered.script, w.override("growth_figure", [])["manifest"]
    finally:
        pool.discard(w)


def test_the_data_figure_without_a_shared_quantity_is_reported_on_the_y_axis(tmp_path):
    """用户复现：growth.csv（time_h, control, treated）出「点 + 折线」：没有共同量名也没有单位，纵轴标题留空——问题栏要报，横轴有标题不报。"""
    script, manifest = _render_growth(tmp_path, ["control", "treated"], "time_h,control,treated")
    assert "YLABEL = ''" in script
    assert _reported(manifest) == ["axisLabelMissingY"]


def test_the_data_figure_never_writes_a_bare_unit_as_the_y_title(tmp_path):
    """同单位（列名后缀 `_mM`）但没有共同量名：照 12-08 的口径留空，不写单位 `(mM)`；留空的轴由问题栏报。"""
    script, manifest = _render_growth(
        tmp_path, ["control_mM", "treated_mM"], "time_h,control_mM,treated_mM"
    )
    assert "YLABEL = ''" in script
    assert _reported(manifest) == ["axisLabelMissingY"]
