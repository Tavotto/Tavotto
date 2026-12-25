"""HeightSurface.make_image 同一次光栅结果复用的等价性与失效回归测试。"""

from pathlib import Path

import numpy as np
import pytest
from matplotlib import colormaps
from matplotlib.colors import BoundaryNorm, Colormap, ListedColormap, LogNorm, Normalize, PowerNorm
from matplotlib.figure import Figure

from tavotto import svgscene
from tavotto.engine import chartprofile, chartspatial, chartsurface, originchart, svgchart

ORIGIN_FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"


def _make_surface(
    n=16,
    *,
    dpi=120,
    walls=("#78808B", "#3A4048"),
    perspective=True,
    elev=35.0,
    azim=-60.0,
    roll=0.0,
    clip_volume=None,
    clip_margin=None,
    cmap=None,
    norm=None,
    z=None,
    origin="lower",
):
    fig = Figure(figsize=(4.5, 3.5), dpi=dpi)
    ax = fig.add_axes([0.1, 0.1, 0.8, 0.8], axes_class=chartspatial.SpatialAxes)
    cam = {
        "basis": [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]],
        "anchor": [0.5, 0.5],
        "extent": [1.6, 1.6],
        "planes": [],
        "view": {"elev": elev, "azim": azim, "roll": roll},
        "light": {"rgb": [1.0, 1.0, 1.0], "direction": [0.3, 0.4, 0.86]},
    }
    if perspective:
        cam["perspective"] = {"distance": 4.0, "clip": [0.5, 20.0]}
    if clip_volume is not None:
        cam["clip_volume"] = clip_volume
    if clip_margin is not None:
        cam["clip_margin"] = clip_margin
    ax.depth_projection = {"limits": [0.0, 1.0], "step": 0.2, "camera": cam}
    ax.world_basis = np.asarray(cam["basis"], dtype=float)
    ax.base_guide = None
    ax.projected_artists = []
    ax.plane_guides = []
    ax.view_init(**cam["view"])
    ax.set_xlim(0.0, 1.0)
    ax.set_ylim(0.0, 1.0)
    if z is None:
        x = np.linspace(0, 1, n)
        y = np.linspace(0, 1, n)
        xx, yy = np.meshgrid(x, y)
        z = 0.5 + 0.4 * np.sin(xx * 6) * np.cos(yy * 6)
    surf = chartsurface.HeightSurface(
        ax,
        z,
        [0.0, 1.0, 0.0, 1.0],
        cmap if cmap is not None else colormaps["viridis"],
        norm if norm is not None else Normalize(0.0, 1.0),
        {},
        {"walls": list(walls) if walls is not None else None},
    )
    surf.origin = origin
    ax.add_image(surf)
    return fig, ax, surf


def _count_raster(monkeypatch):
    counts = {"mesh": 0, "paint": 0}
    orig_mesh = chartsurface.mesh
    orig_paint = chartsurface._paint

    def counted_mesh(*args, **kwargs):
        counts["mesh"] += 1
        return orig_mesh(*args, **kwargs)

    def counted_paint(*args, **kwargs):
        counts["paint"] += 1
        return orig_paint(*args, **kwargs)

    monkeypatch.setattr(chartsurface, "mesh", counted_mesh)
    monkeypatch.setattr(chartsurface, "_paint", counted_paint)
    return counts


def test_make_image_reuses_identical_raster_and_returns_safe_copy(monkeypatch):
    _, _, surf = _make_surface(n=18)
    counts = _count_raster(monkeypatch)

    # 先调 get_window_extent 再调 make_image，整套光栅只执行一次。
    bbox1 = surf.get_window_extent()
    assert counts["mesh"] == 1
    first_paint = counts["paint"]
    assert first_paint > 0

    im1, ox1, oy1, _ = surf.make_image(None)
    assert counts["mesh"] == 1
    assert counts["paint"] == first_paint
    expected = im1.copy()

    # 外部就地篡改返回的 RGBA 数组与 Bbox，不得污染缓存。
    im1.fill(0)
    bbox1.x0 = -999.0

    im2, ox2, oy2, _ = surf.make_image(None)
    assert counts["mesh"] == 1
    assert counts["paint"] == first_paint
    assert (ox2, oy2) == (ox1, oy1)
    assert np.array_equal(im2, expected)
    assert surf._ink_extent.x0 != -999.0


