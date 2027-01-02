"""Compare the effective clip of each data label, including when its anchor is outside."""

import pytest

from tavotto.rchart import Refusal, drawing, svg


def _scene(clip="panel", *, y=32, angle=0, cover=None, front=True, metrics=None):
    strip = ""
    if cover:
        x, top = cover
        strip = f'<rect x="{x}" y="{top}" width="1" height="1" fill="#EA4015"/>'
    label = (
        f'<text textLength="20" transform="translate(40,{y}) rotate({angle})" '
        'style="font-size: 10px; fill: #233070">gy</text>'
    )
    for area in (clip,) if isinstance(clip, str) else clip or ():
        label = f'<g clip-path="url(#{area})">{label}</g>'
    picture = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 80">
        <defs>
          <clipPath id="page"><rect width="100" height="80"/></clipPath>
          <clipPath id="panel"><rect x="20" y="30" width="60" height="40"/></clipPath>
          <clipPath id="near"><rect x="20" y="30.5" width="60" height="40"/></clipPath>
          <clipPath id="moved"><rect x="20" y="30.51" width="60" height="40"/></clipPath>
          <clipPath id="narrow"><rect x="20" y="30" width="59" height="40"/></clipPath>
          <clipPath id="columns"><rect x="20" width="60" height="80"/></clipPath>
          <clipPath id="row"><rect y="30" width="100" height="40"/></clipPath>
          <clipPath id="remote"><rect width="100" height="8"/></clipPath>
        </defs>
        {strip + label if front else label + strip}
        </svg>"""
    if metrics is not None:
        metrics = zip(svg.landmarks(picture, 100, set())["texts"], metrics, strict=True)
    return drawing.display(picture, text_metrics=metrics, text_clips=True)


def test_unchanged_label_still_needs_the_same_clip():
    assert not drawing._compare(_scene(None), _scene("page"))
    assert not drawing._compare(_scene(), _scene("near"))
    assert not drawing._compare(_scene(), _scene(("row", "columns")))
    for different in (None, "page", "moved", "narrow", ("panel", "remote")):
        assert drawing._compare(_scene(), _scene(different))


@pytest.mark.parametrize(
    ("position", "angle", "covered", "visible"),
    [(32, 0, (43, 26), (43, 30)), (39, -45, (43, 26), (42, 34))],
)
def test_order_depends_on_the_visible_part_of_each_label(position, angle, covered, visible):
    def swapped(clip, where):
        before, after = (
            _scene(clip, y=position, angle=angle, cover=where, front=front)
            for front in (True, False)
        )
        return [d["code"] for d in drawing._compare(before, after)]

    assert swapped(None, covered) == ["paint_order"]
    assert swapped("panel", covered) == []
    assert swapped("panel", visible) == ["paint_order"]
    if angle:
        # Inside the bounds of the clipped label, outside the rotated ink.
        assert swapped("panel", (48, 34)) == []


def test_a_completely_hidden_label_does_not_cover_the_title():
    above = _scene(y=23, cover=(43, 20))
    below = _scene(y=23, cover=(43, 20), front=False)
    assert not drawing._compare(above, below)
    assert drawing._compare(above, _scene(None, y=23, cover=(43, 20)))


def test_only_a_measured_descender_extends_below_the_upper_clip():
    def swapped(metrics):
        return drawing._compare(
            _scene(y=29, cover=(44, 31), metrics=metrics),
            _scene(y=29, cover=(44, 31), front=False),
        )

    assert not swapped(((7, 0),))
    assert [d["code"] for d in swapped(((7, 2.75),))] == ["paint_order"]


def _titles(panel_top, swap=False):
    # The panel and title have different colours and share an exact anchor.
    def word(ink):
        return (
            f'<text x="35" y="20" style="font-size:12px; fill:{ink}" textLength="28">Repeat</text>'
        )

    title = word("#234165")
    label = f'<g clip-path="url(#panel)">{word("#CC1F36")}</g>'
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 80">
    <defs><clipPath id="panel"><rect x="20" y="{panel_top}" width="60" height="40"/></clipPath></defs>
    {title + label if swap else label + title}
    </svg>"""


@pytest.mark.parametrize("top, expected", [(30, []), (15, ["paint_order"])])
def test_swapping_title_and_data_label_only_counts_if_both_are_visible(top, expected):
    before, after = _titles(top), _titles(top, True)
    old = drawing.display(before)
    assert old == [dict(mark, kind="text") for mark in svg.landmarks(before, 100, set())["texts"]]
    measured = [(mark, (8, 0)) for mark in svg.landmarks(before, 100, set())["texts"]]
    source = drawing.display(before, text_metrics=measured)
    assert len(source) == 2
    assert [d["code"] for d in drawing.compare_svg(source, after)] == expected
    assert drawing.compare_svg(source, before.replace("Repeat", "Other", 1))


@pytest.mark.parametrize("indices", [[], [0], [0, 1, 1], [1, 0], [1, 1]])
def test_metrics_must_cover_every_text_in_its_original_order(indices):
    picture = _titles(30)
    words = svg.landmarks(picture, 100, set())["texts"]
    with pytest.raises(Refusal) as exc:
        drawing.display(picture, text_metrics=[(words[i], (8, 0)) for i in indices])
    assert exc.value.reason_code == "r_label_layout"


def test_half_point_allowance_never_hides_a_visibility_change():
    hidden, visible = _scene(y=30), _scene(y=30.2)
    assert drawing._compare(hidden, visible)
    assert drawing._compare(visible, hidden)
    assert drawing._compare(_scene(y=30.2), _scene("near", y=30.2))
    assert not drawing._compare(_scene(y=30), _scene(y=29.8))
