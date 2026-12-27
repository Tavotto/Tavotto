"""A waterfall draws the borders of its enabled planes and leaves the front corner unmarked."""

from pathlib import Path

import numpy as np
import pytest
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.text import Text
from matplotlib.textpath import TextToPath

from support.origin_http import post_origin_copy
from tavotto.engine import chartdepth, chartlooks, originchart
from test_chart_native_api import _render, project as _native_project

project = _native_project

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _guides(name):
    raw = (FIXTURES / f"{name}.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE)
    spec = next(a["depth_projection"] for a in chart["model"]["axes"] if "depth_projection" in a)
    ax = Figure().add_axes((0, 0, 1, 1))
    walls = chartdepth.DepthWalls(ax, spec, 1)
    edges = chartdepth.DepthEdges(ax, spec, 1)
    segments = walls.line.get_xydata().reshape(-1, 3, 2)[:, :2]
    labels = [part.get_text() for part in edges.parts if isinstance(part, Text)]
    return spec, segments, labels


# Back wall alone has the right border; the inset project enables only the side and floor.
@pytest.mark.parametrize(("name", "count"), [("waterfallcolorfill", 4), ("waterfallinset", 3)])
def test_each_enabled_plane_draws_its_borders(name, count):
    spec, segments, _ = _guides(name)
    x, y = (-v for v in spec["offset"])
    assert len(segments) == count
    right = np.array([(x + 1, y), (x + 1, y + 1)])
    assert any(np.allclose(s, right) for s in segments) == (name == "waterfallcolorfill")


def test_the_front_corner_of_the_depth_axis_is_unmarked():
    spec, _, labels = _guides("waterfallcolorfill")
    assert spec["limits"] == [600, 604]
    assert sorted(labels) == ["600", "601", "602", "603"]


def test_the_floor_takes_the_colour_of_the_saved_plane():
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "waterfallinset.opju").read_bytes(), ENGINE, page="Graph2"
    )
    axis = next(ax for ax in chart["model"]["axes"] if "depth_projection" in ax)
    assert axis["depth_projection"]["floor_fill"] == "#EBEBEB"
    # Dash lengths are measured on the saved page, not in pen widths.
    assert axis["grid_dash_stroke"]["patterns"]["--"] == [5.5, 5]
    _, chart, _, _ = originchart.import_page(
        (FIXTURES / "waterfallcolorfill.opju").read_bytes(), ENGINE
    )
    assert not any("floor_fill" in ax.get("depth_projection", {}) for ax in chart["model"]["axes"])
    # Hidden dashed grids leave the solid ones on their saved coordinates.
    assert not any("grid_dash_stroke" in ax for ax in chart["model"]["axes"])


def test_a_waterfall_panel_imported_without_floor_still_saves(project, monkeypatch):
    client, _ = project
    raw = (FIXTURES / "waterfallinset.opju").read_bytes()
    url = "/api/assets/import?name={}.opju&page=Graph2"
    with monkeypatch.context() as mp:
        read = originchart.import_view

        def older(*args, **kwargs):
            source, chart, *rest = read(*args, **kwargs)
            for ax in chart["model"]["axes"]:
                if "depth_projection" in ax:
                    ax.pop("grid_dash_stroke", None)
                    ax["depth_projection"].pop("floor_fill", None)
            return source, chart, *rest

        mp.setattr(originchart, "import_view", older)
        response = client.post(url.format("older"), data=raw)
    assert response.status_code == 201, response.get_json()
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    gid = "axes_0.xticks"
    edits = [p for p in imported["overrides"] if (p["gid"], p["prop"]) != (gid, "fontsize")]
    edits.append(dict(gid=gid, prop="fontsize", value=20))
    hot = _render(client, chart, edits, file=asset)
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()


def test_older_panels_replay_without_plane_borders():
    spec, _, _ = _guides("waterfallcolorfill")
    with chartlooks.without(["waterfall_planes"]):
        ax = Figure().add_axes((0, 0, 1, 1))
        edges = chartdepth.DepthEdges(ax, spec, 1)
    assert not edges.marks_planes
    assert "604" in [part.get_text() for part in edges.parts if isinstance(part, Text)]


