"""The background box of an Origin text object.

Offsets were measured by saving Origin 2027 one setting at a time. The style
record holds the brush at 26, the pen style, width and colour at 39, 40 and 42,
and four margins from 86 in tenths of a percent of the font size. The header
holds the fill transparency at 111.
"""

import re
import struct

from . import opju, origintext
from .chartfields import TEXT_BOX_MARGIN_RANGE_VALUES
from .opju import OriginFormatError
from .patchspec import make_patch

STYLE_LENGTH = 103
FACE, PEN_STYLE, PEN_WIDTH, EDGE, MARGINS = 26, 39, 40, 42, 86
TRANSPARENCY = 111
NOTE_MARGIN = 124
_NONE = bytes.fromhex("fcffffff")
# What the figure shows before a box is edited (`overrides.BBOX_DEFAULTS`).
DEFAULTS = {
    "bbox_visible": False,
    "bbox_facecolor": "#ffffff",
    "bbox_edgecolor": "#000000",
    "bbox_linewidth": 0.0,
    "bbox_alpha": 1.0,
    "bbox_pad": 0.3,
}


# Where a note's text starts inside the box Origin anchors. The reader and the
# writer both go through `note_offsets`, so a saved copy reads back as drawn.
#: The Arial baseline under the top of the text rectangle, per em.
_ARIAL_BASELINE_EM = 0.945
#: A SimSun install saves one line about 1.0 em high; an Arial one 1.12 to 1.17.
#: 142 distinct notes in the local samples: one-line heights of 0.99 to 1.02 em
#: and 1.12 upwards, none between, so anything else keeps the older rule.
_SIMSUN_LINE_EM = (0.97, 1.05)
#: The saved height that reads as one Arial line, per em.
_ONE_LINE_BOX_EM = 1.007
_SCRIPTS = re.compile(r"\\[-+=]\(|\$[_^]\{")


def arial_line_height(rows, face):
    """The height per line, in em, to save a rewritten SimSun note with.

    Several lines are read from the box with the face's own line height; one line
    falls in the SimSun window, so both baselines are where Origin puts them.
    """
    return _ONE_LINE_BOX_EM if rows == 1 else origintext.line_height_em(face)


def has_scripts(text):
    """Whether the note keeps the older placement because of its scripts."""
    return bool(_SCRIPTS.search(text))


def note_offsets(style, *, em, height, rows, drop, text, rotated):
    """The left and top margins and the last baseline below the text's top, in pt.

    ``height`` is the saved rectangle's, ``em`` the line's largest font size and
    ``drop`` what several lines take.  Turned notes and notes with scripts are
    left as they were read before.
    """
    plain = not rotated and not _SCRIPTS.search(text)
    if rows == 1:
        low, high = _SIMSUN_LINE_EM
        simsun = plain and low <= height / em <= high
        drop = _ARIAL_BASELINE_EM * em if simsun else height * 0.8
    if not plain or len(style) < MARGINS + 8 or not read(style, 0)[0].get("bbox_visible"):
        return 0.0, 0.0, drop
    left, top = struct.unpack_from("<2H", style, MARGINS)
    return left * em / 1000, top * em / 1000, drop


def unequal_margins(style):
    """Left, top, right and bottom as multiples of the font size; None when equal."""
    if len(style) < MARGINS + 8:
        return None
    margins = [m / 1000 for m in struct.unpack_from("<4H", style, MARGINS)]
    low, high = TEXT_BOX_MARGIN_RANGE_VALUES
    if len(set(margins)) == 1 or not all(low <= m <= high for m in margins):
        return None
    return margins


