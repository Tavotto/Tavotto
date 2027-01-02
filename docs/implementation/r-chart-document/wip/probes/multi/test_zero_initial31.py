"""Zero-length horizontal lines use CSS initial values independently of device defaults."""

import pytest

from tavotto.rchart import drawing


@pytest.mark.parametrize(
    ("parent", "own", "visible"),
    [
        ("stroke-linecap:initial", "", False),
        ("stroke-dasharray:initial", "", False),
        ("stroke-linecap:initial;stroke-dasharray:initial", "", False),
        ("stroke-linecap:round", "stroke-linecap:initial", False),
        ("stroke-dasharray:4 3", "stroke-dasharray:initial", False),
        ("stroke-linecap:round", "stroke-linecap:inherit", True),
        ("stroke-linecap:initial", "stroke-linecap:square", True),
        ("stroke-linecap:initial", "stroke-linecap:round", True),
        ("stroke-dasharray:initial", "stroke-dasharray:4 3", True),
        ("stroke-dasharray:4 3", "stroke-linecap:initial", True),
        ("stroke-linecap:square", "stroke-dasharray:initial", True),
    ],
)
def test_initial_stops_inheritance_without_erasing_visible_caps_or_dashes(parent, own, visible):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg"><g style="{parent}">'
        f'<path d="M 15 8 L 15 8" style="fill:none;stroke:#214456;{own}"/></g></svg>'
    )
    assert bool(drawing.segments(svg, 80)) is visible


def test_initial_resets_a_device_default_only_on_the_explicit_line():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg"><g class="svglite">'
        '<line x1="1" y1="5" x2="1" y2="5" style="stroke:#122334;stroke-linecap:initial"/>'
        '<line x1="2" y1="5" x2="2" y2="5" style="stroke:#D31278"/>'
        "</g></svg>"
    )
    assert [s[0] for s in drawing.segments(svg, 80)] == ["#D31278"]
