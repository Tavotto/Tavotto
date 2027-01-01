"""Axis reference-line collections stored as typed properties in an Origin graph layer."""

import re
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
    upgraded: bool = False  # read from the record version a re-save writes
    follows_grid: bool = False

    def edited_record(self, body, edits):
        first, start, end = self.record
        record = bytearray(body[start:end])
        for prop, value in sorted(
            edits.items(), key=lambda pair: self.pen[pair[0]][0], reverse=True
        ):
            a, b = self.pen[prop]
            record[a:b] = opju.encode_varint(value)
        return first, end, opju.encode_varint(len(record)) + record


def read(body, group, dimension, linestyles):
    """Resolve one whole-layer mean only when the record explicitly supplies its formula."""
    expression = f"Mean(plotdata(*, {dimension.upper()}))".encode("ascii")
    found = _one_formula(body, group, expression, b"\x0a\x04", linestyles)
    if found is None:
        # Origin 2027 upgrades the record without changing its fields.
        found = _one_formula(body, group, expression, b"\x0d\x04", linestyles)
        if found and found[1]:
            found[1].upgraded = True
    return found[1] if found else None


def identity_collections(cartesian, linestyles):
    """Resolve the y=x guide and the dormant records that own its sibling label slots."""
    known = {}
    identity = None
    for dim, span in cartesian.scale_spans.items():
        try:
            result = _one_formula(
                cartesian.body, span, b"x" if dim == "y" else None, b"\x0d\x04", linestyles
            )
        except opju.OriginFormatError:
            continue
        if result:
            known[dim], line = result
            if dim == "y":
                identity = line
    return identity, known if identity else {}


def _one_formula(body, group, expression, version, linestyles):
    _, start, end = group
    packet = body[start:end]
    p = _values(packet, (192,), version=version)
    if p is None:
        return None
    count, p = opju.varint(packet, p)
    line = None
    for _ in range(count):
        first = p
        size, begin = opju.varint(packet, p)
        p = begin + size
        if p > len(packet):
            return None
        row = packet[begin:p]
        cursor = _values(row, _LINE_FIELDS, version=version)
        if cursor is None:
            return None
        flags, cursor = opju.varint(row, cursor)
        if flags == 0:
            continue
        if flags != 1 << 18 or line is not None or expression is None:
            return None
        pen, values = {}, {}
        for prop in ("color", "linewidth", "linestyle"):
            at = cursor
            values[prop], cursor = opju.varint(row, cursor)
            pen[prop] = (at, cursor)
        if row[cursor : cursor + 5] != b"\0\0\0\0\x65":
            return None
        pen["own"] = (cursor + 5, opju.varint(row, cursor + 5)[1])
        _, cursor = opju.varint(row, cursor + 5)
        # Scope, selection and source expression must all agree. The cached
        # value cannot decide whether a line follows the data after an edit.
        if (
            row[cursor:]
            != b"\x01\xff\x12\x00\x01" + bytes([len(expression)]) + expression + b"\x03All\0"
        ):
            return None
        if values["color"] > 0xFFFFFFFF or values["linestyle"] >= len(linestyles):
            return None
        color = opju.color(struct.pack("<I", values["color"]), 0)
        style = dict(
            color=color,
            linewidth=values["linewidth"] / 500,
            linestyle=linestyles[values["linestyle"]],
        )
        line = ReferenceLine(group, (start + first, start + begin, start + p), count, pen, style)
    return (count, line) if p == len(packet) else None