def test_cache_invalidates_on_in_place_data_and_readonly_view_mutation(monkeypatch):
    base = np.linspace(0.1, 0.9, 144, dtype=float).reshape(12, 12)
    readonly_view = base.view()
    readonly_view.setflags(write=False)

    _, _, surf = _make_surface(z=readonly_view)
    # 故意挂上只读视图（底层仍与 base 共享内存），验证绝不靠 id/writeable=False 偷懒。
    surf._A = np.ma.array(readonly_view, copy=False)
    counts = _count_raster(monkeypatch)

    im1, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 1

    # 同内容再调用应命中缓存。
    im1_again, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 1
    assert np.array_equal(im1, im1_again)

    # 通过底层数组就地改值，即使未调 set_data 且视图 writeable=False 也必须失效重画。
    base[4:8, 4:8] = 0.99
    im2, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 2
    assert not np.array_equal(im1, im2)

    # 换一个新数组对象但内容相同仍应命中缓存（按内容而非对象 id 缓存），
    # 随后就地改 mask 必须失效重画。
    surf._A = np.ma.array(base.copy(), mask=np.zeros_like(base, dtype=bool))
    im3, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 2
    assert np.array_equal(im2, im3)
    surf._A.mask[2:6, 2:6] = True
    im4, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 3
    assert not np.array_equal(im3, im4)

    # 非连续步长数组也能安全指纹化并命中缓存。
    strided = base[::-1, ::-1].T
    assert not strided.flags.c_contiguous
    surf.set_data(np.ma.masked_invalid(strided))
    im5, _, _, _ = surf.make_image(None)
    im6, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 4
    assert np.array_equal(im5, im6)


def test_cache_invalidates_on_geometry_camera_and_appearance_changes(monkeypatch):
    fig, ax, surf = _make_surface(
        n=14,
        clip_volume=[[0.1, 0.9], [0.1, 0.9], [0.0, 1.0]],
        clip_margin=0.02,
    )
    counts = _count_raster(monkeypatch)

    def assert_recomputed(label, mutate, *, mag=1.0):
        before = counts["mesh"]
        mutate()
        surf.make_image(None, magnification=mag)
        assert counts["mesh"] == before + 1, f"{label} 未触发重新光栅化"
        # 紧接着同状态再调一次必须命中缓存。
        surf.make_image(None, magnification=mag)
        assert counts["mesh"] == before + 1, f"{label} 后同状态未复用缓存"

    surf.make_image(None)
    assert counts["mesh"] == 1

    assert_recomputed("magnification", lambda: None, mag=1.5)
    assert_recomputed("dpi", lambda: fig.set_dpi(160))
    assert_recomputed("ax.bbox", lambda: ax.set_position([0.15, 0.12, 0.72, 0.76]))
    assert_recomputed("xlim", lambda: ax.set_xlim(0.1, 0.9))
    assert_recomputed("ylim", lambda: ax.set_ylim(0.05, 0.95))
    assert_recomputed("view_init", lambda: ax.view_init(25.0, -40.0, 5.0))
    assert_recomputed("limits", lambda: ax.depth_projection.__setitem__("limits", [-0.2, 1.2]))
    assert_recomputed(
        "camera.light",
        lambda: ax.depth_projection["camera"]["light"].__setitem__("rgb", [0.8, 0.9, 1.0]),
    )
    assert_recomputed(
        "camera.clip_margin",
        lambda: ax.depth_projection["camera"].__setitem__("clip_margin", 0.08),
    )
    assert_recomputed(
        "camera.clip_volume",
        lambda: ax.depth_projection["camera"].__setitem__(
            "clip_volume", [[0.2, 0.8], [0.2, 0.8], [0.1, 0.9]]
        ),
    )
    assert_recomputed("extent", lambda: surf.set_extent([0.05, 0.95, 0.05, 0.95]))
    assert_recomputed("origin", lambda: setattr(surf, "origin", "upper"))
    assert_recomputed("walls_in_place", lambda: surf.walls.__setitem__(0, "#CC4422"))
    assert_recomputed("alpha", lambda: surf.set_alpha(0.6))
    assert_recomputed("cmap", lambda: surf.set_cmap(colormaps["plasma"]))

    custom_lut_cmap = ListedColormap(["#112233", "#445566", "#778899"])
    assert_recomputed("listed_cmap", lambda: surf.set_cmap(custom_lut_cmap))
    assert_recomputed(
        "cmap_with_extremes",
        lambda: surf.set_cmap(custom_lut_cmap.with_extremes(over="#ff0000")),
    )
    assert_recomputed(
        "cmap_lut_in_place",
        lambda: surf.get_cmap()._lut.__setitem__((0, 0), 1.0),
    )

    assert_recomputed("lognorm", lambda: surf.set_norm(LogNorm(0.1, 1.0)))
    bn = BoundaryNorm([0.0, 0.3, 0.6, 1.0], custom_lut_cmap.N)
    assert_recomputed("boundary_norm", lambda: surf.set_norm(bn))
    assert_recomputed("boundary_norm_mutated", lambda: bn.boundaries.__setitem__(1, 0.45))


