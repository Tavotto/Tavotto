"""Read a line's label expression and its native point selector from its DataPlot."""

import struct
from dataclasses import dataclass

from . import opju
from .opju import OriginFormatError


@dataclass(frozen=True)
class Expression:
    span: tuple[int, int]
    expanded_size: int
    start: int
    length_fields: tuple[int, ...]
    text: str
    x_at_right: bool
    line_height_em: float


# DataPlot style 0x7C, which Origin 2027 writes when it re-saves a project.
_RESAVED = (44, 616)


def end_expression(raw, at, stop):
    return parse_end_expression(opju.plot_settings(raw, at, stop))


def parse_end_expression(packet):
    span, body = packet

    def word(pos):
        if not 0 <= pos <= len(body) - 4:
            raise OriginFormatError("Truncated DataPlot label settings")
        return struct.unpack_from("<I", body, pos)[0]

    root = word(0)
    versions = {
        0x54: (25, 280),
        0x70: (36, 600),
        0x7C: _RESAVED,
    }
    container = opju.settings_child(body, len(body), tuple(versions))
    if container is None or body[root : root + 8] != bytes.fromhex("3d111111 01000200"):
        raise OriginFormatError("Unknown DataPlot label container")
    child, lengths = container
    size = word(child + 8)
    start = child + 12
    style = start + size
    if not 1 <= size <= 8192 or body[style - 1 : style] != b"\0" or 0 in body[start : style - 1]:
        raise OriginFormatError("Invalid DataPlot label expression")
    version = versions[opju.plot_style_version(body, child)]
    if (word(style), word(style + 4)) != version or body[style + 46 : style + 47] != b"\x09":
        raise OriginFormatError("Unsupported DataPlot point labelling mode")
    # The specified-points list follows the style, frame, label source and
    # formatting records. "0" means End; row numbers can use the same flag.
    pos = style + 8 + word(style + 4)

    def take(length):
        nonlocal pos
        if word(pos) != length:
            raise OriginFormatError("Unknown DataPlot point selection layout")
        pos += 4 + length
        if pos > len(body):
            raise OriginFormatError("Truncated DataPlot label record")
        return body[pos - length : pos]

    if version == _RESAVED:
        # 10.4 rewrites both older layouts as the longer one, plus two ratios.
        if body[style + 8 + word(style + 4) - 16 : pos] != struct.pack("<2d", 0.025, 0.025):
            raise OriginFormatError("Unsupported DataPlot point labelling mode")
        opju.note_resaved_layout("label settings")
    take(16)
    take(12)
    if version != (25, 280):
        palette = take(word(pos))
        if (
            len(palette) < 16
            or palette[:8] != opju.POINT_VALUES
            or len(palette) != 16 + 4 * int.from_bytes(palette[8:12], "little")
        ):
            raise OriginFormatError("Unsupported DataPlot label palette")
    else:
        take(16)
    take(4)
    take(4)
    x_position = take(word(pos))
    if x_position not in (b"\0", b"X2\0"):
        raise OriginFormatError("Unsupported DataPlot label X coordinate")
    take(4)
    if word(pos) != 2 or body[pos + 4 : pos + 6] != b"0\0":
        raise OriginFormatError("DataPlot labels select different worksheet rows")
    expr = body[start : style - 1].decode("utf-8")
    # Font-height percentage offsets measured against the native label baseline
    # for these two settings layouts. The actual glyph widths depend on the font.
    return Expression(
        span,
        len(body),
        start,
        (*lengths, child + 8),
        expr,
        x_position == b"X2\0",
        # 1.375 is measured in Origin 2027 (Arial). A re-saved record no longer
        # says which older layout it came from; the two differ by 1.5% of the
        # font height.
        1.39 if version == (25, 280) else 1.375,
    )


_BLOCKS = ((26, 280), (44, 616))  # setting count and byte length


def circular_mode(plot, expected):
    """Validate which worksheet value supplies every radial label, including row selection."""
    _, body = plot.packet
    at = plot.child + 8
    # The block states its own length; Origin 2027 writes the longer one.
    blocks = [struct.pack("<I", 1) + b"\0" + struct.pack("<II", n, size) for n, size in _BLOCKS]
    head = bytes(body[at : at + 13])
    if head not in blocks:
        raise OriginFormatError("Unsupported radial label expression")
    if head == blocks[1]:
        opju.note_resaved_layout("radial label block")
    style = at + 5
    if body[style + 46 : style + 47] != bytes([expected]):
        raise OriginFormatError("Unsupported radial label source")
    # The variable-length frame, source and colour table precede four pairs of
    # position/selection records. A custom origin, row list or offset changes
    # which points have labels and where those labels belong.
    pos = style + 8 + _BLOCKS[blocks.index(head)][1]
    for i in range(12):
        if pos + 4 > len(body):
            raise OriginFormatError("Incomplete radial label settings")
        size = struct.unpack_from("<I", body, pos)[0]
        start = pos + 4
        pos = start + size
        if pos > len(body) or (
            i >= 3 and (size != (4 if i in (3, 4, 6, 8, 10) else 1) or any(body[start:pos]))
        ):
            raise OriginFormatError("Unsupported radial label offset or row selector")


def row_label_style(record):
    """Position a side-aligned DataPlot label by its baseline, in typographic points."""
    from . import origintext

    size = opju.uint16(record, 122)
    family = origintext.native_family(record, 118)
    if not 0 < size <= 512 or opju.uint16(record, 120) or family is None:
        raise OriginFormatError("Unsupported worksheet label typeface or rotation")
    dx, dy = struct.unpack_from("<hh", record, 126)
    # For these DataPlot labels the Viewer places the baseline one quarter
    # line-height below the row centre. Offsets are percentages of line height.
    height = 1.336 * size
    return dict(
        fontsize=size, x=height * dx / 100, y=height * (dy / 100 - 0.25)
    ), family or origintext.INHERITED_FAMILY