def sample_percentiles(cartesian, dimension, source_dimension, linestyles):
    """Decode the active percentile expression, scope and pen of each reference."""
    packet = cartesian.scale_record(dimension)
    fields = (
        123,
        135,
        136,
        143,
        159,
        160,
        161,
        165,
        183,
        192,
        193,
        196,
        197,
        198,
        199,
        200,
        201,
        232,
        234,
        238,
        267,
        268,
        269,
    )
    p = _values(packet, fields, version=b"\x0d\x04")
    if p is None:
        raise opju.OriginFormatError("Unresolved reference-line axis properties")
    for _ in range(7):
        _, p = opju.varint(packet, p)
    size, p = opju.varint(packet, p)
    count, p = opju.varint(packet, p + size)
    if count > len(packet) - p:
        raise opju.OriginFormatError("Truncated reference-line collection")
    group = cartesian.scale_spans[dimension]
    start = group[1]
    expressions = {
        f"{name}(plotdata(*, {source_dimension}))".encode("ascii"): rank
        for name, rank in (("Min", 0), ("Median", 50), ("Max", 100))
    }
    guides = {}
    for index in range(1, count + 1):
        first = p
        size, j = opju.varint(packet, p)
        p = j + size
        row = packet[j:p]
        at = _values(row, _LINE_FIELDS, version=b"\x0d\x04")
        if len(row) != size or at is None:
            raise opju.OriginFormatError("Incomplete reference-line record")
        flags, at = opju.varint(row, at)
        if not flags:
            continue
        if flags != 1 << 18:
            raise opju.OriginFormatError("Unresolved reference-line expression flags")
        slots, values = {}, {}
        for prop in ("color", "linewidth", "linestyle"):
            left = at
            values[prop], at = opju.varint(row, at)
            slots[prop] = (left, at)
        if row[at : at + 5] != b"\0\0\0\0\x65":
            raise opju.OriginFormatError("Unresolved reference-line position")
        slots["own"] = (at + 5, opju.varint(row, at + 5)[1])
        _, at = opju.varint(row, at + 5)
        if row[at : at + 5] != b"\x01\xff\x12\0\0":
            raise opju.OriginFormatError("Unresolved reference-line source")
        n, at = opju.varint(row, at + 5)
        expr = bytes(row[at : at + n])
        rank = expressions.get(expr)
        if rank is None:
            m = re.fullmatch(
                rb"percentile\(plotdata\(\*, "
                + source_dimension.encode("ascii")
                + rb"\), (\d{1,3})\)",
                expr,
            )
            if m is None or int(m[1]) > 100:
                raise opju.OriginFormatError("Unresolved statistical reference expression")
            rank = int(m[1])
        if (
            row[at + n :] != b"\x03All\0"
            or values["color"] > 0xFFFFFFFF
            or values["linestyle"] >= len(linestyles)
        ):
            raise opju.OriginFormatError("Unresolved reference-line scope or pen")
        style = dict(
            color=opju.color(struct.pack("<I", values["color"]), 0),
            linewidth=values["linewidth"] / 500,
            linestyle=linestyles[values["linestyle"]],
        )
        line = ReferenceLine(group, (start + first, start + j, start + p), count, slots, style)
        guides[index] = (rank, line)
    return guides


# Formula collections in scale packets with the extended Cartesian grid properties.
_GRID_FIELDS = (123, 159, 160, 161, 165, 192, 193, 196, 197, 198, 199, 200)
_GRID_TAIL = (232, 234, 238, 267)
_GRID_EXTENDED = _GRID_FIELDS + (212,) + _GRID_TAIL + (278, 283, 284, 285, 286, 287, 289, 290)
_NUMBER = rb"([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)"
_PROPORTIONAL = re.compile(_NUMBER + rb"\*Y/" + _NUMBER)
_RECIPROCAL = re.compile(_NUMBER + rb"/\(" + _NUMBER + rb" \* x\)")


def _power_relation(dim, expression):
    # These are equations for the *named* coordinate, so X = aY/b
    # and Y = b/(aX) have the same normalized coefficient b/a.
    if len(expression) > 128:
        return None
    match = (_PROPORTIONAL if dim == "x" else _RECIPROCAL).fullmatch(expression)
    if not match:
        return None
    left, right = map(float, match.groups())
    if not (left > 0 and right > 0):
        return None
    factor = right / left if dim == "x" else left / right
    if not 0 < factor < float("inf"):
        return None
    return dict(factor=factor, exponent=1 if dim == "x" else -1)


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
    pen["own"] = (cursor, opju.varint(row, cursor)[1])
    _, cursor = opju.varint(row, cursor)
    if (
        row[cursor:] != b"\x01\xff\x12" + bytes((2 + 2 * i, 1, 0)) + b"\x03All\0"
        or values["color"] > 0xFFFFFFFF
        or values["linestyle"] >= len(linestyles)
    ):
        return None
    return flags, pen, values


