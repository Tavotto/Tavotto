"""Intervals store observations. Only the renderer expands the caps and pen lifts."""

import json
import math

import pytest

from tavotto.engine import chartmodel, chartprofile, svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_model import minimal_model
from tests.test_chart_series import BAR_FRAME


@pytest.mark.parametrize("horizontal", [False, True])
@pytest.mark.parametrize("capped", [False, True])
def test_interval_paths_follow_the_worksheet_without_synthetic_observations(horizontal, capped):
    columns = dict(at=[2, 5], low=[8, 16], high=[10, 20])
    spec = dict(center="at", low="low", high="high")
    if capped:
        columns["width"] = [1.5, 2.5]
        spec["cap"] = "width"
    model = minimal_model(dataset={"columns": columns})
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    (line,) = model["series"]
    line.update(interval=spec, x="at", y="high")
    if horizontal:
        line.update(orientation="horizontal", x="high", y="at")
        (axis,) = model["axes"]
        axis["xlim"], axis["ylim"] = axis["ylim"], axis["xlim"]
    before = chartmodel.dumps_model(model)

    def xy(x, y):
        return (y, x) if horizontal else (x, y)

    parts = (
        [
            (1.25, 10, 2.75, 10),
            (2, 10, 2, 8),
            (1.25, 8, 2.75, 8),
            (3.75, 20, 6.25, 20),
            (5, 20, 5, 16),
            (3.75, 16, 6.25, 16),
        ]
        if capped
        else [(2, 8, 2, 10), (5, 16, 5, 20)]
    )
    points = list(zip(*chartmodel.series_coordinates(line, columns), strict=True))
    assert len(points) == 3 * len(parts) - 1
    for index, (a, b, c, d) in enumerate(parts):
        assert points[index * 3 : index * 3 + 2] == [xy(a, b), xy(c, d)]
        if index:
            assert all(math.isnan(v) for v in points[index * 3 - 1])
    facts = svgchart.scaffold_fragment(model, BAR_FRAME)["facts"]
    json.dumps(facts, allow_nan=False)
    anchors = facts["series_points"]["s1"]
    assert len(anchors) == 2
    for point, target in zip(anchors, [xy(0.2, 0.1), xy(0.5, 0.2)], strict=True):
        assert (point["x"], point["y"]) == pytest.approx(target)
    assert chartmodel.dumps_model(model) == before


@pytest.mark.parametrize("linestyle", ["-", "--"])
def test_translucent_caps_composite_as_independent_strokes(linestyle):
    columns = dict(at=[2, 5], low=[8, 13], high=[8, 20], width=[1.5, 2.5])
    model = minimal_model(dataset={"columns": columns})
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    (line,) = model["series"]
    line.update(
        x="at",
        y="high",
        interval=dict(center="at", low="low", high="high", cap="width"),
        style=dict(color="#003366", alpha=0.5, linewidth=3, linestyle=linestyle),
        dash_stroke=dict(patterns={"--": [2, 1]}, capstyle="butt"),
    )
    native = svgchart.scaffold_fragment(
        model, BAR_FRAME, render_profile=chartprofile.NATIVE_PROFILE
    )
    root = parse_svg(strip_matplotlib_doctype(native["fragment"]))
    paths = [p for p in root.findall(".//{*}path") if "stroke: #003366" in p.get("style", "")]
    # The first observation has equal bounds. Even its coincident caps must
    # paint twice: a single SVG path with two identical subpaths paints once.
    assert len(paths) == 6
    assert paths[0].get("d") == paths[2].get("d")
    assert all("stroke-opacity: 0.5" in p.get("style") for p in paths)
    if linestyle == "--":
        assert all("stroke-dasharray: 6,3" in p.get("style") for p in paths)