def read(style, transparency):
    """The box as overrides, and whether Origin paints it differently."""
    if len(style) < MARGINS + 8:
        return {}, False
    face = opju.optional_color(style, FACE)
    edge = opju.optional_color(style, EDGE)
    width = opju.uint16(style, PEN_WIDTH) / 500
    stroked = edge != "none" and width > 0
    margins = struct.unpack_from("<4H", style, MARGINS)
    pad = sum(margins) / 4000
    if face == "none" and not stroked:
        # A margin somebody set stays with the text while its box is off.
        custom = margins not in ((0,) * 4, (NOTE_MARGIN,) * 4)
        return ({"bbox_pad": pad} if custom else {}), False
    box = {
        "bbox_visible": True,
        "bbox_facecolor": face,
        "bbox_edgecolor": edge if stroked else "none",
        "bbox_linewidth": width if stroked else 0.0,
        "bbox_pad": pad,
    }
    approximate = len(set(margins)) > 1 or (stroked and style[PEN_STYLE] != 0)
    if 0 < transparency <= 100:
        box["bbox_alpha"] = 1 - transparency / 100
        approximate = approximate or stroked
    return box, approximate


def faded_border_preview(requested, imported):
    """Offer a solid fill where an edit would leave Origin unable to match.

    Origin fades a box's fill but never its border. The proposal shows the fill as
    it looks on white, with the border unfaded, and the user confirms it.
    """
    patches = []
    for (gid, prop), alpha in requested.items():
        if prop != "bbox_alpha" or type(alpha) not in (int, float) or not 0 <= alpha < 1:
            continue
        keys = [(gid, key) for key in DEFAULTS]
        now = {key: requested.get((gid, key), DEFAULTS[key]) for _, key in keys}
        if all(requested.get(key) == imported.get(key) for key in keys):
            continue
        if not (
            now["bbox_visible"] and now["bbox_edgecolor"] != "none" and now["bbox_linewidth"] > 0
        ):
            continue
        face = now["bbox_facecolor"]
        if face != "none":
            channels = bytes.fromhex(face[1:])
            face = "#" + bytes(int(255.5 - (255 - c) * alpha) for c in channels).hex()
        patches += [
            make_patch(gid, "bbox_facecolor", face),
            make_patch(gid, "bbox_alpha", 1),
        ]
    return patches


def bytes_for(wanted, imported, source, marked):
    """Style bytes to replace by offset, and the header's transparency or None.

    ``wanted`` holds the box edits and ``imported`` what the project's box was read
    as. Only what differs is written, so a dashed border or unequal margins stay.
    ``marked`` says Origin's default margin is what identifies this text object.
    """
    had = imported.get("bbox_visible", False)
    before = {**DEFAULTS, **imported}
    now = {**before, **wanted}
    changed = {key for key in DEFAULTS if now[key] != before[key]}
    visible = now["bbox_visible"]
    if not visible:
        if not had:
            return {}, None
        style = {FACE: _NONE, EDGE: _NONE}
        margins = struct.pack("<4H", *[NOTE_MARGIN] * 4)
        if marked and source[MARGINS : MARGINS + 8] != margins:
            style[MARGINS] = margins
        return style, None
    width, pad, alpha = now["bbox_linewidth"], now["bbox_pad"], now["bbox_alpha"]
    if not all(type(x) in (int, float) for x in (width, pad, alpha)):
        raise OriginFormatError("Invalid native text box")
    if not (0 <= width <= 100 and 0 <= pad <= 50 and 0 <= alpha <= 1):
        raise OriginFormatError("Invalid native text box")

    def ink(value, at):
        return _NONE if value == "none" else opju.color_bytes(value, source[at : at + 4])

    style = {}
    if not had or "bbox_facecolor" in changed:
        style[FACE] = ink(now["bbox_facecolor"], FACE)
    if not had or changed & {"bbox_edgecolor", "bbox_linewidth"}:
        style[PEN_WIDTH] = struct.pack("<H", round(500 * width))
        style[EDGE] = ink(now["bbox_edgecolor"] if width else "none", EDGE)
    if not had:
        style[PEN_STYLE] = bytes(1)
    if "bbox_pad" in changed or (not had and "bbox_pad" not in imported):
        style[MARGINS] = struct.pack("<4H", *[round(1000 * pad)] * 4)
    transparency = None
    if not had or "bbox_alpha" in changed:
        transparency = bytes([round(100 * (1 - alpha))])
    return style, transparency
