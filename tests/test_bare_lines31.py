"""An unadorned line that leaves the page should keep its original draw path."""

import pytest

from tavotto.engine import chartmodel, chartprofile, svgchart
from tests.test_chart_native import native, setup_chart


@pytest.mark.parametrize("style", ["-", "--"])
def test_unadorned_lines_stay_on_the_original_path_when_zoomed(style):
    _, model, _, frame = setup_chart()
    for line in model["series"]:
        line["style"]["linestyle"] = style
    chartmodel.validate_model(model)
    zoom = [dict(gid="axes_0", prop="xlim", value=[0.25, 0.75])]
    result = native(model, frame, zoom)
    previous = svgchart.scaffold_fragment(
        model,
        frame,
        patches=zoom,
        render_profile=chartprofile.NATIVE_PROFILE,
        former_looks=["offpage_paths"],
    )
    assert result["fragment"] == previous["fragment"]
    assert result["manifest"] == previous["manifest"]
    assert all("offpage_paths" not in entry for entry in result.get("archive_looks", []))
