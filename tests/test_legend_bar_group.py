"""柱系列的图例示意说的是整组：只改 / 只隐藏其中一根（哪怕是第一根）图例不变，改整组才变。"""

import pytest

from tavotto.engine import pool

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
    fig, ax = plt.subplots()
    ax.bar([0, 1, 2], [1, 2, 3], width=0.3, color="#112233", label="A")
    ax.bar([0.4, 1.4, 2.4], [1, 2, 3], width=0.3, color=["#aa0000", "#00aa00", "#0000aa"], label="B")
    ax.legend()
    fig.savefig("F.pdf")
"""


@pytest.fixture(scope="module")
def figs(tmp_path_factory):
    d = tmp_path_factory.mktemp("bar-legend")
    (d / "fig_bars.py").write_text(SCRIPT, encoding="utf-8")
    return d


@pytest.fixture(scope="module")
def worker(figs):
    w = pool.one_shot("fig_bars.py", str(figs), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


def _series(man) -> list[str]:
    return [e["gid"] for e in man["elements"] if e["role"] == "bar_series"]


def _row(man, j):
    el = next(e for e in man["elements"] if e["gid"] == f"axes_0.legend.texts_{j}")
    return {f["prop"]: f["value"] for f in el["editable"]}["handle_color"], el.get("glyph")


def _png(w, patches) -> bytes:
    return w.preview_png("F", list(patches), 380, "t").read_bytes()


def _patch(gid, prop, value):
    return {"gid": gid, "prop": prop, "value": value}


@pytest.mark.parametrize(
    "prop,value", [("facecolor", "#ff00ff"), ("visible", False), ("hatch", "//")]
)
def test_editing_only_the_first_bar_leaves_the_legend_alone(worker, prop, value):
    before = worker.override("F", [])["manifest"]
    a = _series(before)[0]
    after = worker.override("F", [_patch(f"{a}.bar_0", prop, value)])
    assert not after.get("warnings")
    assert _row(after["manifest"], 0) == _row(before, 0)


def test_the_whole_group_still_drives_the_legend(worker):
    a = _series(worker.override("F", [])["manifest"])[0]
    patches = [_patch(a, "facecolor", "#ff8800"), _patch(f"{a}.bar_0", "facecolor", "#ff00ff")]
    assert _row(worker.override("F", patches[:1])["manifest"], 0)[0] == "#ff8800"
    assert _row(worker.override("F", patches)["manifest"], 0)[0] == "#ff8800"
    # 每一根都单独改过：没有「没动过的」可代表，仍取第一根
    every = [_patch(f"{a}.bar_{k}", "facecolor", "#ff00ff") for k in range(3)]
    assert _row(worker.override("F", every)["manifest"], 0)[0] == "#ff00ff"


def test_bars_the_script_coloured_apart_do_not_stand_in_for_each_other(worker):
    b = _series(worker.override("F", [])["manifest"])[1]
    man = worker.override("F", [_patch(f"{b}.bar_0", "facecolor", "#ff00ff")])["manifest"]
    assert _row(man, 1)[0] != "#00aa00"


def test_hot_session_equals_a_fresh_replay(worker, figs):
    a = _series(worker.override("F", [])["manifest"])[0]
    patches = [_patch(f"{a}.bar_0", "facecolor", "#ff00ff"), _patch("axes_0.legend", "ncol", 2)]
    worker.override("F", [_patch(a, "facecolor", "#ff8800")])
    hot = worker.override("F", patches)
    fresh = pool.one_shot("fig_bars.py", str(figs), "main")
    try:
        fresh.ensure_built()
        assert fresh.override("F", patches)["manifest"] == hot["manifest"]
        assert _png(fresh, patches) == _png(worker, patches)
    finally:
        pool.discard(fresh)