def test_custom_cmap_norm_and_non_affine_scale_bypass_cache_safely(monkeypatch):
    class StatefulCmap(Colormap):
        def __init__(self):
            super().__init__("stateful")
            self.red = 0.2

        def __call__(self, X, alpha=None, bytes=False):
            arr = np.asarray(X, dtype=float)
            out = np.zeros((*arr.shape, 4), dtype=float)
            out[..., 0] = self.red
            out[..., 3] = 1.0
            return out

    # 1. 自定义 Colormap 子类不缓存，状态变动立即可见。
    cmap = StatefulCmap()
    _, _, surf = _make_surface(n=10, cmap=cmap, walls=None)
    counts = _count_raster(monkeypatch)
    im1, _, _, _ = surf.make_image(None)
    cmap.red = 0.9
    im2, _, _, _ = surf.make_image(None)
    assert counts["mesh"] == 2
    assert not np.array_equal(im1, im2)

    # 2. 未定标的 Normalize() 首次跳过缓存完成定标，定标后即可正常复用。
    _, _, surf_auto = _make_surface(n=10, norm=Normalize(), walls=None)
    counts = _count_raster(monkeypatch)
    surf_auto.make_image(None)
    assert surf_auto.norm.vmin is not None
    assert counts["mesh"] == 1
    surf_auto.make_image(None)
    assert counts["mesh"] == 2
    surf_auto.make_image(None)
    assert counts["mesh"] == 2

    # 3. 非内置可指纹化 Norm（PowerNorm）跳过缓存。
    _, _, surf_pow = _make_surface(n=10, norm=PowerNorm(0.5, vmin=0.0, vmax=1.0), walls=None)
    counts = _count_raster(monkeypatch)
    surf_pow.make_image(None)
    surf_pow.make_image(None)
    assert counts["mesh"] == 2

    # 4. 非仿射坐标轴（log xscale）跳过缓存。
    _, ax_log, surf_log = _make_surface(n=10, walls=None)
    ax_log.set_xlim(0.1, 1.0)
    ax_log.set_xscale("log")
    surf_log.set_extent([0.1, 1.0, 0.0, 1.0])
    counts = _count_raster(monkeypatch)
    surf_log.make_image(None)
    surf_log.make_image(None)
    assert counts["mesh"] == 2


def test_empty_and_culled_surfaces_cache_cleanly(monkeypatch):
    from matplotlib.transforms import Bbox

    _, _, surf = _make_surface(n=12, z=np.full((12, 12), np.nan))
    counts = _count_raster(monkeypatch)

    im1, ox1, oy1, _ = surf.make_image(None)
    assert im1 is None and (ox1, oy1) == (0, 0)
    assert np.array_equal(surf._ink_extent.extents, Bbox.null().extents)
    assert counts["mesh"] == 1

    im2, ox2, oy2, _ = surf.make_image(None)
    assert im2 is None and (ox2, oy2) == (0, 0)
    assert np.array_equal(surf._ink_extent.extents, Bbox.null().extents)
    assert counts["mesh"] == 1


@pytest.mark.parametrize("fixture_name", ["3DMap.opju", "RaisedReliefMap.opju"])
@pytest.mark.parametrize("profile", [chartprofile.NATIVE_PROFILE, chartprofile.COMPLETE_PROFILE])
def test_origin_scaffold_fragment_renders_height_surface_only_once(
    fixture_name, profile, monkeypatch
):
    """端到端原生渲染（prepare_preview + savefig svg）对三维曲面只光栅化一次且输出逐字节一致。"""
    raw = (ORIGIN_FIXTURES / fixture_name).read_bytes()
    selected = originchart.select_page(raw, "Graph1")
    source, chart, edits, _ = originchart.import_view(
        raw, selected, {"tavotto": "t", "matplotlib": "m", "numpy": "n"}
    )
    inv = svgscene.scene_inventory(source)
    frame = {
        "view_box": inv["view_box"],
        "w_pt": inv["w_pt"],
        "h_pt": inv["h_pt"],
        "preserve": None,
    }
    model = chart["model"]
    legend = chart["binding"].get("legend") or ()

    counts = _count_raster(monkeypatch)
    cached = svgchart.scaffold_fragment(
        model, frame, render_profile=profile, patches=edits, legend=legend
    )
    # 此前 prepare_preview 与 savefig 各执行一次 make_image（mesh=2, _paint=10）；
    # 复用缓存后整个渲染仅执行一次光栅化（mesh=1, _paint=5：1 曲面 + 4 墙面）。
    assert counts["mesh"] == 1
    assert counts["paint"] == 5

    # 关闭缓存对照组：SVG 字节与 manifest 图片包围盒必须逐字节完全一致。
    with monkeypatch.context() as mp:
        mp.setattr(chartsurface.HeightSurface, "_raster_key", lambda self, *a, **kw: None)
        uncached = svgchart.scaffold_fragment(
            model, frame, render_profile=profile, patches=edits, legend=legend
        )
    assert cached["fragment"] == uncached["fragment"]
    cached_img = next(e for e in cached["manifest"]["elements"] if e["role"] == "image")
    uncached_img = next(e for e in uncached["manifest"]["elements"] if e["role"] == "image")
    assert cached_img["bbox"] == uncached_img["bbox"]
