"""Attached drawing lines and worksheet-linked scatter drop lines."""

import struct

from . import chartmodel, opju, originaxisstyle, originrowgroups, origintext

_MAX_SEGMENTS = 256
_ARROW_RECORD = bytes.fromhex("92111111 01000100")
# Origin 2027 writes version 2: the same three words followed by a zero word.
_ARROW_RECORD_104 = bytes.fromhex("92111111 02000100")


def head_size(width, length):
    # Nominal dimensions use 70 units per inch, in steps of 1/500.
    return [v * 72 / 35000 for v in (width, length)]


def end_head(record):
    if record[0] != 2 or record[17] != 2 or any(record[96:100]) or opju.uint16(record, 108) != 1:
        raise opju.OriginFormatError("Unsupported drawing arrow style")
    return head_size(*struct.unpack_from("<II", record, 112))


def drawing_body(raw, hi, end):
    size, begin = opju.varint(raw, hi + 2)
    if begin + size > end:
        raise opju.OriginFormatError("Truncated Origin drawing line")
    return opju.sparse(raw[begin : begin + size], 0, 120), (begin, begin + size)


def drawing_pen(raw, header, record, *, scale=1):
    lo, hi = header
    values = opju.sparse(raw[lo:hi], 0, 111)
    return dict(
        visible=not bool(values[40] & 16),
        color=opju.color(values, 107),
        linestyle=opju.LINE_PENS[record[18]].style,
        linewidth=origintext.page_points(opju.uint16(record, 19) / 500, scale),
    )


def bind_pen(header, body, index, remember, *, scale=1):
    gid = f"axes_0.lines_{index}"
    remember(gid, "color", header, 107, "arrow_color")
    remember(gid, "visible", header, 40, "object_visible")
    remember(gid, "linewidth", body, *originaxisstyle.point_field(19, scale, "arrow_width"))


def segments(raw, headers, end, axis, first, remember, *, unit, scale):
    """Drawing endpoints are independent of every worksheet and its row count."""
    plain, arrows, extra = [], [], []
    partial = False
    for h, lo, hi in headers(42):
        if h[:3] != b"\0\0\x22" or h[35] != 0x90 or h[41] != 1 or raw[hi : hi + 2] != b"\0\x80":
            continue
        try:
            rec, body = drawing_body(raw, hi, end)
            mode = h[40] & ~16
            relative = mode in (0, 1)
            dash = rec[18]
            group = extra if mode == 0 or dash else arrows if rec[17] else plain
            if (
                len(group) >= _MAX_SEGMENTS
                or mode not in (0, 1, 2, 0xC2)
                or rec[0] != 2
                or dash >= len(opju.LINE_PENS)
                or any(rec[23:26] + rec[110:112])
                or rec[26] != int(not relative)
                or not opju.uint16(rec, 19)
                or axis["xscale"] != "linear"
                or axis["yscale"] != "linear"
            ):
                raise opju.OriginFormatError("Unsupported drawing line")
            if rec[17]:
                head = end_head(rec)
                if not all(0 < size <= 100 for size in head):
                    raise opju.OriginFormatError("Invalid drawing arrow size")
            elif any(rec[21:23] + rec[96:100] + rec[108:110]):
                raise opju.OriginFormatError("Unsupported drawing line style")
            else:
                head = [0, 0]
            xs = struct.unpack_from("<2d", rec, 32)
            ys = struct.unpack_from("<2d", rec, 64)
            # Layer and page fractions run downwards. Data coordinates
            # alone follow a change to the axis limits.
            points = [[x, 1 - y if relative else y] for x, y in zip(xs, ys, strict=True)]
            limits = ((0, 1), (0, 1)) if relative else (axis["xlim"], axis["ylim"])
            if points[0] == points[1] or not all(
                chartmodel.drawing_coordinate_in_bounds(v, *lim)
                for pt in points
                for v, lim in zip(pt, limits, strict=True)
            ):
                raise opju.OriginFormatError("Invalid drawing endpoints")
            factor = 1 if mode == 1 else scale
            pen = drawing_pen(raw, (lo, hi), rec, scale=factor)
            geometry = dict(
                start=points[0],
                end=points[1],
                head_pt=head,
                pen=pen,
                space=("axes", "figure")[mode] if relative else "data",
            )
            if dash:
                stroke = opju.LINE_PENS[dash]
                geometry["dash_stroke"] = dict(
                    capstyle="butt", unit_pt=unit, patterns={stroke.style: stroke.page}
                )
            group.append((geometry, (lo, hi), body, factor))
        except opju.OriginFormatError:
            partial |= not bool(h[40] & 16)
    # Archived panels address drawings by line number. Each generation
    # appends its new bindings, regardless of the order of records on disk.
    lines = []
    for line, header, body, factor in plain + arrows + extra:
        if len(lines) == _MAX_SEGMENTS:
            partial |= line["pen"]["visible"]
            continue
        bind_pen(header, body, first + len(lines), remember, scale=factor)
        lines.append(line)
    return lines, partial


