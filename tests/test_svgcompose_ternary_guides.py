"""Unbound ternary guides saved by older readers also carry tick arms and labels."""

import xml.etree.ElementTree as ET

import pytest

from tavotto import svgcompose

NS = "{http://www.w3.org/2000/svg}"


def _guides():
    group = ET.Element(NS + "g")
    for x1, y1, x2, y2 in (
        (10, 90, 90, 90),  # frame edge: both ends on the triangle
        (50, 90, 50, 95),  # outward tick arm
        (50, 85, 50, 95),  # two-sided tick arm
    ):
        ET.SubElement(group, NS + "line", x1=str(x1), y1=str(y1), x2=str(x2), y2=str(y2))
    ET.SubElement(group, NS + "text", x="50", y="99").text = "0.5"
    return group


@pytest.mark.parametrize(
    ("position", "expected"),
    [
        # The imported rectangle leaves the source coordinates as written.
        ([0.1, 0.1, 0.8, 0.8], [[10, 90, 90, 90], [50, 90, 50, 95], [50, 85, 50, 95], [50, 99]]),
        # Half size: edges follow the rectangle, arms and labels keep their size.
        ([0.1, 0.5, 0.4, 0.4], [[10, 50, 50, 50], [30, 50, 30, 55], [30, 45, 30, 55], [30, 59]]),
    ],
)
def test_guides_follow_the_layer_rectangle(position, expected):
    guides = _guides()
    model = {"axes": [{"id": "axis", "kind": "ternary", "rect": [10, 10, 80, 80]}]}
    manifest = {
        "elements": [{"gid": "axes_0", "editable": [{"prop": "position", "value": position}]}]
    }
    roles = {"axes:axis": {"primary_gid": "axes_0"}}
    svgcompose._follow_ternary_guides(
        {"ternary_guides": guides}, model, roles, manifest, [0, 0, 100, 100]
    )
    lines = [[float(n.get(k)) for k in ("x1", "y1", "x2", "y2")] for n in guides[:3]]
    text = [float(guides[3].get(k)) for k in ("x", "y")]
    for actual, want in zip([*lines, text], expected, strict=True):
        assert actual == pytest.approx(want)
