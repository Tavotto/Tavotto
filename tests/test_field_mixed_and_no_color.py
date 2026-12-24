"""属性栏的一行说的必须是图上的事实：没有颜色就是「无」，成员取值不同就标 `mixed`。

坏掉之后会怎样：`fill_between` 默认没有描边，属性栏却显示一条黑边；三种颜色的散点只显示第一种；
一根柱半透明、一根隐藏，整组仍显示不透明、可见。每条都配一个「全体一致」的对照，防止一律标 `mixed`。
本进程不 import matplotlib：worker 经 `pool.one_shot()` 起在科学栈解释器里。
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
    ax.scatter([0, 1], [0, 1], marker="s", facecolors="none", edgecolors="g", label="hollow")
    ax.scatter([0, 1, 2], [1, 2, 3], c=["red", "green", "blue"], s=[10, 100, 400], label="many")
    ax.scatter([0, 1, 2], [2, 3, 4], color="#123456", s=30, label="same")
    ax.fill_between([0, 1, 2], [0, 1, 0], color="#abcdef", edgecolor="none")
    ax.fill_between([0, 1, 2], [0, -1, 0])
    ax.hlines([5, 6], 0, 1, colors=["red", "blue"], linewidths=[1, 3])
    ax.hlines([7, 8], 0, 1, colors="red", linewidths=2)
    ax.set_xticks([0, 1, 2], ["a", "b", "c"])
    ax.get_xticklabels()[1].set_fontfamily("serif")
    ax.get_xticklabels()[2].set_color("red")
    ax.legend()
    fig.savefig("Facts.pdf")
    fig2, a2 = plt.subplots()
    bars = a2.bar([0, 1, 2], [1, 2, 3])
    bars[1].set_alpha(0.2)
    bars[2].set_visible(False)
    a2.bar([5, 6], [1, 2], color="#445566")
    fig2.savefig("Bars.pdf")
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    figs = tmp_path_factory.mktemp("facts")
    (figs / "fig_facts.py").write_text(LIBRARY, encoding="utf-8")
    w = pool.one_shot("fig_facts.py", str(figs), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


def _fields(worker, stem, gid, patches=()):
    man = worker.override(stem, list(patches))["manifest"]
    el = next(e for e in man["elements"] if e["gid"] == gid)
    return {f["prop"]: f for f in el["editable"]}


def _mixed(fields) -> set:
    return {p for p, f in fields.items() if f.get("mixed")}


@pytest.mark.parametrize(
    ("gid", "prop"),
    [
        ("axes_0.scatter_0", "facecolor"),
        ("axes_0.fill_3", "edgecolor"),
        ("axes_0.fill_4", "edgecolor"),
        ("axes_0.legend.texts_0", "handle_color"),
    ],
)
def test_an_absent_color_is_none_not_black(worker, gid, prop):
    assert _fields(worker, "Facts", gid)[prop]["value"] == "none"


def test_scatter_points_that_differ_say_so(worker):
    assert _mixed(_fields(worker, "Facts", "axes_0.scatter_1")) == {
        "facecolor",
        "edgecolor",
        "size",
    }
    assert _mixed(_fields(worker, "Facts", "axes_0.scatter_2")) == set()


def test_line_groups_that_differ_say_so(worker):
    man = worker.override("Facts", [])["manifest"]
    groups = [e for e in man["elements"] if e["role"] == "linecoll"]
    got = [{f["prop"] for f in e["editable"] if f.get("mixed")} for e in groups]
    assert got == [{"color", "linewidth"}, set()]


def test_bar_group_says_when_one_bar_differs(worker):
    assert _mixed(_fields(worker, "Bars", "axes_0.barseries_0")) == {"alpha", "visible"}
    assert _mixed(_fields(worker, "Bars", "axes_0.barseries_1")) == set()


def test_tick_labels_that_differ_say_so(worker):
    assert _mixed(_fields(worker, "Facts", "axes_0.xticks")) == {"fontfamily", "color"}
    assert _mixed(_fields(worker, "Facts", "axes_0.yticks")) == set()


def test_setting_one_value_for_all_clears_mixed_and_undo_restores_it(worker):
    gid = "axes_0.scatter_1"
    patch = [{"gid": gid, "prop": "facecolor", "value": "#112233"}]
    after = _fields(worker, "Facts", gid, patch)["facecolor"]
    assert after["value"] == "#112233" and "mixed" not in after
    assert _fields(worker, "Facts", gid)["facecolor"].get("mixed") is True
