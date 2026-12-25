"""Which bytes of an Origin text box a save touches."""

import struct

from tavotto.engine import origintextbox as box


def _style(face="#ffe080", edge="#c00000", width=2.0, pen=1, margins=(100, 200, 300, 400)):
    style = bytearray(103)

    def ink(c):
        return box._NONE if c == "none" else bytes.fromhex(c[1:]) + b"\x01"

    style[box.FACE : box.FACE + 4] = ink(face)
    style[box.PEN_STYLE] = pen
    struct.pack_into("<H", style, box.PEN_WIDTH, round(500 * width))
    style[box.EDGE : box.EDGE + 4] = ink(edge)
    struct.pack_into("<4H", style, box.MARGINS, *margins)
    return style


def test_a_recoloured_fill_keeps_the_dashed_border_and_unequal_margins():
    source = _style()
    imported, approximate = box.read(source, 0)
    assert approximate
    style, transparency = box.bytes_for(
        {**imported, "bbox_facecolor": "#00ff00"}, imported, source, False
    )
    assert style == {box.FACE: bytes.fromhex("00ff00") + b"\x01"}
    assert transparency is None


def test_switching_a_title_box_off_keeps_its_margins():
    source = _style(margins=(250,) * 4)
    imported, _ = box.read(source, 0)
    style, _ = box.bytes_for({**imported, "bbox_visible": False}, imported, source, False)
    assert set(style) == {box.FACE, box.EDGE}
    for offset, value in style.items():
        source[offset : offset + len(value)] = value
    assert box.read(source, 0)[0] == {"bbox_pad": 0.25}
    on, _ = box.bytes_for(
        {"bbox_visible": True, "bbox_pad": 0.25}, box.read(source, 0)[0], source, False
    )
    assert box.MARGINS not in on


def test_a_custom_named_note_gets_the_default_margin_back_when_its_box_goes():
    source = _style()
    imported, _ = box.read(source, 0)
    style, _ = box.bytes_for({"bbox_visible": False}, imported, source, True)
    assert style[box.MARGINS] == struct.pack("<4H", *[124] * 4)


def test_a_faded_box_with_a_border_is_never_saved_without_asking():
    imported = {("a", "bbox_visible"): False}
    wanted = {
        ("a", "bbox_visible"): True,
        ("a", "bbox_facecolor"): "#0000ff",
        ("a", "bbox_linewidth"): 1.0,
        ("a", "bbox_alpha"): 0.5,
    }
    assert box.faded_border_preview(wanted, imported) == [
        {"gid": "a", "prop": "bbox_facecolor", "value": "#8080ff"},
        {"gid": "a", "prop": "bbox_alpha", "value": 1},
    ]
    # Nothing to ask without a border, or for a box the project already holds.
    assert not box.faded_border_preview({**wanted, ("a", "bbox_edgecolor"): "none"}, imported)
    assert not box.faded_border_preview(wanted, wanted)
