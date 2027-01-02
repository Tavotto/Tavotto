"""The statistical layer contract uses ordinary live edits and numeric limits."""

import pytest
from matplotlib.figure import Figure

from tavotto.engine import chartmodel, chartregions
from tests.test_chart_legend_grid import _key, _legend
from tests.test_chart_model import minimal_model


def test_span_trains_only_finite_ends_even_in_an_otherwise_empty_panel():
    ax = Figure().subplots()
    series = dict(
        x="x", y="y", kind="region", region=dict(shape="panel_span", panel_edges=["xmax", "ymin"])
    )
    columns = dict(x=[3.5], y=[15])
    artist = chartregions.add(ax, series, columns, 1)
    assert list(ax.dataLim.extents) == [3.5, 15, 3.5, 15]
    ax.set_xscale("log")
    ax.set_ylim(50, 2)
    ax.set_xlim(40, 1)
    ax.figure.draw_without_rendering()
    assert artist.get_paths()[0].vertices.tolist() == [
        [3.5, 2],
        [40, 2],
        [40, 15],
        [3.5, 15],
        [3.5, 2],
    ]
    assert list(ax.dataLim.extents) == [3.5, 15, 3.5, 15]
    ax.set_xlim(2, 100)
    ax.set_yscale("log")
    ax.set_ylim(5, 20)
    ax.figure.draw_without_rendering()
    assert artist.get_paths()[0].vertices.tolist() == [
        [3.5, 5],
        [100, 5],
        [100, 15],
        [3.5, 15],
        [3.5, 5],
    ]


def test_full_height_annotation_does_not_add_fake_y_values():
    ax = Figure().subplots()
    ax.plot([1, 3], [10, 16])
    series = dict(
        x="x", y="y", kind="region", region=dict(shape="panel_span", panel_edges=["ymin", "ymax"])
    )
    columns = dict(x=[2, 8], y=[])
    chartregions.add(ax, series, columns, 1)
    ax.autoscale_view()
    assert list(ax.dataLim.extents) == [1, 10, 8, 16]
    assert ax.get_xlim()[1] > 8
    assert ax.get_ylim()[0] > 9


def test_an_unfilled_band_uses_the_key_ink_but_its_own_live_opacity_and_visibility():
    model = minimal_model()
    (pen,) = model["series"]
    bar = dict(pen, kind="bar", id="bar", node="bar", style=dict(facecolor="#658745"))
    brush = dict(facecolor="none", alpha=0.35, edgecolor="none", linewidth=0)
    layer = dict(pen, kind="band", id="band", node="band", y2="x", style=brush)
    model["series"] = [bar, layer, pen]
    entry = dict(
        index=0, series="bar", sample="series_style", label="sample", overlay=["band", "s1"]
    )

    def sample(**props):
        patches = [dict(gid="axes_0.fill_0", prop=k, value=v) for k, v in props.items()]
        group = _key(model, _legend([entry]), *patches)
        return group.find(".//*[@id='grid_legend_0.sample_0_1']//{*}path").get("style")

    assert "fill: none" in sample()
    entry["sample_style"] = dict(facecolor="#2492BB")
    initial = sample()
    assert "fill: #2492bb" in initial and "fill-opacity: 0.35" in initial
    assert "fill-opacity: 0.7" in sample(alpha=0.7)
    assert "fill: none" in sample(alpha=0)
    assert "fill: none" in sample(visible=False)
    assert "fill: #a97723" in sample(facecolor="#A97723")
    assert sample() == initial


@pytest.mark.parametrize("hide", ["fill_0", "lines_0", None])
def test_grid_key_tracks_distinct_owners_of_brush_and_pen(hide):
    model = minimal_model()
    (pen,) = model["series"]
    model["dataset"]["columns"]["upper"] = [1, 3, 4.5]
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    brush = dict(facecolor="#807744", alpha=0.35, edgecolor="none", linewidth=0)
    model["series"].insert(
        0, dict(pen, kind="band", id="band", node="band", y2="upper", style=brush)
    )
    entry = dict(index=0, series="band", label="sample", sample="series_style", overlay=["s1"])
    patches = [
        dict(gid="axes_0.lines_0", prop="color", value="#346293"),
        dict(gid="axes_0.lines_0", prop="linewidth", value=2.5),
        dict(gid="axes_0.fill_0", prop="facecolor", value="#AB5432"),
    ]
    if hide:
        patches.append(dict(gid="axes_0." + hide, prop="visible", value=False))
    group = _key(model, _legend([entry]), *patches)
    path = group.find(".//*[@id='grid_legend_0.sample_0']//{*}path")
    style = path.get("style")
    assert ("#ab5432" in style) == (hide != "fill_0")
    assert ("#346293" in style) == (hide != "lines_0")
    if not hide:
        assert "fill-opacity: 0.35" in style
        assert "stroke-opacity:" not in style
        assert "stroke-width: 2.5" in style