def drops_to_next(header):
    # The high nibble selects the vertical direction's target independently of
    # the unused horizontal selector on a plot with only vertical drops.
    return header[76] == 201 and header[28] == 1 and header[422] >> 4 == 3


def _arrow_pair(settings):
    """Offset of the second of the two framed arrow records, or None.

    Each direction has its own record. The last two siblings are the horizontal
    and vertical styles, even when the display axes are exchanged. They end the
    settings, except that a re-save appends further records after them.
    """
    if (pos := len(settings) - 33) >= 36 and settings[pos : pos + 8] == _ARROW_RECORD:
        tag, size, data = _ARROW_RECORD, 28, 12
    else:
        pos, tag, size, data = settings.rfind(_ARROW_RECORD_104), _ARROW_RECORD_104, 32, 16
        opju.note_resaved_layout("arrow record")
    first = pos - size - 4
    if (
        first < 4
        or any(settings[at : at + 8] != tag for at in (first, pos))
        or any(struct.unpack_from("<I", settings, at - 4)[0] != size for at in (first, pos))
        or any(struct.unpack_from("<I", settings, at + 8)[0] != data for at in (first, pos))
        or (data == 16 and any(settings[pos + 24 : pos + 28]))
    ):
        return None
    return pos, first


def add_series(raw, curves, spans, row_column, use, add, remember, *, stroked_heads=True):
    if len(curves) != 2:
        raise opju.OriginFormatError("Unresolved next-plot arrows")
    (head, first_x, first_y, first, last), (end, next_x, next_y, start2, last2) = curves
    if (
        any(r[76] != 201 or r[38] in (0x20, 0x21) for r in (head, end))
        or (head[6] & 48, end[6] & 48) != (32, 16)
        or (first_x, first, last) != (next_x, start2, last2)
        or first
        or first_x != row_column
        or first_y == next_y
        or any(head[160:164])
        or opju.uint16(end, 25)
        or opju.MARKERS.get(head[23]) not in {"o", "s", "^", "v", "D"}
        or head[24]
        or head[310] != 255
    ):
        raise opju.OriginFormatError("Unsupported next-plot column or symbol binding")
    _, settings = opju.plot_settings(raw, spans[0][1], spans[1][0])
    found = _arrow_pair(settings)
    if found is None or opju.plot_settings_child(settings, found[1], 0x54) is None:
        raise opju.OriginFormatError("Unresolved next-plot arrow settings")
    pos = found[0]
    shape, width, length = struct.unpack_from("<III", settings, pos + 12)
    if shape not in (0, 1):
        raise opju.OriginFormatError("Unsupported next-plot arrowhead")
    span = dict(axis="x", end_column=use(next_y, first, last))
    if shape:
        # Origin 把箭头三角形填充后再用线身那支笔描一圈：只填不描的头小一圈，
        # 线身的圆头端帽还会从箭尖冒出来
        span["head_pt"] = head_size(width, length)
        # 旧面板只填不描，重读时保持原样
        if stroked_heads:
            span["filled_head"] = True
    automatic = head[166:170] == opju.AUTO_COLOR
    ink = opju.color(head, 306)
    style = dict(
        color=ink if automatic else opju.color(head, 166),
        linewidth=opju.uint16(head, 164) / 500,
        marker=opju.MARKERS[head[23]],
        markersize=opju.uint16(head, 25) / 500,
        markeredgewidth=0,
    )
    if not automatic:
        style["markerfacecolor"] = ink
    add(
        "plot1",
        "line",
        use(first_y, first, last),
        use(first_x, first, last),
        style,
        event_span=span,
        marker_geometry=originrowgroups.filled_markers(),
    )
    for prop, offset, encoding in (
        ("linewidth", 164, "points"),
        ("markersize", 25, "points"),
        ("color", 166, "drop_inks"),
        ("markerfacecolor", 306, "drop_inks"),
        ("marker", 23, "marker"),
    ):
        remember("series:plot1", prop, spans[0], offset, encoding)
