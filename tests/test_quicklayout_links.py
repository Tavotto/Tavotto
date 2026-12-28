"""通过真实 Matplotlib 清单检查从属关系、语义分组、随行和全量重放。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

DRIVER = r"""
import sys
from copy import deepcopy

sys.path[:0] = sys.argv[1:3]
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import manifest, overrides
from tavotto.engine import (
    layoutassembly,
    layoutdemand,
    layoutframe,
    layoutlinks,
    layoutpeers,
    quicklayout as q,
    quicklayoutfig as fig,
)


def draw(kind, unit="mA", manual=False):
    f, axes = plt.subplots(
        1, 2, figsize=(6, 3), gridspec_kw=dict(width_ratios=([1.25, 1] if manual else [1, 1]))
    )
    f.subplots_adjust(wspace=0.4)
    x = np.linspace(0, 1, 60)
    for i, ax in enumerate(axes):
        ax.set(xlabel="Time (s)", ylabel="Power (W)")
        if kind == "twin" or kind == "twiny":
            ax.plot(x, x**2)
            t = ax.twiny() if kind == "twiny" else ax.twinx()
            t.plot(x, x + 3 * i)
            caption = "Current (" + (unit if i else "mA") + ")"
            (t.set_xlabel if kind == "twiny" else t.set_ylabel)(caption)
        elif kind == "zoom":
            ax.plot(x, np.sin(x * 10))
            z = ax.inset_axes([0.2, 0.33, 0.43, 0.55])
            z.plot(x, x + 0.4)
            z.set(xticks=[], yticks=[])
        elif kind == "independent":
            ax.plot(x, x)
            if i == 1:
                f.add_axes([0.21, 0.3, 0.1, 0.1]).plot(x, x)
        else:
            if not i:
                mesh = ax.pcolormesh(np.arange(64).reshape(8, 8))
                f.colorbar(
                    mesh,
                    ax=axes if kind == "shared" else ax,
                    orientation="horizontal" if kind == "horizontal" else "vertical",
                )
            else:
                ax.plot(x, x)
    state = overrides.FigState(f)
    manifest.instrument(state)

    def render(patches):
        warnings = overrides.apply(state, patches)
        assert not warnings, warnings
        return manifest.build_manifest(state, "S")

    return render


def record(m):
    a, links = layoutlinks.page(m)
    assert a and links
    main = q._main_axes(m)
    sizes = {z.gid: [z.plot[2] - z.plot[0], z.plot[3] - z.plot[1]] for z in a.mains}
    d = layoutdemand.measure(m, main, readouts=True, comparing=True, links=links)
    assert len(d.readouts) == len(d.comparison) == 2
    assert set(d.readouts) == {"axes_0", "axes_1"}
    s = layoutassembly.source(a, m, {}, sizes, main, 1.5, comparison=d, links=links)
    return a, links, s, layoutpeers.identify(a, m, sizes, d)


def changed(m, g):
    return next(el for el in m["elements"] if el["gid"] == g)


def moved(links):
    positions = {"axes_0": [0.56, 0.20, 0.28, 0.55], "axes_1": [0.11, 0.20, 0.28, 0.55]}
    size = [174, 85]
    positions.update(links.attached(size, positions))
    return [{"gid": "figure", "prop": "size_mm", "value": size}] + [
        {"gid": g, "prop": "position", "value": v} for g, v in positions.items()
    ]


