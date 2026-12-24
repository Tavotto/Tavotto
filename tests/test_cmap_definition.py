"""`cmap` override 的第二种取值：自带色标的定义（ADR 0210 修订 2026-12-24）。

主语：真 worker 里那个 mappable 此刻的色图，以及导出脚本在**没有 Tavotto** 的解释器里造出来的色图。
本进程不 import matplotlib（worker 与导出脚本都另起进程）。
"""

import json
import subprocess
import textwrap

import pymupdf
import pytest

from tavotto.engine import colorscale, pool, scriptadjust

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)

STEM = "DefFig"
SCRIPT = """\
import numpy as np
import matplotlib.pyplot as plt


def main():
    z = np.arange(64.0).reshape(8, 8)
    fig, axs = plt.subplots(1, 3, figsize=(9.0, 3.0))
    im = axs[0].imshow(z, cmap="viridis")
    axs[1].contourf(z, cmap="magma")
    axs[2].scatter(z.ravel(), z.ravel()[::-1], c=z.ravel(), cmap="plasma")
    fig.colorbar(im, ax=axs[0])
    fig.savefig("DefFig.pdf")
"""
IMAGE, CONTOUR, SCATTER = "axes_0.images_0", "axes_1.collections_0", "axes_2.scatter_0"
COLORBAR = "axes_3.colorbar"

SMOOTH = {"name": "我的配色", "stops": ["#102030", "#80a0c0", "#f0e0d0"], "discrete": False}
STEPS = {"name": "three", "stops": ["#112233", "#445566", "#778899"], "discrete": True}


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    figs = tmp_path_factory.mktemp("cmap-definition")
    (figs / "fig_def.py").write_text(SCRIPT, encoding="utf-8")
    return figs


@pytest.fixture()
def worker(library):
    w = pool.one_shot("fig_def.py", str(library), "main")
    w.ensure_built()
    yield w
    pool.discard(w)


def _patch(gid, value):
    return {"gid": gid, "prop": "cmap", "value": value}


def _field(man, gid):
    el = next(e for e in man["elements"] if e["gid"] == gid)
    return next(f for f in el["editable"] if f["prop"] == "cmap")


def _pixels(w):
    return pymupdf.Pixmap(str(w.render_png(STEM, 600))).samples


@needs_worker
@pytest.mark.parametrize("gid", [IMAGE, CONTOUR, SCATTER])
@pytest.mark.parametrize("value", [SMOOTH, STEPS], ids=["smooth", "discrete"])
def test_a_definition_is_drawn_and_described(worker, gid, value):
    worker.override(STEM, [])
    before = _pixels(worker)
    resp = worker.override(STEM, [_patch(gid, value)])
    assert not resp.get("warnings"), resp["warnings"]
    f = _field(resp["manifest"], gid)
    assert f["accepts_definition"] is True
    assert f["value"] == value["name"]
    facts = f["cmap_current"]
    assert facts["definition"] == value
    assert facts["discrete"] is value["discrete"]
    assert (facts["stops"][0], facts["stops"][-1]) == (value["stops"][0], value["stops"][-1])
    assert _pixels(worker) != before, "画面要真的变了"


@needs_worker
def test_hot_state_equals_cold_replay_and_undo_returns_the_script_colormap(library, worker):
    base = worker.override(STEM, [])
    base_px = _pixels(worker)
    worker.override(STEM, [_patch(IMAGE, "magma")])
    hot = worker.override(STEM, [_patch(IMAGE, SMOOTH)])
    hot_px = _pixels(worker)
    cold_worker = pool.one_shot("fig_def.py", str(library), "main")
    cold_worker.ensure_built()
    try:
        cold = cold_worker.override(STEM, [_patch(IMAGE, SMOOTH)])
        assert _pixels(cold_worker) == hot_px
    finally:
        pool.discard(cold_worker)
    assert _field(hot["manifest"], IMAGE) == _field(cold["manifest"], IMAGE)
    undone = worker.override(STEM, [])
    assert _field(undone["manifest"], IMAGE) == _field(base["manifest"], IMAGE)
    assert _pixels(worker) == base_px


@needs_worker
@pytest.mark.parametrize("gid", [IMAGE, COLORBAR])
def test_image_and_colorbar_take_the_same_definition(worker, gid):
    man = worker.override(STEM, [_patch(gid, SMOOTH)])["manifest"]
    assert _field(man, IMAGE)["cmap_current"]["definition"] == SMOOTH
    assert _field(man, COLORBAR)["cmap_current"]["definition"] == SMOOTH


