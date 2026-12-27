"""以能读清的细节定版面。主次不能来自样本数、原图尺寸、文件名或重复描边。"""

from __future__ import annotations

import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest

from tavotto.engine import layoutdemand as d, pool, quicklayout as q


def _edit(**entries):
    return [{"prop": k, "value": v} for k, v in entries.items()]


def _main(i=0, left=0.1):
    return dict(
        role="axes",
        gid=f"axes_{i}",
        resizable=True,
        editable=_edit(aspect="auto", position=[left, 0.15, 0.35, 0.7]),
        bbox=[left, 0.15, 0.35, 0.7],
    )


def _line(index=0, *, ax=0, fingerprint=None, points=None, **style):
    xy = {"sha256": fingerprint or f"local-digest-{index}", "shape": [100000, 2]}
    return dict(
        role="line",
        gid=f"axes_{ax}.lines_{index}",
        label="unpublished-series",
        editable=_edit(**style),
        bbox=[0.16, 0.25, 0.19, 0.5],
        clip_bbox=[0.1, 0.15, 0.35, 0.7],
        data_fingerprint={"parts": {"xy": xy}},
        geometry={
            "paths": [{"points": points or [[0.16, 0.25 + (index % 15) * 0.01], [0.35, 0.75]]}]
        },
    )


def _manifest(*data, width=142, axes=None):
    fig = {
        "gid": "figure",
        "role": "figure",
        "ink_bbox": [0.045, 0.06, 0.96, 0.95],
        "editable": _edit(size_mm=[width, 78]),
    }
    return {"elements": [fig, *(axes or [_main()]), *data], "size_mm": [width, 78]}


def _measure(*data, axes=None):
    m = _manifest(*data, axes=axes)
    return d.measure(m, q._main_axes(m))


def _bundle(ax=0):
    return [_line(i, ax=ax) for i in range(10)]


def test_distinct_lines_get_room_even_if_they_came_from_the_smaller_file():
    small = _manifest(*_bundle(), width=70)
    large = _manifest(_line(), width=300)
    both = {"summary": large, "detail": small}
    old = deepcopy(both)
    assert q._space_needs(both) == {"summary": 1, "detail": 5}
    assert q._space_needs(dict(reversed(list(both.items())))) == q._space_needs(both)
    assert both == old


def test_repeated_lines_hidden_ink_and_degenerate_bounds():
    copies = [_line(i, fingerprint="same", points=[[0.1, 0.2], [0.2, 0.3]]) for i in range(15)]
    hidden = [_line(i + 20, visible=False) for i in range(12)]
    offscreen = [{**_line(i + 40), "bbox": [0.2, -2, 0.12, 0]} for i in range(12)]
    thin = [{**_line(i + 60), "bbox": [0.2, 0.4, 0.12, 0]} for i in range(12)]
    assert _measure(*copies, *hidden, *offscreen).panel == 1
    near = [_line(i, points=[[0.1, 0.2 + i * 1e-7], [0.2, 0.3]]) for i in range(10)]
    assert _measure(*near).panel == 1
    distinct = [_line(i, points=[[0.1, 0.2]] * 131 + [[0.35, 0.25 + i * 0.03]]) for i in range(10)]
    assert _measure(*distinct).panel == 5
    assert _measure(*thin).panel == 5
    assert _measure(*hidden, *offscreen).panel is None
    assert _measure(_line(visible=False), _line(1, alpha=0)).panel is None
    assert _measure(_line(linestyle="None"), _line(1, linewidth=0)).panel is None
    assert _measure(_line(linestyle="None", marker="o")).panel == 1


def test_vertical_travel_counts_but_a_dense_resampling_and_invisible_loops_do_not():
    straight = [[0.1 + 0.35 * i / 10000, 0.85 - 0.70 * i / 10000] for i in range(10001)]
    peaks = [[0.1 + 0.35 * i / 40, 0.16 if i % 2 else 0.82] for i in range(41)]
    outside = [[x, y - 1] for x, y in peaks] + [[0.45, 0.15], [0.45, 0.82]]
    assert _measure(_line(points=straight)).panel == 1
    assert _measure(_line(points=peaks)).panel == 5
    assert _measure(_line(points=outside)).panel == 1
    assert d._segment(-1, 0.5, 2, 0.5) == pytest.approx(1)
    assert d._segment(2, 2, 0.75, 0.75) == pytest.approx(0.5)
    assert d._segment(-1, 0.4, 0.1, 2) == 0
    assert d._segment(-1, 0.1, -1, 0.4) == 0


