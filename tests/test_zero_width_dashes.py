"""线宽 0 的曲线 / 色块改虚线：matplotlib ≤3.10 把花纹按线宽缩成全 0，画图当场抛 ValueError。

3.11 起不抛，所以这里的红要在 ≤3.10 的解释器上看（`TAVOTTO_WORKER_PYTHON`）。
"""

import json
import os
import subprocess

import pytest

from tavotto import __version__
from tavotto.engine import pool, scriptadjust

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

SCRIPT = """\
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


def main():
    fig, ax = plt.subplots()
    ax.plot([0, 1, 2], [1, 2, 1], "o", lw=0, label="points")
    ax.plot([0, 1, 2], [2, 3, 2], lw=2, ls="--", label="dashed")
    ax.bar([0, 1, 2], [0.5, 0.7, 0.6], lw=0, edgecolor="k", label="bars")
    ax.text(1, 2.5, "note", bbox=dict(lw=0, ec="k", fc="w"))
    ax.annotate("", xy=(2, 2.8), xytext=(0.2, 2.8), arrowprops=dict(arrowstyle="->", lw=0))
    ax.add_patch(Rectangle((0.2, 1.2), 0.5, 0.3, lw=0, ec="k", label="box"))
    ax.grid(True)
    ax.legend()
    fig.savefig("Z.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    d = tmp_path_factory.mktemp("zerodash")
    (d / "fig_zero.py").write_text(SCRIPT, encoding="utf-8")
    return d


@pytest.fixture(scope="module")
def worker(project):
    w = pool.one_shot("fig_zero.py", str(project), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


def _shot(worker, patches):
    out = worker.override("Z", patches)
    assert not out.get("warnings"), out["warnings"]
    return out["manifest"], worker.preview_png("Z", patches, 500, "t").read_bytes()


def _value(manifest, gid, prop):
    element = next(e for e in manifest["elements"] if e["gid"] == gid)
    return next(f["value"] for f in element["editable"] if f["prop"] == prop)


def _targets(manifest):
    """元素表里每个 (元素, 线型键, 配对的线宽键)。"""
    out = []
    for e in manifest["elements"]:
        props = {f["prop"] for f in e["editable"]}
        for style in sorted(p for p in props if p.endswith("linestyle")):
            width = style.removesuffix("linestyle") + "linewidth"
            if width in props:
                out.append((e["gid"], style, width))
    return out


def test_every_style_field_survives_zero_width(worker):
    base = _shot(worker, [])
    targets = _targets(base[0])
    gids = {gid for gid, _s, _w in targets}
    assert {"axes_0.lines_0", "axes_0.lines_1"} <= gids, targets
    assert any("patches" in g for g in gids), targets
    assert any(g.endswith(".arrow") for g in gids), targets
    for gid, style, width in targets:
        for value in ("--", "-.", ":"):
            zero = [
                {"gid": gid, "prop": width, "value": 0.0},
                {"gid": gid, "prop": style, "value": value},
            ]
            man, thin = _shot(worker, zero)
            assert _value(man, gid, style) == value, (gid, style)
        # 线宽调回正数：先前选的虚线要自己出现
        wide = _shot(worker, [{**zero[0], "value": 3.0}, zero[1]])[1]
        solid = _shot(worker, [{**zero[0], "value": 3.0}, {**zero[1], "value": "-"}])[1]
        if style == "linestyle":
            assert wide != solid, (gid, style)
        # 逐项撤销
        _shot(worker, zero)
        _shot(worker, zero[1:])
        _shot(worker, zero)
        _shot(worker, zero[:1])
        assert _shot(worker, []) == base, (gid, style)


def test_edited_script_runs_on_its_own(worker, project, tmp_path):
    base = _shot(worker, [])[0]
    patches = []
    for gid, style, width in _targets(base):
        patches += [
            {"gid": gid, "prop": width, "value": 0.0},
            {"gid": gid, "prop": style, "value": "--"},
        ]
    built = scriptadjust.build(
        (project / "fig_zero.py").read_bytes(), "Z", patches, base, version=__version__
    )
    assert built.written
    (tmp_path / "edited.py").write_bytes(built.data)
    done = subprocess.run(
        [WORKER_PY, "-W", "error:adjustment skipped", "edited.py"],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "MPLBACKEND": "Agg"},
    )
    assert done.returncode == 0, done.stderr[-2000:]
    assert "adjustment skipped" not in done.stderr, done.stderr
    assert (tmp_path / "Z.pdf").stat().st_size > 0, json.dumps(built.skipped)