BAD = [
    {},
    {"name": "x"},
    {"name": "", "stops": ["#000000", "#ffffff"]},
    {"name": "x" * 81, "stops": ["#000000", "#ffffff"]},
    {"name": "x", "stops": ["#000000"]},
    {"name": "x", "stops": ["#000000"] * 257},
    {"name": "x", "stops": ["#000000", "red"]},
    {"name": "x", "stops": ["#000000", 7]},
    {"name": "x", "stops": ["#000000", "#ffffff"], "discrete": "no"},
]


@pytest.mark.parametrize("value", BAD, ids=range(len(BAD)))
def test_malformed_definitions_are_rejected(value):
    with pytest.raises(ValueError):
        colorscale.cmap_definition(value)


def test_the_bounds_themselves_are_accepted():
    for n in (colorscale.MIN_CMAP_STOPS, colorscale.MAX_CMAP_STOPS):
        assert (
            len(colorscale.cmap_definition({"name": "x", "stops": ["#000000"] * n})["stops"]) == n
        )


@needs_worker
def test_a_bad_definition_is_reported_and_leaves_the_rest_alone(worker):
    resp = worker.override(
        STEM, [_patch(IMAGE, {"name": "x", "stops": []}), _patch(SCATTER, STEPS)]
    )
    assert resp["warnings"], "坏定义必须说出来"
    assert _field(resp["manifest"], IMAGE)["value"] == "viridis"
    assert _field(resp["manifest"], SCATTER)["cmap_current"]["definition"] == STEPS


@needs_worker
@pytest.mark.parametrize("value", [SMOOTH, STEPS], ids=["smooth", "discrete"])
def test_the_exported_expression_builds_the_same_colormap_without_tavotto(value):
    """导出脚本里那一句与引擎造的是同一张查找表（逐格相等）。纯 matplotlib 子进程，不带 Tavotto。"""
    expr = scriptadjust._cmap_literal(value, "ascii")
    engine_dir = str(colorscale._ENGINE_DIR)
    code = textwrap.dedent(
        f"""
        import json, sys
        import matplotlib as _mpl
        import matplotlib.figure
        import numpy as np
        ours = {expr}
        assert not any("tavotto" in m for m in sys.modules)
        sys.path.insert(0, {engine_dir!r})
        import colorscale
        theirs = colorscale.resolve_cmap(json.loads({json.dumps(json.dumps(value))}))
        t = np.linspace(0, 1, 1001)
        assert ours.name == theirs.name and ours.N == theirs.N
        assert np.array_equal(ours(t), theirs(t))
        """
    )
    done = subprocess.run(
        [str(WORKER_PY), "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=120
    )
    assert done.returncode == 0, done.stderr


@needs_worker
def test_the_definition_goes_into_the_exported_script(library, worker):
    patches = [_patch(IMAGE, SMOOTH), _patch(SCATTER, STEPS)]
    man = worker.override(STEM, patches)["manifest"]
    out = scriptadjust.build(SCRIPT.encode(), STEM, patches, man, version="9.9")
    assert not out.residual, out.skipped
    text = out.data.decode("utf-8")
    assert "LinearSegmentedColormap.from_list('我的配色'" in text
    assert "ListedColormap(['#112233'" in text


# ---------------------------------------------------------------- 用户自建的配色（本机档案库）
@pytest.fixture()
def store(monkeypatch, tmp_path):
    from tavotto.engine import profilestore

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    return profilestore


@pytest.mark.parametrize("use", ["categorical", "colormap"])
def test_a_user_palette_round_trips_through_the_store_and_export(store, use):
    data = {"use": use, "colors": ["#AABBCC", "#001122"], "discrete": False}
    rec = store.create_profile(store.KIND_PALETTE, data, "实验室配色")
    assert rec["data"] == {"use": use, "colors": ["#aabbcc", "#001122"], "discrete": False}
    payload = json.dumps(store.export_profile(store.KIND_PALETTE, rec["id"]))
    again = store.import_profile(payload, kind=store.KIND_PALETTE)
    assert again["data"] == rec["data"] and again["id"] != rec["id"]
    # 存得下的就写得进图里
    colorscale.cmap_definition(
        {"name": rec["display_name"], "stops": rec["data"]["colors"], "discrete": False}
    )


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"use": "other", "colors": ["#000000", "#ffffff"]},
        {"use": "colormap", "colors": ["#000000"]},
        {"use": "colormap", "colors": ["#000000", "red"]},
        {"use": "colormap", "colors": ["#000000"] * 257},
    ],
)
def test_a_broken_user_palette_is_refused_whole(store, data):
    with pytest.raises(store.ProfileStoreError) as err:
        store.create_profile(store.KIND_PALETTE, data, "x")
    assert err.value.code == "profile_bad_palette"
    assert store.list_profiles(store.KIND_PALETTE) == []
