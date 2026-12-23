"""Read Origin range highlights and worksheet-bound uncertainty regions."""

import struct

from . import opju


def layer_span(raw, header_start, length, end):
    """Decode the layer-relative rectangle and retain both native edit destinations."""
    if raw[length + 1 : length + 2] != b"\x80":
        raise opju.OriginFormatError("Incomplete Origin range object")
    size, body = opju.varint(raw, length + 2)
    if not size or body + size > end:
        raise opju.OriginFormatError("Invalid Origin range object length")
    style = opju.sparse(memoryview(raw)[body : body + size], 0, 115)
    header = opju.sparse(memoryview(raw)[header_start:length], 0, 112)
    # This form spans the full layer height. Viewer uses the shape's signed
    # layer fractions even when the header's cached device rectangle is stale.
    x, y, dx, dy = struct.unpack_from("<4d", style, 10)
    left, right = sorted((x, x + dx))
    if (
        header[40] & ~16
        or style[0] != 0
        or style[8:10] != b"\0\1"
        or (y, dy) != (0, 1)
        or not 0 <= left < right <= 1
        or style[78]
        or header[111] > 100
    ):
        raise opju.OriginFormatError("Unsupported Origin range object geometry or brush")
    return (
        dict(
            left=left,
            right=right,
            facecolor=opju.color(style, 66),
            edgecolor=opju.color(header, 107),
            linewidth=opju.uint16(style, 5) / 500,
            fill_alpha=(100 - header[111]) / 100,
            visible=not bool(header[40] & 16),
        ),
        (header_start, length),
        (body, body + size),
    )


def add_region(
    raw, record, stop, ids, header, sid, x, y, first, last, bind, add, remember, linestyles
):
    settings = opju.plot_column_bindings(raw, record[1], stop, ids, 0x54, roles={92, 93})
    columns, body = settings.columns, settings.style
    if (
        len(body) < 265
        or any(body[229:231])
        or any(body[233:265])
        or body[231] not in (0, 128)
        or body[232] not in (1, 129)
        or header[206]
        or header[207] >= len(linestyles)
        or header[157] != 16
    ):
        raise opju.OriginFormatError("Unsupported native region geometry or fill")
    # Within this versioned style child, the high bits in consecutive words
    # independently enable centre markers and rectangular outlines.
    center = bool(body[231] & 128)
    shape = "rectangle" if body[232] & 128 else "ellipse"
    center_id = sid + "_center"
    style = dict(
        facecolor=opju.color(header, 202),
        edgecolor=opju.color(header, 210),
        linewidth=opju.uint16(header, 208) / 500,
        linestyle=linestyles[header[207]],
        fill_opacity=(255 - header[286]) / 255,
    )
    spec = dict(
        shape=shape,
        radius_x=bind(columns[92], first, last),
        radius_y=bind(columns[93], first, last),
    )
    if center:
        spec["center_series"] = center_id
    add(sid, "region", x, y, style, region=spec)
    for prop, off, encoding in (
        ("facecolor", 202, "color"),
        ("edgecolor", 210, "color"),
        ("linewidth", 208, "points"),
        ("linestyle", 207, "linestyle"),
    ):
        remember("series:" + sid, prop, record, off, encoding)
    if center:
        if header[23] not in opju.MARKERS or header[24]:
            raise opju.OriginFormatError("Unsupported region centre symbol")
        style = dict(
            color=opju.color(header, 306),
            markersize=opju.uint16(header, 25) / 500,
            marker=opju.MARKERS[header[23]],
            markeredgewidth=0,
        )
        add(center_id, "scatter", x, y, style)
        for prop, off, encoding in (
            ("color", 306, "color"),
            ("markersize", 25, "points"),
            ("marker", 23, "marker"),
        ):
            remember("series:" + center_id, prop, record, off, encoding)