def test_breaks_in_curve_are_not_joined():
    item = _line()
    item["geometry"]["paths"] = [{"points": [[0.1, 0.16 if i % 2 else 0.83]]} for i in range(25)]
    assert _measure(item).panel == 1


def test_annotation_and_legend_entries_only_count_when_legible():
    labels = [
        dict(role="legend_text", gid=f"axes_0.legend.texts_{i}", editable=_edit(text=str(i)))
        for i in range(9)
    ]
    notes = [dict(role="text", gid=f"axes_0.texts_{i}", editable=_edit(text="5")) for i in range(5)]
    blank = [dict(e, editable=_edit(text="  ")) for e in notes]
    hidden = dict(role="legend", gid="axes_0.legend", editable=_edit(visible=False))
    assert _measure(_line(), *labels).panel == 5
    assert _measure(_line(), *labels, hidden, *blank).panel == 1
    assert _measure(_line(), *notes).panel == 4
    assert _measure(*notes).panel is None


@pytest.mark.parametrize(
    ("role", "field", "count"),
    [("bar_series", "bars", 18), ("errorbar", "bars", 36), ("stem_series", "xy", 18)],
)
def test_series_are_counted_once(role, field, count):
    item = dict(
        role=role, gid="axes_0.series", data_fingerprint={"parts": {field: {"shape": [count, 2]}}}
    )
    bars = [dict(role="bar", gid=f"axes_0.series.bar_{i}") for i in range(count)]
    assert _measure(item, *bars).panel == 5
    item["data_fingerprint"]["parts"][field]["shape"][0] = 4
    assert _measure(item, *bars).panel == 1


@pytest.mark.parametrize("level", [0, 6, -2, True, 3.4, None, "5", []])
def test_untrusted_optional_detail_does_not_shrink_an_old_image(level):
    image = dict(role="image", gid="axes_0.images_0", layout_detail=level)
    assert _measure(image).panel == 3


def test_only_independent_main_axes_compete_within_a_script():
    one, two = _main(), _main(1, 0.56)
    items = [_line(), *_bundle(ax=1)]
    assert _measure(*items, axes=[one, two]) == d.Demand(5, {"axes_0": 1, "axes_1": 5})
    for lock in ({"position_locked": True}, {"autoscale": {"peers": {"y": ["axes_0"]}}}):
        assert _measure(*items, axes=[one, dict(two, **lock)]) == d.Demand(5)
    inset = dict(two, bbox=[0.2, 0.2, 0.1, 0.1])
    assert _measure(*items, axes=[one, inset]) == d.Demand(1)
    assert _measure(*items, axes=[one, dict(two, is_colorbar=True)]) == d.Demand(1)
    assert _measure(*items, axes=[one, dict(two, role="axes3d")]) == d.Demand(5)
    assert _measure(_line(), axes=[one, two]).axes == {}
    assert _measure(_line(), axes=[dict(one, editable=_edit(visible=False))]).panel is None


def test_groups_missing_evidence_or_with_little_contrast_are_unchanged():
    m = _manifest(_line())
    for peer in (None, {}, _manifest(), _manifest(_line(), _line(1)), m):
        assert q._space_needs({"a": m, "b": peer}) == {}
    assert q._space_needs({}) == {}


def _panel(key, m):
    return q.Panel(
        key=key,
        rel_id="local-figure.py",
        base=[],
        box=[10, 10, 100, 70],
        render=lambda _: {"manifest": deepcopy(m), "warnings": []},
    )


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(q, "licensed", lambda: True)


class _Captured(Exception):
    pass


def _request(*, ordinary=False, **options):
    panels = [_panel("secret1", _manifest(_line())), _panel("secret2", _manifest(*_bundle()))]
    if ordinary:
        panels[1] = _panel("secret2", _manifest(_line(1)))
    with pytest.raises(_Captured) as stop:

        def solve(payload):
            raise _Captured(payload)

        q.plan(
            panels,
            [],
            page={"w": 135, "h": 185},
            profile={},
            gap_mm=2.5,
            label_pt=8,
            fix_spec=False,
            target="auto",
            solver=solve,
            pro_api=2,
            **options,
        )
    return stop.value.args[0]


def test_protocol_adds_only_an_ordinal_for_real_contrast(enabled):
    request = _request()
    assert [p["detail_level"] for p in request["panels"]] == [1, 5]
    data = json.dumps(request)
    for private in (
        "secret",
        "unpublished",
        "local-",
        "axes_0",
        "geometry",
        "sha256",
        "data_fingerprint",
        "layout_detail",
        "editable",
        "points",
        "series",
    ):
        assert private not in data
    other = _request(ordinary=True)
    for p in request["panels"]:
        p.pop("detail_level")
    assert request == other


