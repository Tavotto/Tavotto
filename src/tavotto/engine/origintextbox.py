"""The background box of an Origin text object.

Offsets were measured by saving Origin 2027 one setting at a time. The style
record holds the brush at 26, the pen style, width and colour at 39, 40 and 42,
and four margins from 86 in tenths of a percent of the font size. The header
holds the fill transparency at 111.
"""

import struct

from . import opju
from .opju import OriginFormatError

STYLE_LENGTH = 103
FACE, PEN_STYLE, PEN_WIDTH, EDGE, MARGINS = 26, 39, 40, 42, 86
TRANSPARENCY = 111
NOTE_MARGIN = 124
# What the figure shows before a box is edited (`overrides.BBOX_DEFAULTS`).
DEFAULTS = {
    "bbox_visible": False,
    "bbox_facecolor": "#ffffff",
    "bbox_edgecolor": "#000000",
    "bbox_linewidth": 0.0,
    "bbox_alpha": 1.0,
    "bbox_pad": 0.3,
}


def read(style, transparency):
    """The painted box as overrides, and whether part of it has no counterpart."""
    if len(style) < MARGINS + 8:
        return {}, False
    face = opju.optional_color(style, FACE)
    edge = opju.optional_color(style, EDGE)
    width = opju.uint16(style, PEN_WIDTH) / 500
    stroked = edge != "none" and width > 0
    if face == "none" and not stroked:
        return {}, False
    margins = struct.unpack_from("<4H", style, MARGINS)
    box = {
        "bbox_visible": True,
        "bbox_facecolor": face,
        "bbox_edgecolor": edge if stroked else "none",
        "bbox_linewidth": width if stroked else 0.0,
        "bbox_pad": sum(margins) / 4000,
    }
    approximate = len(set(margins)) > 1 or (stroked and style[PEN_STYLE] != 0)
    if transparency:
        if stroked or transparency > 100:
            approximate = True
        else:
            box["bbox_alpha"] = 1 - transparency / 100
    return box, approximate


def bytes_for(settings, source):
    """Style bytes by offset, and the header's transparency, for the wanted box."""
    visible = settings["bbox_visible"]
    face = settings["bbox_facecolor"] if visible else "none"
    edge = settings["bbox_edgecolor"] if visible else "none"
    width = settings["bbox_linewidth"] if visible else 0
    pad, alpha = settings["bbox_pad"], settings["bbox_alpha"] if visible else 1
    if not all(type(x) in (int, float) for x in (width, pad, alpha)):
        raise OriginFormatError("Invalid native text box")
    if not (0 <= width <= 100 and 0 <= pad <= 50 and 0 <= alpha <= 1):
        raise OriginFormatError("Invalid native text box")
    if alpha < 1 and edge != "none" and width:
        raise OriginFormatError("A native text box fades only its fill")

    def ink(value):
        if value == "none":
            return bytes.fromhex("fcffffff")
        return opju.color_bytes(value, bytes(4))

    style = {
        FACE: ink(face),
        PEN_STYLE: bytes(1),
        PEN_WIDTH: struct.pack("<H", round(500 * width)),
        EDGE: ink(edge if width else "none"),
    }
    if visible:
        style[MARGINS] = struct.pack("<4H", *[round(1000 * pad)] * 4)
    elif any(source[MARGINS : MARGINS + 8]):
        # A note keeps Origin's default margins once its box is off.
        style[MARGINS] = struct.pack("<4H", *[NOTE_MARGIN] * 4)
    return style, bytes([round(100 * (1 - alpha))])
