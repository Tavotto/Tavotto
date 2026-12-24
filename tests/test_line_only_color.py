"""`line_only`：颜色带不动标记时引擎才发它。逐条实证：说「只管连线」的，不画连线时改它图真的不变；没说的，真的会变。"""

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
    ax.plot([0, 1], [0, 1], ls="None", marker="o", color="#224488", label="follows")
    ax.plot([0, 1], [1, 2], ls="None", marker="s", mfc="none", mec="red", label="hollow")
    ax.plot([0, 1], [2, 3], ls="None", marker="s", mfc="white", mec="red", color="red", label="same")
    ax.plot([0, 1], [3, 4], ls="None", marker="s", fillstyle="none", mec="red", label="outline")
    ax.legend()
    fig.savefig("F.pdf")
"""


@pytest.fixture(scope="module")
def worker(tmp_path_factory):
    d = tmp_path_factory.mktemp("line-only")
    (d / "fig_only.py").write_text(SCRIPT, encoding="utf-8")
    w = pool.one_shot("fig_only.py", str(d), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


@pytest.mark.parametrize(
    "gid,prop,line_only",
    [
        ("axes_0.lines_0", "color", False),
        ("axes_0.lines_1", "color", True),
        ("axes_0.lines_2", "color", True),
        ("axes_0.lines_3", "color", True),  # 空心标记：面色虽是 'auto'，并不画出来
        ("axes_0.legend.texts_0", "handle_color", False),
        ("axes_0.legend.texts_1", "handle_color", True),
        ("axes_0.legend.texts_2", "handle_color", False),  # 图例项里，与线同色的标记一起改
    ],
)
def test_the_fact_matches_what_the_picture_does(worker, gid, prop, line_only):
    base = [{"gid": gid, "prop": "binding", "value": "custom"}] if "legend" in gid else []
    man = worker.override("F", base)["manifest"]
    el = next(e for e in man["elements"] if e["gid"] == gid)
    field = next(f for f in el["editable"] if f["prop"] == prop)
    assert field.get("line_only", False) is line_only

    def png(patches):
        return worker.preview_png("F", patches, 380, "t").read_bytes()

    changed = png([*base, {"gid": gid, "prop": prop, "value": "#00cc00"}]) != png(base)
    assert changed is not line_only
