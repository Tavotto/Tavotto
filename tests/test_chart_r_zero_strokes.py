"""CSS resets around a native SVG also apply to coincident error-bar endpoints."""

import pytest

from tavotto.rchart import drawing

_RESET = "stroke-linecap:initial;stroke-dasharray:initial"


@pytest.mark.parametrize(
    "outer,inner,visible",
    [
        ("stroke-linecap:initial", "", False),
        ("stroke-dasharray:initial", "", False),
        (_RESET, "", False),
        ("stroke-linecap:round", "stroke-linecap:initial", False),
        ("stroke-linecap:round", "stroke-linecap:inherit", True),
        ("stroke-dasharray:3,1", "stroke-dasharray:initial", False),
        ("stroke-dasharray:3,1", "stroke-dasharray:inherit", True),
        (_RESET, "stroke-linecap:square", True),
        (_RESET, "stroke-dasharray:3,1", True),
        ("stroke-linecap:round", "stroke-dasharray:initial", True),
        ("stroke-dasharray:3,1", "stroke-linecap:initial", True),
    ],
)
def test_initial_resets_each_inherited_line_property(outer, inner, visible):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg"><g style="{outer}">'
        f'<path d="M 2 2 L 2 2" style="fill:none;stroke:#19506C;stroke-opacity:0.5;{inner}"/>'
        "</g></svg>"
    )
    assert len(drawing.segments(svg, 80)) == int(visible)


def test_initial_overrides_the_device_round_cap_for_just_one_segment():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg"><g class="svglite">'
        '<line x1="1" y1="5" x2="1" y2="5" style="stroke:#122334;stroke-linecap:initial"/>'
        '<line x1="2" y1="5" x2="2" y2="5" style="stroke:#D31278"/>'
        "</g></svg>"
    )
    assert [stroke[0] for stroke in drawing.segments(svg, 80)] == ["#D31278"]
