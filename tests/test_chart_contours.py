"""Triangular colour-band boundaries measured independently in Windows Origin Viewer."""

import json
from pathlib import Path

import numpy as np
import pytest
from matplotlib.path import Path as MplPath

from tavotto.engine import originchart
from tavotto.engine.chartcontours import CutContours, FilledContours
from tavotto.engine.svgchart import _binned_palette

FIXTURES = Path(__file__).parent / "fixtures/origin"


@pytest.mark.parametrize("case", ["Source", "Saddle", "MovedXY"])
def test_filled_band_boundaries_follow_worksheet_coordinates(case):
    raw = (FIXTURES / "originlab/TriContourNoLine.opju").read_bytes()
    _, chart, _, _ = originchart.import_page(raw, dict(tavotto="t", matplotlib="m", numpy="n"))
    model = chart["model"]
    series = model["series"][0]
    spec = series["contour_scale"]
    columns = model["dataset"]["columns"]
    x, y, z = [columns[key] for key in (series["x"], series["y"], spec["column"])]
    if case == "Saddle":
        for i in range(44, 52):
            for j in range(43, 51):
                z[i * 101 + j] = 150 if (i + j) % 2 else -105
    if case == "MovedXY":
        row = 49 * 101 + 47
        x[row], y[row], z[row] = 5.447, 5.257, 158
    bands = FilledContours(x, y, z, spec["levels"], *_binned_palette(spec), 1)
    ax = model["axes"][0]
    left, top, width, height = ax["rect"]
    # Use real compound-path edges. Never join separate islands or cross holes.
    edges = {}
    for value, path in zip(bands.get_array(), bands.get_paths(), strict=True):
        pts = path.vertices.copy()
        for axis, limits, span, origin in (
            (0, ax["xlim"], width, left),
            (1, ax["ylim"][::-1], height, top),
        ):
            pts[:, axis] = origin + (pts[:, axis] - limits[0]) * span / (limits[1] - limits[0])
        joined = path.codes[1:] != MplPath.MOVETO
        edges[np.searchsorted(spec["levels"], value, side="right") - 1] = np.stack(
            (pts[:-1][joined], pts[1:][joined]), axis=1
        )
    samples = json.loads((FIXTURES / "xyz-contour-viewer.json").read_text(encoding="utf-8"))[case]
    for band, x_pt, y_pt in samples:
        # Opaque neighbours overlap in vector exports. The lower boundary belongs
        # to this colour, the upper one to the next painted colour.
        pairs = np.concatenate([edges[k] for k in (band, band + 1) if k in edges])
        start, stop = pairs[:, 0], pairs[:, 1]
        direction = stop - start
        squared = (direction**2).sum(axis=1)
        fraction = np.clip(
            ((np.array([x_pt, y_pt]) - start) * direction).sum(axis=1)
            / np.where(squared, squared, 1),
            0,
            1,
        )
        nearest = start + fraction[:, None] * direction
        assert np.linalg.norm(nearest - [x_pt, y_pt], axis=1).min() < 0.09


def test_rectangular_contours_interpolate_actual_samples_and_recut_without_resampling():
    spec = dict(levels=[0, 1, 2], colors=["#ff0000", "#0000ff"])
    rows = [[0, 0, 2], [0, 0, 2]]
    bands = FilledContours([0, 1, 9], [0.2, 3], rows, spec["levels"], *_binned_palette(spec), 0.5)
    # The second interval begins halfway from 1 to 9, not at a uniform grid index.
    left, right = bands.get_paths()
    assert left.vertices[:, 0].max() == pytest.approx(5)
    assert right.vertices[:, 0].min() == pytest.approx(5)
    bands._tavotto_set_levels([0, 0.5, 2])
    assert bands.get_paths()[1].vertices[:, 0].min() == pytest.approx(3)
    np.testing.assert_array_equal(bands._tavotto_contour_grid, rows)
    for value, band in ((0, 0), (1, 1), (2, 1)):
        flat = FilledContours(
            [0, 1], [1, 2], [[value] * 2] * 2, spec["levels"], *_binned_palette(spec), 1
        )
        assert len(flat.get_paths()) == 1
        np.testing.assert_array_equal(flat.to_rgba(flat.get_array())[0], flat.cmap(band))


def test_transparent_contours_do_not_paint_under_the_next_band():
    spec = dict(levels=[0, 1, 2], colors=["#ff0000", "#0000ff"])
    bands = FilledContours(
        [0, 2, 0], [0, 0, 2], [0, 2, 0], spec["levels"], *_binned_palette(spec), 1
    )
    assert len(bands.get_paths()) == 2
    assert bands.get_paths()[0].contains_point((1.25, 0.25))
    bands.set_alpha(0.5)
    assert not bands.get_paths()[0].contains_point((1.25, 0.25))
    assert bands.get_paths()[1].contains_point((1.25, 0.25))
    bands.set_alpha(1)
    bands.set_array(None)
    assert not bands.get_paths()[0].contains_point((1.25, 0.25))