for kind in ("twin", "twiny", "zoom", "vertical", "horizontal"):
    sample = draw(kind)
    m = sample([])
    assert not layoutframe.independent_axes(m)
    a, links, s, groups = record(m)
    assert s and s.matches(a, m)
    if kind in ("twin", "twiny"):
        assert groups == (("axes_0", "axes_1"),)
        assert not record(draw(kind, "MA")([]))[3]
        assert not layoutdemand.measure(m, q._main_axes(m), comparing=True).comparison
        # 只有一边声称共享、重合的两个无关轴、额外的共享关系均不能入组。
        for gids, peer in (([2], None), ([2, 0], None), ([2], "axes_1")):
            bad = deepcopy(m)
            for n in gids:
                el = changed(bad, f"axes_{n}")
                el["autoscale"]["peers"] = {"x": [peer] if peer else [], "y": []}
            assert not layoutlinks.page(bad)[0]
    if kind == "zoom":
        assert links.children == {"axes_2": "axes_0", "axes_3": "axes_1"}
        assert not links.placed
        assert groups == (("axes_0", "axes_1"),)
        bad = deepcopy(m)
        changed(bad, "axes_2")["bbox"][1] += 0.03
        assert not s.matches(fig.analyze(bad), bad)
        bad = deepcopy(m)
        changed(bad, "axes_2").pop("inset_of")
        assert not layoutlinks.page(bad)[0]
    if kind in ("vertical", "horizontal"):
        cb = changed(m, "axes_2")
        assert cb.get("layout_parent_in_slot")
        assert s.flow.slots and set(s.flow.slots) == {"axes_0"}
        assert not record(draw(kind, manual=True)([]))[2]
        for g, k, v in (
            ("axes_2", "parent_gid", "axes_1"),
            ("axes_2.colorbar", "owner_gids", []),
            ("axes_2.colorbar", "owner_gids", ["axes_0", "axes_1"]),
        ):
            bad = deepcopy(m)
            changed(bad, g)[k] = v
            assert not layoutlinks.page(bad)[0]
        bad = deepcopy(m)
        changed(bad, "axes_2")["bbox"][0] += 0.02
        assert not s.matches(fig.analyze(bad), bad)
    ops = moved(links)
    live = sample(ops)
    cold = draw(kind)(ops)
    for frame in (live, cold):
        v, follow = layoutlinks.page(frame)
        assert follow and s.matches(v, frame), kind
        assert links.validate(v, frame)
        assert v.mains[0].plot[0] > v.mains[1].plot[0]
        assert layoutframe.data_view(frame) == layoutframe.data_view(m)
        assert layoutassembly._data(frame) == layoutassembly._data(m)
    assert [x.plot for x in fig.analyze(live).mains] == [x.plot for x in fig.analyze(cold).mains]
    assert layoutframe.data_view(sample([])) == layoutframe.data_view(m)
    plt.close("all")

for kind in ("independent", "shared"):
    assert not layoutlinks.page(draw(kind)([]))[0]
    plt.close("all")
# 科学计数法的倍率是刻度的一部分。不能让它盖住上方画布图号。
for coordinate in ("x", "y"):
    f, ax = plt.subplots(figsize=(4, 3))
    v = np.linspace(0, 1, 50)
    x, y = (v * 1e8, v) if coordinate == "x" else (v, v * 1e-8)
    ax.plot(x, y)
    ax.ticklabel_format(axis=coordinate, style="sci", scilimits=(0, 0))
    state = overrides.FigState(f)
    manifest.instrument(state)
    m = manifest.build_manifest(state, "M")
    boxes = changed(m, "axes_0")["layout_offsets"]
    assert len(boxes) == 1
    a = fig.analyze(m)
    main = a.mains[0]
    outer = fig._rect(boxes[0], a.size)
    d = 1 if coordinate == "y" else 3
    assert abs(outer[d] - main.plot[d]) > 1
    assert abs(main.ink[d] - outer[d]) < 0.05
    gap = next(layoutassembly._limits(a, m))[1]
    assert gap[d] >= abs(outer[d] - main.plot[d]) - 0.001
    getattr(ax, coordinate + "axis").get_offset_text().set_visible(False)
    hidden = manifest.build_manifest(state, "M")
    assert "layout_offsets" not in changed(hidden, "axes_0")
    plt.close(f)
print("passed")
"""


def test_real_twins_inspectors_and_bound_color_scales():
    try:
        python = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("no worker Python with Matplotlib")
    engine = Path(quicklayout.__file__).resolve().parent
    result = subprocess.run(
        [python, "-c", DRIVER, str(engine), str(engine.parents[1])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2400:]
    assert result.stdout.strip().endswith("passed")