@pytest.mark.parametrize(
    "options",
    [
        {"columns": 2},
        {"ratios": {"cols": [0.4, 0.6]}},
        {"intent": {"order": ["secret2", "secret1"]}},
        {"intent": {"compare": [["secret1", "secret2"]]}},
    ],
)
def test_user_choice_is_not_overridden(enabled, options):
    assert not any("detail_level" in p for p in _request(**options)["panels"])


def _solo(panel, **options):
    return q.plan_figure(
        panel,
        page={"w": 136, "h": 90},
        profile=options.pop("profile", {"widths_mm": {"single": 85, "double": 174}}),
        target=options.pop("target", "auto"),
        label_pt=8,
        fix_spec=False,
        pro_caps=frozenset([q.CAP_SOLO]),
        **options,
    )


@pytest.mark.parametrize(
    ("options", "want"),
    [
        ({}, 85),
        ({"target": "single"}, 85),
        ({"target": "double"}, 174),
        ({"target": "page"}, 136),
        ({"canvas": "keep"}, 136),
        ({"fixed": [{"box": [0, 0, 20, 20]}]}, 174),
    ],
)
def test_only_auto_uses_the_narrow_column_for_a_simple_standalone_plot(
    enabled, monkeypatch, options, want
):
    monkeypatch.setattr(q, "_arrange_figure", lambda *a, tw, **kw: tw)
    assert _solo(_panel("a", _manifest(_line())), **options) == want


def test_width_uses_the_initial_figure_and_honours_narrow_only_presets(enabled, monkeypatch):
    monkeypatch.setattr(q, "_arrange_figure", lambda *a, tw, **kw: tw)
    assert _solo(_panel("a", _manifest(*_bundle(), width=80)), profile={}) > 80
    assert (
        _solo(_panel("a", _manifest(_line())), profile={"page_columns": [{"width_mm": 90}]}) == 90
    )


def test_if_text_does_not_fit_reset_real_state_before_retrying_wide(enabled, monkeypatch):
    panel = _panel("a", _manifest(_line()))
    panel.base = [{"gid": "axes_0.title", "prop": "fontsize", "value": 8}]
    tried = []

    def arrange(p, analysis, *, tw, **kw):
        tried.append(tw)
        if len(tried) == 1:
            p.patches = [{"gid": "figure", "prop": "size_mm", "value": [tw, 30]}]
            p.manifest = {"size_mm": [tw, 30]}
            raise q.QuickLayoutError("page_too_small")
        assert p.patches == p.base
        assert p.manifest["size_mm"] == list(analysis.size) == [142, 78]
        return {"ok": True}

    monkeypatch.setattr(q, "_arrange_figure", arrange)
    assert _solo(panel)["ok"]
    assert tried == [85, 174]


def test_solver_unavailable_is_not_a_reason_to_rerender(enabled, monkeypatch):
    tried = []

    def arrange(*a, tw, **kw):
        tried.append(tw)
        raise q.QuickLayoutError("unavailable")

    monkeypatch.setattr(q, "_arrange_figure", arrange)
    with pytest.raises(q.QuickLayoutError, match="unavailable"):
        _solo(_panel("a", _manifest(_line())))
    assert tried == [85]


def test_center_by_final_ink_including_labels_and_never_move_outside_the_canvas():
    m = _manifest(_line())
    m["elements"][0]["ink_bbox"] = [0, 0.1, 1, 0.7]
    p = _panel("a", m)
    p.manifest = m
    p.box = [2, 10, 100, 80]
    assert q._center_delta([p], [], 8, 120) == 18
    assert q._center_delta([p], [{"y": 9}], 8, 120) == 22.5
    assert q._center_delta([p], [], 8, 95) == 5
    p.box[1] += 18
    assert q._center_delta([p], [], 8, 120) == 0
    p.box[1] += 3
    assert q._center_delta([p], [], 8, 120) == -3