def dormant_bounds(packet, pos, linestyles):
    """Only count a full, disabled Begin/End pair. Inherited ink is idle here."""
    try:
        rows, _ = _bound_records(packet, pos)
        for i, (_, start, end) in enumerate(rows):
            decoded = _bound_pen(packet[start:end], i, linestyles)
            if decoded is None or decoded[0]:
                return 0
        return len(rows)
    except opju.OriginFormatError:
        return 0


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


def _power_collection(cartesian, dim, linestyles):
    version = b"\x0d\x04"
    packet = cartesian.scale_record(dim)
    group = cartesian.scale_spans[dim]
    start = group[1]
    for extra, fields in (
        (False, _GRID_FIELDS + _GRID_TAIL + (289, 290)),
        (True, _GRID_EXTENDED),
        (True, (88,) + _GRID_EXTENDED),
    ):
        p = _values(packet, fields, version=version)
        if p is not None:
            break
    else:
        return None
    for _ in range(4 + (88 in fields)):
        _, p = opju.varint(packet, p)
    count, p = opju.varint(packet, p)
    if not 2 < count <= 258:
        return None
    lines = {}
    tail = b"\x03All\0" + (b"\0" if extra else b"")
    for index in range(1, count + 1):
        first = p
        size, begin = opju.varint(packet, p)
        p = begin + size
        if p > len(packet):
            return None
        row = packet[begin:p]
        cursor = _values(row, _LINE_FIELDS + ((292,) if extra else ()), version=version)
        if cursor is None:
            return None
        decoded = _line_pen(row, cursor)
        if decoded is None:
            return None
        flags, pen, values, cursor = decoded
        if index <= 2:
            # Only the actual inactive Begin and End records can be skipped.
            # A hidden formula must retain its slot in the editable line list.
            if flags or row[cursor : cursor + 5] != b"\0\0\0\0\x50":
                return None
            _, cursor = opju.varint(row, cursor + 13)
            if row[cursor:] != b"\x01\xff\x12" + bytes((index * 2, 1, 0)) + tail:
                return None
            continue
        if row[cursor : cursor + 5] != b"\0\0\0\0\x64":
            return None
        # 这个数的最低位是“用自己的颜色”；为 0 时 Origin 按主网格颜色画。
        at = cursor + 5
        marker, cursor = opju.varint(row, at)
        pen["own"] = (at, cursor)
        if row[cursor : cursor + 5] != b"\x01\xff\x12\x00\x02":
            return None
        length, cursor = opju.varint(row, cursor + 5)
        if row[cursor + length :] != tail:
            return None
        relation = _power_relation(dim, row[cursor : cursor + length])
        if not relation or values["color"] > 0xFFFFFFFF or values["linestyle"] >= len(linestyles):
            return None
        style = dict(
            visible=bool(flags),
            color=opju.color(struct.pack("<I", values["color"]), 0),
            linewidth=values["linewidth"] / 500,
            linestyle=linestyles[values["linestyle"]],
        )
        lines[f"RL{dim.upper()}{index}"] = (
            relation,
            ReferenceLine(
                group,
                (start + first, start + begin, start + p),
                count,
                pen,
                style,
                follows_grid=not marker & 1,
            ),
        )
    return count, lines


def power_collections(cartesian, linestyles):
    """Bind both families atomically. Never evaluate project code or infer missing equations."""
    lines = {}
    known = {}
    for dim in "xy":
        if dim not in cartesian.scale_spans:
            return {}, {}
        try:
            result = _power_collection(cartesian, dim, linestyles)
        except opju.OriginFormatError:
            return {}, {}
        if result is None:
            return {}, {}
        known[dim], family = result
        lines.update(family)
    if len(lines) > 256:
        return {}, {}
    return lines, known