def test_visible_native_isolines_are_not_imported_as_only_fills():
    from tavotto.engine import opju, originmatrix, originwrite

    raw = (FIXTURES / "originlab/TriContourNoLine.opju").read_bytes()
    graphs, _, _ = opju.read_graphs(raw)
    _, _, layers, end = graphs[0]
    _, _, start = next(opju.plot_headers(raw, layers[0], end))
    packet = opju.plot_settings(raw, start, end)
    _, table = originmatrix.palette(packet)
    _, body = packet
    # Windows Viewer adds 206 visible strokes when the interval pens are enabled.
    for level in range(1, table.count + 1):
        body[table.first + level * 64 - 22] &= ~2
    encoded = originwrite._literal_runs(body)
    outlined = originwrite._assemble(raw, {table.span: opju.encode_varint(len(encoded)) + encoded})
    with pytest.raises(opju.OriginFormatError, match="contour outlines"):
        originchart.import_page(outlined, dict(tavotto="t", matplotlib="m", numpy="n"))


@pytest.mark.parametrize("case", ["MoveRel", "Shorter", "ExtendedHalf", "Root30", "Plain", "Blank"])
def test_title_and_guide_follow_the_native_scale_object(case):
    from tavotto.engine import opju, originwrite

    raw = (FIXTURES / "originlab/TriContourNoLine.opju").read_bytes()
    reference = json.loads(
        (FIXTURES / "xyz-contour-title-viewer.json").read_text(encoding="utf-8")
    )[case]
    graphs, _, _ = opju.read_graphs(raw)
    _, _, anchors, limit = graphs[0]
    _, start, header_end = next(
        entry
        for entry in opju.framed_prefixes(raw, anchors[0], limit, 85)
        if bytes(entry[0][70:]).startswith(b"SPECTRUM1")
    )
    first, _ = opju.record_frame(raw, start)
    count, p = opju.varint(raw, header_end + 2)
    _, p = opju.varint(raw, p + count + 1)
    packed, p = opju.varint(raw, p)
    raw = originwrite._assemble(raw, {(first, p + packed): bytes.fromhex(reference["annotation"])})
    _, chart, _, _ = originchart.import_page(raw, dict(matplotlib="m", tavotto="t", numpy="n"))
    spec = chart["model"]["series"][0]["contour_scale"]
    assert spec["colorbar_title"] == reference["title"]
    x, y, width, height = spec["colorbar_rect"]
    # One rectangular extension on each end. The numerical major ticks fall at
    # the first and last internal boundaries; their font baselines cancel.
    n = len(spec["colors"])
    assert height * n / (n + 2) == pytest.approx(reference["label_y_span_pt"], abs=0.12)
    if reference["title"]:
        assert x + width / 2 == pytest.approx(reference["title_center_x_pt"], abs=0.12)
        style = spec["colorbar_style"]["title"]
        assert y - style["gap"] - style["fontsize"] * 434 / 2048 == pytest.approx(
            reference["title_baseline_pt"], abs=0.12
        )


def _cuts(rows, cuts, **options):
    spec = dict(levels=[0, 1, 2, 3], colors=["#ff0000", "#00ff00", "#0000ff"])
    spec.update(under="#ff0000", over="#0000ff")
    return CutContours(
        list(range(len(rows[0]))), [0, 1], rows, cuts, *_binned_palette(spec), 1, **options
    )


def test_cut_heights_are_separate_from_the_colour_scale():
    art = _cuts([[0, 1, 2, 3]] * 2, [0.5, 2.5], filled=True, line=dict(width=1))
    art.update_scalarmappable()
    low, high, *lines = art.get_paths()
    # Nothing is painted under the lowest cut; each band takes its lower height's colour.
    assert low.vertices[:, 0].min() == pytest.approx(0.5)
    assert high.vertices[:, 0].min() == pytest.approx(2.5)
    faces, edges = art.get_facecolor(), art.get_edgecolor()
    np.testing.assert_array_equal(faces, [[1, 0, 0, 1], [0, 0, 1, 1], [0] * 4, [0] * 4])
    np.testing.assert_array_equal(edges, [[0] * 4, [0] * 4, [1, 0, 0, 1], [0, 0, 1, 1]])
    assert [float(path.vertices[0, 0]) for path in lines] == pytest.approx([0.5, 2.5])


def test_moving_the_colour_limits_does_not_move_the_cuts():
    art = _cuts([[0, 1, 2, 3]] * 2, [0.5, 2.5], filled=True, line=None)
    before = [path.vertices.copy() for path in art.get_paths()]
    art._tavotto_set_levels([0, 10, 20, 30])
    for old, path in zip(before, art.get_paths(), strict=True):
        np.testing.assert_array_equal(old, path.vertices)


def test_a_cut_that_only_touches_a_peak_draws_nothing():
    art = _cuts([[0, 0, 0], [0, 3, 0]], [3], filled=False, line=dict(width=1, color="#212121"))
    assert art.get_paths() == []