# 在 worker 解释器里用真正的归一化、掩膜和坐标变换。宿主仍然不导入绘图库。
WORKER = r"""
import json, sys
sys.path.insert(0,sys.argv[1])
import numpy as np
import matplotlib
matplotlib.use("Agg")
from matplotlib.colors import LogNorm
import matplotlib.pyplot as plt
import manifest, overrides

fig, ax = plt.subplots()
a = (np.indices((85,93)).sum(axis=0)%2).astype(float)
levels={}
def image(key, values, *, view=None, method='imshow', **kw):
    ax.clear()
    g = getattr(ax,method)(values,**kw)
    if view is not None:
        ax.set_ylim(*view)
    fig.canvas.draw()
    before=(g.get_clim(), ax.get_xlim(), ax.get_ylim())
    levels[key]=manifest._layout_detail(g,"image")
    assert before == (g.get_clim(), ax.get_xlim(), ax.get_ylim())

image("checker",a)
image("mesh",a,method="pcolormesh")
image("flat",np.ones((633,722)))
image("ramp",np.tile(np.linspace(0,1,311),(220,1)))
image("holes",np.ma.array(a,mask=(a>0)))
image("masked",np.ma.array(a,mask=True))
image("one_pixel",np.zeros((1,1)))
image("saturated",a+10,vmin=0,vmax=1)
image("log",1+a,norm=LogNorm(vmin=1,vmax=1000))
rgb=np.stack([a,.2+0*a,1-a],axis=-1)
image("rgb",np.round(255*rgb).astype('uint8'))
image("invisible",np.concatenate((rgb,np.zeros((85,93,1))),axis=-1))
image("alpha_map",a,alpha=np.zeros_like(a))
image("alpha_scalar",a,alpha=0.0)
crop=np.vstack((a,np.zeros_like(a)))
image("mesh_lower",crop,method="pcolormesh",view=(0,81))
image("mesh_upper",crop,method="pcolormesh",view=(169,90))
image("crop_top",crop,extent=[0,1,0,2],origin='upper',view=(.92,0))
image("crop_bot",crop,extent=[0,1,0,2],origin='lower',view=(.92,0))
image("crop_reverse",crop,extent=[1,0,2,0],origin='lower',view=(0,.92))

rng=np.random.default_rng(327)
cloud=rng.uniform(.1,.9,(2,4000))
def scatter(key, data, **kwargs):
    ax.clear()
    g=ax.scatter(*data,**kwargs)
    ax.set_xlim(0,1)
    ax.set_ylim(0,1)
    fig.canvas.draw()
    levels[key]=manifest._layout_detail(g,"scatter")

scatter("cloud",cloud)
scatter("pile",np.tile(cloud[:,:4],(1,1000)))
scatter("clipped",np.concatenate((cloud+2,cloud[:,:4]),axis=1))
scatter("mask",np.ma.array(cloud,mask=True))
scatter("tiny",cloud,s=np.where(np.arange(4000)<4,8,0))
scatter("alpha_points",cloud,alpha=np.where(np.arange(4000)<4,1.,0.))
scatter("hollow",cloud,facecolors="none",edgecolors="g")
ix=manifest._detail_sample(1000000000,43)
assert len(ix)==43 and ix[0]==0 and ix[-1]==999999999 and (np.diff(ix)>0).all()

ax.clear()
ax.scatter(*cloud)
ax.imshow(a,extent=(0,1,0,1),aspect="auto")
st=overrides.FigState(fig)
manifest.instrument(st)
def measure():
    m=manifest.build_manifest(st, "sample")
    return [(e["role"], e.get("layout_detail"),(e.get("data_fingerprint") or {}).get("parts"))
            for e in m["elements"] if e["role"] in ("scatter","image")]
before=measure()
overrides.apply(st,[{"gid":"figure","prop":"size_mm","value":[100,72]}])
after=measure()
overrides.apply(st,[])
assert before == after == measure()
levels["measured"]={r:g for r,g,_ in before}
print(json.dumps(levels))
"""


def test_worker_samples_visible_markers_and_colours_without_changing_limits_or_data():
    try:
        worker = pool.find_worker_python()
    except Exception:
        pytest.skip("no worker python with matplotlib")
    engine = Path(q.__file__).parent
    result = subprocess.run(
        [worker, "-c", WORKER, str(engine)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    levels = json.loads(result.stdout.strip().splitlines()[-1])
    assert levels["measured"] == {"scatter": 5, "image": 5}
    for key in ("checker", "mesh", "holes", "rgb", "crop_bot", "cloud", "hollow", "mesh_lower"):
        assert levels[key] == 5, (key, levels)
    for key in (
        "flat",
        "ramp",
        "masked",
        "invisible",
        "alpha_map",
        "alpha_scalar",
        "alpha_points",
        "tiny",
        "mesh_upper",
        "one_pixel",
        "saturated",
        "crop_top",
        "crop_reverse",
        "pile",
        "mask",
        "clipped",
    ):
        assert levels[key] == 1, (key, levels)
    assert levels["log"] > 1
