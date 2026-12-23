"""`field.follows`：颜色没有单独设过、跟着另一条属性走时引擎才发它；说跟随的就真的跟随。"""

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
    ax.plot([0, 1], [0, 1], marker="o")
    ax.plot([0, 1], [1, 2], marker="o", mfc="white", mec="red")
    ax.scatter([0, 1], [2, 3], c=["red", "blue"])
    ax.scatter([0, 1], [3, 4], color="green", edgecolors="black")
    fig.savefig("F.pdf")
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    d = tmp_path_factory.mktemp("follows")
    (d / "fig_follows.py").write_text(SCRIPT, encoding="utf-8")
    w = pool.one_shot("fig_follows.py", str(d), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


def _fields(man, gid):
    return {f["prop"]: f for e in man["elements"] if e["gid"] == gid for f in e["editable"]}


def test_only_inherited_colours_say_what_they_follow(worker):
    man = worker.override("F", [])["manifest"]
    for prop in ("markerfacecolor", "markeredgecolor"):
        assert _fields(man, "axes_0.lines_0")[prop]["follows"] == "color"
        assert "follows" not in _fields(man, "axes_0.lines_1")[prop]
    assert _fields(man, "axes_0.scatter_0")["edgecolor"]["follows"] == "facecolor"
    assert "follows" not in _fields(man, "axes_0.scatter_1")["edgecolor"]


@pytest.mark.parametrize(
    "gid,prop", [("axes_0.lines_0", "color"), ("axes_0.scatter_0", "facecolor")]
)
def test_a_field_that_says_it_follows_really_does(worker, gid, prop):
    man = worker.override("F", [{"gid": gid, "prop": prop, "value": "#123456"}])["manifest"]
    followers = [f for f in _fields(man, gid).values() if f.get("follows") == prop]
    assert followers and all(f["value"] == "#123456" for f in followers)
