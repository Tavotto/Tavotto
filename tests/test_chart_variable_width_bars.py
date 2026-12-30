"""Signed bar lengths and row thicknesses use different axes."""

import re

import pytest

from tavotto.engine import chartmodel, chartprofile, svgchart
from tavotto.rendercore.svgcheck import parse_svg, strip_matplotlib_doctype
from tests.test_chart_series import BAR_FRAME, scaffold_model


@pytest.mark.parametrize(
    ("horizontal", "floating", "expected"),
    [
        (False, True, [(55, 68, 65, 148), (90, 48, 110, 128)]),
        (True, False, [(80, 163, 120, 173), (120, 118, 180, 138)]),
        (True, True, [(80, 163, 160, 173), (100, 118, 180, 138)]),
    ],
)
def test_width_is_thickness_even_for_negative_bars(horizontal, floating, expected):
    model = scaffold_model()
    series = model["series"][0]
    del series["yerr"]
    series.update(x="center", y="end", width_column="thickness", style={"facecolor": "#167698"})
    if horizontal:
        series.update(x="end", y="center", orientation="horizontal")
    if floating:
        series["baseline_column"] = "start"
    model["dataset"]["columns"] = dict(
        center=[1, 3, 5, 7], start=[2, -1, 0, 1], end=[-2, 3, 1, 2], thickness=[0.5, 1, 0, -0.25]
    )
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    axis = model["axes"][0]
    axis.pop("kind")
    axis.pop("categories")
    axis.update(rect=[40, 28, 160, 160], xlim=[0, 8], ylim=[-4, 4])
    if horizontal:
        axis["xlim"], axis["ylim"] = axis["ylim"], axis["xlim"]
    chartmodel.validate_model(model)
    view = svgchart.scaffold_fragment(model, BAR_FRAME, render_profile=chartprofile.NATIVE_PROFILE)
    svg = parse_svg(strip_matplotlib_doctype(view["fragment"]))
    # Zero and negative thicknesses retain their own rows but never draw a path.
    ids = [f"axes_0.barseries_0.bar_{i}" for i in range(4)]
    assert set(ids) <= {e["gid"] for e in view["manifest"]["elements"]}
    boxes = {}
    for gid in ids:
        for path in svg.findall(f".//*[@id='{gid}']//{{*}}path"):
            assert gid not in boxes
            points = [float(v) for v in re.findall(r"-?[\d.]+", path.get("d"))]
            xs, ys = points[::2], points[1::2]
            boxes[gid] = (min(xs), min(ys), max(xs), max(ys))
    assert boxes == dict(zip(ids[:2], expected, strict=True))
