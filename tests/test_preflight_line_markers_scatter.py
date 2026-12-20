"""「曲线全都没有 marker」（`palette-line-markers`）把同色同数据的散点系列当作这条线的 marker（#2862）。

数据出图的「点 + 折线」把线和点画成两个元素：`曲线 line | control`（marker=None）+ `散点 points | control`。
判据以前只看曲线自己的 `marker` 属性，于是每条曲线都画了点仍然报「全都没有 marker」。
真 worker 的事实（颜色、可见性、数据指纹）逐项由 matplotlib 量出来，再交给 `preflight.run`；
每个「不抵消」的边界都配了会抵消的对照，去掉对应守卫用例就会翻。
两侧求值器的手写向量在 `tests/golden/preflight_vectors.json` 的 `line-markers-*`。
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

RULE = "palette-line-markers"

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    xs = [0, 1, 2, 3, 4]
    a = [0.1, 0.3, 0.2, 0.5, 0.6]
    b = [0.2, 0.2, 0.4, 0.3, 0.7]
    ax.plot(xs, a, color="#0072b2", label="a")
    ax.plot(xs, b, color="#d55e00", label="b")
%s
    fig.savefig("F.pdf")
"""

# 每个用例是追加在两条曲线之后的代码；True = 应当仍然报（点没有抵消「没有 marker」）
CASES = {
    "same_color_same_data": (
        'ax.scatter(xs, a, color="#0072b2", s=9)\nax.scatter(xs, b, color="#d55e00", s=9)',
        False,
    ),
    "case_insensitive_color": (
        'ax.scatter(xs, a, color="#0072B2", s=9)\nax.scatter(xs, b, color="#D55E00", s=9)',
        False,
    ),
    "only_one_line_has_dots": ('ax.scatter(xs, a, color="#0072b2", s=9)', False),
    "other_color": (
        'ax.scatter(xs, a, color="#009e73", s=9)\nax.scatter(xs, b, color="#cc79a7", s=9)',
        True,
    ),
    "shifted_values_same_count": (
        'ax.scatter(xs, [v + 0.05 for v in a], color="#0072b2", s=9)\nax.scatter(xs, [v + 0.05 for v in b], color="#d55e00", s=9)',
        False,
    ),
    "fewer_points": (
        'ax.scatter(xs[:3], a[:3], color="#0072b2", s=9)\nax.scatter(xs[:3], b[:3], color="#d55e00", s=9)',
        True,
    ),
    "hidden_dots": (
        'ax.scatter(xs, a, color="#0072b2", s=9, visible=False)\nax.scatter(xs, b, color="#d55e00", s=9, visible=False)',
        True,
    ),
    "transparent_dots": (
        'ax.scatter(xs, a, color="#0072b2", s=9, alpha=0.0)\nax.scatter(xs, b, color="#d55e00", s=9, alpha=0.0)',
        True,
    ),
    "no_dots": ("", True),
}
# `shifted_values_same_count`：同色、点数相同、数值不同——指纹摘要不同但有限坐标数相同。曲线遇缺失值会断开，
# 摘要里留着 NaN 行而散点没有，所以只能退一步认「有限坐标数相同」；判据不比较数值，这里钉住这个已知的取舍


def _manifest(tmp: Path, name: str, source: str) -> dict:
    (tmp / f"{name}.py").write_text(source, encoding="utf-8")
    w = pool.one_shot(f"{name}.py", str(tmp), "main")
    try:
        w.ensure_built()
        return w.override("F", [])["manifest"]
    finally:
        pool.discard(w)


def _reported(manifest: dict) -> list[dict]:
    issues = preflight.run(_spec(manifest), profiles.load("lab-publication-v1"))
    return [i for i in issues if i["id"] == RULE]


@pytest.mark.parametrize("name", sorted(CASES))
def test_a_matching_scatter_series_counts_as_the_lines_marker(tmp_path, name):
    body, reported = CASES[name]
    indented = "\n".join("    " + ln for ln in body.splitlines()) if body else ""
    manifest = _manifest(tmp_path, name, SCRIPT % indented)
    assert bool(_reported(manifest)) is reported, name


def test_the_data_figure_points_plus_line_is_not_reported(tmp_path):
    """用户复现：growth.csv 出「点 + 折线」，两条曲线的点都画了，不该再报。"""
    rows = ["time_h,control,treated"] + [
        f"{t},{0.05 + t * 0.01},{0.04 + t * 0.008}" for t in range(0, 26, 2)
    ]
    (tmp_path / "growth.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    profile = adf.profile_folder(tmp_path)
    (entry,) = [t for t in profile.tables if t.path == "growth.csv"]
    recipe = recipe_mod.FigureRecipe.from_dict(
        {
            "table": "growth.csv",
            "family": "trend",
            "layers": [{"mark": "line"}, {"mark": "points", "summary": "none", "role": "overlay"}],
            "y": ["control", "treated"],
            "x": "time_h",
            "why": "说明",
        }
    )
    rendered = tpl.render_recipe_script(entry, recipe, data_rel="growth.csv", stem="growth_figure")
    (tmp_path / "growth_figure.py").write_text(rendered.script, encoding="utf-8")
    (tmp_path / rendered.runtime_name).write_bytes(rendered.runtime)
    w = pool.one_shot("growth_figure.py", str(tmp_path), "main")
    try:
        w.ensure_built()
        manifest = w.override("growth_figure", [])["manifest"]
    finally:
        pool.discard(w)
    roles = [el["role"] for el in manifest["elements"]]
    assert roles.count("line") == 2 and roles.count("scatter") == 2  # 事实前提：线和点是分开的元素
    assert _reported(manifest) == []
