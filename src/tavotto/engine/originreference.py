"""Axis reference-line collections stored as typed properties in an Origin graph layer."""

import struct
from dataclasses import dataclass

from . import opju

# These property IDs describe the visibility flags, pen, position, formula and scope.
_LINE_FIELDS = (2, 38, 39, 40, 126, 165, 176, 192, 194, 195, 227, 228, 229, 230, 231, 248, 249, 258)


def _values(packet, expected, *, version=b"\x0a\x04"):
    if packet[:2] != version or len(packet) < 3 or 3 + packet[2] > len(packet):
        return None
    mask = opju.property_mask(packet)
    if mask is None or opju.property_bits(mask) != expected:
        return None
    return 3 + packet[2]


@dataclass
class ReferenceLine:
    group: tuple[int, int, int]
    record: tuple[int, int, int]
    record_count: int
    pen: dict
    style: dict


def _line_pen(row, cursor):
    flags_at = cursor
    flags, cursor = opju.varint(row, cursor)
    if flags not in (0, 1 << 18):
        return None
    pen = {"visible": (flags_at, cursor)}
    values = {}
    for prop in ("color", "linewidth", "linestyle"):
        at = cursor
        values[prop], cursor = opju.varint(row, cursor)
        pen[prop] = (at, cursor)
    return flags, pen, values, cursor


def panel_records(packet):
    """The panel reference follows the counted collection on the same scale."""
    p = _values(packet, (183, 192, 198, 199, 200, 232, 234, 238), version=b"\x0d\x04")
    if p is None:
        raise opju.OriginFormatError("Unsupported bridge panel axis")
    for _ in range(2):
        _, p = opju.varint(packet, p)
    return _bound_records(packet, p)


def _bound_records(packet, p):
    n, p = opju.varint(packet, p)
    if n > len(packet) - p:
        raise opju.OriginFormatError("Truncated axis reference collection")
    rows = []
    for _ in range(n):
        first = p
        size, p = opju.varint(packet, p)
        # Only a Begin/End pair is editable here. Other collections still
        # need to be walked to reach the worksheet grouping reference.
        if n == 2:
            rows.append((first, p, p + size))
        p += size
        if p > len(packet):
            raise opju.OriginFormatError("Invalid axis reference extent")
    return rows, p


def _bound_pen(row, i, linestyles):
    cursor = _values(row, _LINE_FIELDS, version=b"\x0d\x04")
    if cursor is None or (decoded := _line_pen(row, cursor)) is None:
        return None
    flags, pen, values, cursor = decoded
    if cursor + 4 >= len(row) or row[cursor : cursor + 4] != bytes(4):
        return None
    # The double is cached at the last scale limits. Only the typed
    # Begin/End selector anchors the line after zooming or regrouping.
    _, cursor = opju.decode_number(row, cursor + 5, row[cursor + 4])
    _, cursor = opju.varint(row, cursor)
    if (
        row[cursor:] != b"\x01\xff\x12" + bytes((2 + 2 * i, 1, 0)) + b"\x03All\0"
        or values["color"] > 0xFFFFFFFF
        or values["linestyle"] >= len(linestyles)
    ):
        return None
    return flags, pen, values


def _panel_bounds(cartesian, dim, linestyles):
    packet = cartesian.scale_record(dim)
    group = cartesian.scale_spans[dim]
    offset = group[1]
    rows, _ = panel_records(packet)
    if len(rows) != 2:
        return None
    lines = {}
    for i, (first, start, end) in enumerate(rows):
        row = packet[start:end]
        decoded = _bound_pen(row, i, linestyles)
        if decoded is None:
            return None
        flags, pen, values = decoded
        style = dict(
            visible=bool(flags),
            color=opju.color(struct.pack("<I", values["color"]), 0),
            linewidth=values["linewidth"] / 500,
            linestyle=linestyles[values["linestyle"]],
        )
        key = dim + ("_start" if i == 0 else "_end")
        lines[key] = ReferenceLine(
            group, (offset + first, offset + start, offset + end), len(rows), pen, style
        )
    return lines


def panel_bounds(cartesian, linestyles):
    """Leave unfamiliar selectors and formulas unbound, with the import diagnostic intact."""
    try:
        x = _panel_bounds(cartesian, "x", linestyles)
        y = _panel_bounds(cartesian, "y", linestyles)
    except opju.OriginFormatError:
        return {}
    return {**x, **y} if x and y else {}
