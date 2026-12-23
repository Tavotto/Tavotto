"""A change of coordinate scale travels with the shared chart's ticks and data."""

from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import opju, originchart
from test_chart_native_api import project as _native_project
from test_origin_chart import ENGINE
from test_origin_plot_visibility import IRIS

project = _native_project
LAB = IRIS.parent / "originlab"


def _edit(panel, *ticks, **axis):
    return {
        **panel,
        "patches": [
            *panel["patches"],
            *(dict(gid="axes_0.xticks", prop=k, value=v) for k, v in ticks),
            *(dict(gid="axes_0", prop=k, value=v) for k, v in axis.items()),
        ],
    }


def _labels(view, dim):
    return [
        "".join(g.itertext()).strip()
        for g in ET.fromstring(view["svg"]).iter()
        if g.get("id", "").startswith(f"axes_0.{dim}ticklabels_")
    ]


def _layer(raw):
    fields = {}
    originchart.import_page(raw, ENGINE, fields=fields)
    span = fields["axes:axis", "xscale"][0]
    return opju.sparse(raw, span[0], 100)


@pytest.mark.parametrize(
    ("span", "increment", "expected"),
    [
        (10, 0.5, 0.5),
        (10.0001, 0.5, 2),
        (20.9, 0.5, 2),
        (21, 0.5, 5),
        (44.9, 0.5, 5),
        (45, 0.5, 10),
        (89.9, 0.5, 10),
        (90, 0.5, 20),
        (0.89, 0.01, 0.1),
        (2.1, 0.01, 0.5),
        (4.5, 0.01, 1),
    ],
)
def test_displayed_linear_increment_matches_the_exported_viewer_marks(span, increment, expected):
    from tavotto.engine import chartlogticks

    assert chartlogticks.numeric_interval(span, increment, 20) == expected
