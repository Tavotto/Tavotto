"""小图示照画的那份事实（`element.glyph`）说的是图上的样子。

坏掉之后会怎样：空心散点画成实心圆、只有标记的图例项多出一条横线、方块散点的图例画成一条色块。
这里只看引擎说了什么；界面照不照它画由 `web/src/components/inspector/glyphMark.test.tsx` 看护。
"""

import pytest

from tavotto.engine import pool

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

LIBRARY = """\
import matplotlib.pyplot as plt


def main():
    fig, ax = plt.subplots()
    ax.plot([0, 1], [0, 1], color="#112233", lw=2, ls="--", label="plain")
    ax.plot([0, 1], [1, 2], ls="None", marker="s", mfc="none", mec="#ff0000", label="hollow")
    ax.plot([0, 1], [2, 3], marker="o", color="#00ff00", fillstyle="left", alpha=0.5, label="half")
    ax.plot([0, 1], [3, 4], marker="x", color="#0000ff", label="cross")
    ax.scatter([0, 1], [4, 5], marker="D", c="#abcdef", label="diamond")
    ax.scatter([0, 1, 2], [5, 6, 7], c=["#ff0000", "#00ff00", "#0000ff"], label="many")
    ax.fill_between([0, 1], [0, 0], [1, 1], color="#123456", alpha=0.25, label="band")
    ax.legend()
    fig.savefig("Glyphs.pdf")
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    figs = tmp_path_factory.mktemp("glyphs")
    (figs / "fig_glyphs.py").write_text(LIBRARY, encoding="utf-8")
    w = pool.one_shot("fig_glyphs.py", str(figs), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


def _elements(worker, patches=()):
    return worker.override("Glyphs", list(patches))["manifest"]["elements"]


def _named(name, **extra):
    return {"kind": "named", "name": name, **extra}


EXPECTED = {
    "plain": {"line": {"color": "#112233", "style": "--", "width": 2.0}},
    "hollow": {"marker": {"shape": _named("s"), "paints": [["none", "#ff0000"]]}},
    "half": {
        "line": {"color": "#00ff00", "style": "-", "width": 1.5},
        "marker": {"shape": _named("o", half="left"), "paints": [["#00ff00", "#00ff00"]]},
        "alpha": 0.5,
    },
    "cross": {
        "line": {"color": "#0000ff", "style": "-", "width": 1.5},
        "marker": {"shape": _named("x"), "paints": [["none", "#0000ff"]]},
    },
    "diamond": {"marker": {"shape": _named("D"), "paints": [["#abcdef", "#abcdef"]]}},
    "many": {
        "marker": {
            "shape": _named("o"),
            "paints": [[c, c] for c in ("#ff0000", "#00ff00", "#0000ff")],
        }
    },
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_series_and_its_legend_entry_say_what_is_drawn(worker, name):
    series = _elements(worker)
    order = ["plain", "hollow", "half", "cross", "diamond", "many"]
    gids = [f"axes_0.lines_{i}" for i in range(4)] + ["axes_0.scatter_0", "axes_0.scatter_1"]
    own = next(e for e in series if e["gid"] == gids[order.index(name)])
    entry = next(
        e
        for e in series
        if e["role"] == "legend_text" and e["gid"].endswith(f"texts_{order.index(name)}")
    )
    assert own["glyph"] == EXPECTED[name]
    expected = EXPECTED[name]
    if name == "many":
        # 图例示意只画一个点：后面两种颜色带在数组里，图上没有
        expected = {"marker": {**expected["marker"], "paints": expected["marker"]["paints"][:1]}}
    assert entry["glyph"] == expected


def test_band_legend_is_a_patch(worker):
    entry = next(e for e in _elements(worker) if e["gid"].endswith("legend.texts_6"))
    assert entry["glyph"]["patch"]["face"] == "#123456"
    assert entry["glyph"]["alpha"] == 0.25


def test_the_fact_follows_an_override(worker):
    gid = "axes_0.scatter_0"
    after = _elements(worker, [{"gid": gid, "prop": "marker", "value": "^"}])
    assert next(e for e in after if e["gid"] == gid)["glyph"]["marker"]["shape"] == _named("^")
