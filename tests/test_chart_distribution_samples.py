"""A broken closed curve and a shared statistical key preserve their paint order."""

import pytest

from tavotto.rchart import drawing, svg
from tests.test_chartdoc_r_shapes import _source

_INK = (
    "stroke: #113377; stroke-width: 1.2; stroke-dasharray: 3,5; "
    "stroke-linecap: butt; stroke-linejoin: miter; fill: #FFC453;"
)
_BODY = f'<polygon points="1,2 1,12 19,12 19,2 1,2" style="{_INK}"/>'
_KEY = f'<rect x="1" y="2" width="18" height="10" style="{_INK}"/>'


def test_closed_dashes_require_an_unused_body_or_the_exact_swatch_slot():
    owner = svg.Primitive("rect", (1, 2, 19, 12), ("#FFC453", "#113377"), "box")
    registered = dict(data_shapes={"polygon"}, dashed_boxes=[owner], dashed_slots={1})
    assert svg._unread(_source(_BODY + _KEY), **registered) is None
    for changed in (
        _KEY + _BODY,
        _BODY + _BODY,
        _BODY + _KEY + _KEY,
        _BODY.replace("19,2", "18,2"),
        _BODY.replace("#FFC453", "#AF2942"),
        _BODY.replace("1,2 1,12 19,12 19,2 1,2", "1,2 19,2 19,12"),
    ):
        assert svg._unread(_source(changed), **registered)[0] == "r_dashed_line"
    assert svg._unread(_source(_BODY), data_shapes={"polygon"})[0] == "r_dashed_line"
    assert svg._unread(_source(_KEY))[0] == "r_dashed_line"


@pytest.mark.parametrize(
    "source,path,shifted,reversed_path",
    [
        (_BODY, "1,2 1,12 19,12 19,2", "1,12 19,12 19,2 1,2", "1,2 19,2 19,12 1,12"),
        (_KEY, "1,2 19,2 19,12 1,12", "19,2 19,12 1,12 1,2", "1,2 1,12 19,12 19,2"),
    ],
)
def test_box_dashes_compare_a_single_closed_path(source, path, shifted, reversed_path):
    def view(vertices, ink=_INK, width=30):
        marks = (
            f'<defs><clipPath id="panel"><rect x="0" y="0" width="{width}" height="25"/></clipPath></defs>'
            f'<g clip-path="url(#panel)"><path d="M {vertices} Z" style="{ink}"/></g>'
        )
        return drawing.display(_source(marks))

    expected = drawing.display(_source(source))
    assert len(expected) == 1 and expected[0]["kind"] == "polygon"
    assert not drawing._compare(expected, view(path))
    for wrong in (
        view(shifted),
        view(reversed_path),
        view(path, _INK + "stroke-dashoffset: 2;"),
        view(path, _INK.replace("3,5", "5,3")),
        view(path, _INK.replace("3,5", "3,5,3,5")),
        view(path, _INK.replace("1.2", "2.4")),
        view(path, _INK.replace("butt", "round")),
        view(path, _INK.replace("miter", "round")),
        view(path, width=14),
        view("1,2 1,12 19,12"),
        view(path) * 2,
    ):
        assert drawing._compare(expected, wrong)