def test_only_the_saved_option_lays_the_depth_labels_in_the_floor():
    for name, page, laid in (
        ("waterfallcolorfill", None, True),
        ("waterfallinset", "Graph2", False),
    ):
        raw = (FIXTURES / f"{name}.opju").read_bytes()
        options = {"page": page} if page else {}
        _, chart, _, _ = originchart.import_page(raw, ENGINE, **options)
        spec = next(
            a["depth_projection"] for a in chart["model"]["axes"] if "depth_projection" in a
        )
        assert spec.get("labels_in_plane", False) is laid
        titles = {t["id"]: t["text"] for t in chart["model"]["texts"]}
        assert [titles[i] for i in spec.get("plane_titles", [])] == (
            ["Long Name"] * 2 if laid else []
        )


def test_floor_lettering_keeps_its_width_and_stands_along_the_depth_axis():
    spec, _, _ = _guides("waterfallcolorfill")
    figure = Figure(figsize=(6, 5), dpi=100)
    FigureCanvasAgg(figure)
    ax = figure.add_axes((0.1, 0.1, 0.6, 0.6))
    laid = figure.text(0.5, 0.5, "600", fontsize=40, va="baseline")
    laid.__class__ = chartdepth.FloorText
    laid.lay_on(ax, spec)
    figure.canvas.draw()
    dx, dy = spec["offset"]
    run, rise = np.array([-dx * ax.bbox.width, -dy * ax.bbox.height])
    sine = rise / np.hypot(run, rise)
    glyphs = TextToPath().get_text_path(laid.get_fontproperties(), "600")[0]
    flat = np.asarray(glyphs) * 40 / TextToPath.FONT_SCALE * figure.dpi / 72
    _, ((_, drawn),), _ = laid._through_floor(figure.canvas.get_renderer())
    ink = drawn.vertices
    # Heights shrink by the sine of the depth axis; uprights lean along it.
    assert np.ptp(ink[:, 1]) == pytest.approx(np.ptp(flat[:, 1]) * sine, rel=1e-3)
    upright = ink[:, 0] - ink[:, 1] * run / rise
    assert np.ptp(upright) == pytest.approx(np.ptp(flat[:, 0]), rel=1e-3)
    assert laid.get_window_extent().height == pytest.approx(np.ptp(flat[:, 1]) * sine, rel=0.01)


@pytest.mark.parametrize("older", [False, True])
def test_a_waterfall_with_floor_lettering_saves_new_and_older_panels(project, monkeypatch, older):
    client, _ = project
    raw = (FIXTURES / "waterfallcolorfill.opju").read_bytes()
    url = "/api/assets/import?name=floor.opju&page=Graph1"
    with monkeypatch.context() as mp:
        if older:
            read = originchart.import_view

            def before(*args, **kwargs):
                source, chart, *rest = read(*args, **kwargs)
                for ax in chart["model"]["axes"]:
                    ax.get("depth_projection", {}).pop("labels_in_plane", None)
                    ax.get("depth_projection", {}).pop("plane_titles", None)
                return source, chart, *rest

            mp.setattr(originchart, "import_view", before)
        response = client.post(url, data=raw)
    assert response.status_code == 201, response.get_json()
    asset, imported = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = imported["chart"]
    gid = "axes_0.xticks"
    edits = [p for p in imported["overrides"] if (p["gid"], p["prop"]) != (gid, "fontsize")]
    edits.append(
        dict(gid=gid, prop="fontsize", value=19.5)
    )  # this page stores sizes at 0.65 of a point
    hot = _render(client, chart, edits, file=asset)
    # The laid title is printed as outlines; an older panel keeps its flat text.
    assert ("Long Name</text>" in hot["svg"]) is older
    elements = {e["gid"]: e for e in hot["manifest"]["elements"]}
    if not older:
        # The middle of the title sits on the middle of the box Origin saved.
        x, y, w, h = elements["fig.texts_1"]["bbox"]
        page = 771.84, 590.76
        assert ((x + w / 2) * page[0], (y + h / 2) * page[1]) == pytest.approx(
            (679.68, 406.14), abs=2.5
        )
    saved = post_origin_copy(client, asset, imported, chart=chart, patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
