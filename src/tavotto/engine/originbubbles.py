"""Worksheet coordinates, symbol diameters and stepped colours of Origin bubble plots."""

import math
import struct

from . import opju, originmatrix, originrowgroups, origintext

_RESAVED_MANUAL = bytes.fromhex("0d0405030000389c")


def _size_key(raw, headers, stop, rect):
    matches = [
        (h, end)
        for h, _, end in headers(85)
        if bytes(h[70:]).split(b"\0", 1)[0].startswith(b"BUBBLELEGEND")
    ]
    if not matches:
        return None
    if len(matches) != 1:
        raise opju.OriginFormatError("Ambiguous bubble size legend")
    h, end = matches[0]
    if raw[end : end + 2] != b"\0\x80":
        raise opju.OriginFormatError("Invalid bubble legend framing")
    size, at = opju.varint(raw, end + 2)
    obj = opju.lz4_object(raw, at + size, stop, limit=8192)
    if len(obj) < 32 or obj[:8] != bytes.fromhex("6a111111 06000100"):
        raise opju.OriginFormatError("Unsupported bubble legend format")
    # Version 6 nests a counted range-properties packet inside its settings block.
    length = struct.unpack_from("<I", obj, 24)[0]
    block = obj[28 : 28 + length]
    # 10.4 re-saves the manual range with the newer record version and the same
    # fields, at the same places.
    resaved = block[:3] == bytes.fromhex("0c0d04") and _RESAVED_MANUAL in block
    if len(block) == length and block[:3] == bytes.fromhex("0c0d04") and not resaved:
        # Two counted layout packets precede the automatic range. The stored
        # increment is a cache; editing either extreme changes all guide labels.
        at = 1 + block[0] + 2
        if at >= len(block):
            raise opju.OriginFormatError("Incomplete nested size guide")
        at += 1 + block[at] + 7
        n, start = opju.varint(block, at)
        record = block[start : start + n]
        prefix = bytes.fromhex("0d040904000020069201028680808002")
        if len(record) != n or not record.startswith(prefix) or len(record) <= len(prefix):
            raise opju.OriginFormatError("Unsupported automatic bubble legend range")
        _, end = opju.decode_number(record, len(prefix) + 1, record[len(prefix)])
        if end + 2 != len(record) or record[-1] or not 2 <= record[end] <= 32:
            raise opju.OriginFormatError("Invalid automatic bubble legend samples")
        return dict(
            range_count=record[end],
            rect=rect(struct.unpack_from("<4h", h, 3)),
            fontsize=14,
            fontfamily=origintext.INHERITED_FAMILY,
            visible=not bool(h[40] & 16),
        )
    version = bytes.fromhex("0d04" if resaved else "0a04")
    if len(block) != length or block[:3] != b"\x0c" + version:
        raise opju.OriginFormatError("Unsupported bubble legend settings")
    # Skip the counted layout packet and the fixed flags preceding the range.
    at = 1 + block[0] + 10
    if at >= len(block):
        raise opju.OriginFormatError("Incomplete bubble legend properties")
    n, at = opju.varint(block, at)
    record = block[at : at + n]
    if len(record) != n or record[:8] != version + bytes.fromhex("05030000389c"):
        raise opju.OriginFormatError("Unsupported bubble legend range mode")
    if resaved:
        opju.note_resaved_layout("bubble legend range")
    vals = []
    pos = 8
    for _ in range(3):
        if pos >= n:
            raise opju.OriginFormatError("Incomplete size legend range")
        value, pos = opju.decode_number(record, pos + 1, record[pos])
        vals.append(value)
    first, last, step = vals
    if (
        pos != n
        or not all(map(math.isfinite, vals))
        or not 0 <= first <= last
        or step <= 0
        or (last - first) / step >= 256
    ):
        raise opju.OriginFormatError("Invalid size legend range")
    values = [first + i * step for i in range(math.floor((last - first) / step + 1e-10) + 1)]
    box = rect(struct.unpack_from("<4h", h, 3))
    return dict(
        values=values,
        rect=box,
        fontsize=14,
        fontfamily=origintext.INHERITED_FAMILY,
        visible=not bool(h[40] & 16),
    )


def _circle_width():
    return next(m["width"] for m in originrowgroups.filled_markers() if m["shape"] == "o")


def density(raw, stop, record_end, ids, header, frame, triangle, *, read_colorbar):
    """Bind the density colour role to the plotted composition and its physical scale."""
    bindings = opju.plot_column_bindings(raw, record_end, stop, ids, 0x74)
    size = opju.uint16(header, 25)
    if (
        bindings.columns != {18: ids.get(opju.uint16(header, 4))}
        or header[23:25] != b"\x02\0"
        or not size
        or header[310] != 255
    ):
        raise opju.OriginFormatError("Unresolved ternary density symbol or worksheet binding")
    scale, table = originmatrix.palette(bindings.packet)
    step = _circle_width() / 500
    scale.update(density="simplex_kde", diameter_step=step, diameter_factor=size * step)
    coordinates = {}
    colorbar = read_colorbar(scale, table, coordinates, layer_rect=frame)
    if anchor := scale.get("colorbar_style", {}).get("layer_anchor"):
        # The attachment fractions refer to the full layer. The live axes
        # occupy only the inscribed triangle at the bottom of that layer.
        ratio = frame[3] / triangle[3]
        anchor["y"] = 1 + (anchor["y"] - 1) * ratio
        anchor["height"] *= ratio
    return scale, table, colorbar, coordinates


def read(
    raw,
    headers,
    stop,
    record_end,
    ids,
    header,
    rect,
    use,
    first,
    last,
    *,
    read_colorbar,
    layer_scale,
):
    bindings = opju.plot_column_bindings(raw, record_end, stop, ids, 0x54, roles={9, 12, 18, 19})
    if bindings.columns[18] != bindings.columns[19] or bindings.columns[9] != bindings.columns[12]:
        raise opju.OriginFormatError("Unresolved bubble size or colour worksheet")
    factor = struct.unpack_from("<f", header, 86)[0]
    if (
        header[23:27] != bytes.fromhex("02006500")
        or header[302:310] != bytes.fromhex("65004000") * 2
        or header[310] != 255
        or not math.isfinite(factor)
        or factor <= 0
    ):
        raise opju.OriginFormatError("Unsupported worksheet-bound bubble symbol")
    scale, table = originmatrix.palette(bindings.packet)
    coordinates = {}
    bar = read_colorbar(scale, table, coordinates, layer_scale=layer_scale)
    if "scale_edges" in coordinates:
        coordinates["restored_tick_pens"] = True
    scale.update(
        column=use(bindings.columns[18], first, last),
        size_column=use(bindings.columns[12], first, last),
        diameter_factor=factor * _circle_width(),
    )
    key = _size_key(raw, headers, stop, rect)
    if key:
        scale["size_key"] = key
    return scale, table, bar, coordinates, _circle_width()


def radial(raw, headers, stop, record_end, ids, header, rect, use, first, last, radius_column):
    from .originbarcolors import color_list, point_lists

    version = 0x74
    bindings = opju.plot_column_bindings(raw, record_end, stop, ids, version, roles={9, 12, 19})
    if (
        bindings.columns[9] != bindings.columns[12]
        or bindings.columns[19] != radius_column
        or header[23:27] != bytes.fromhex("02016500")
        or header[302:306] != bytes.fromhex("64000000")
        or header[310:313] != bytes.fromhex("ff0000")
        # 219 is what Origin 2027 writes back for the same bubbles.
        or opju.uint16(header, 314) not in (732, 219)
    ):
        raise opju.OriginFormatError("Unresolved categorical bubble appearance")
    if opju.uint16(header, 314) == 219:
        opju.note_resaved_layout("bubble appearance")
    frame, body, slots = point_lists(bindings.packet, version)
    at, count = color_list(slots, 19, "Invalid categorical bubble palette")
    factor = struct.unpack_from("<f", header, 86)[0]
    if not math.isfinite(factor) or factor <= 0:
        raise opju.OriginFormatError("Invalid categorical bubble palette or diameter")
    width = _circle_width()
    spec = dict(
        column=use(radius_column, first, last),
        size_column=use(bindings.columns[12], first, last),
        category_color=True,
        edgecolor=opju.color(header, 306),
        edgewidth=1.0,
        colors=[opju.color(body, at + 4 * i) for i in range(count)],
        levels=[0.5 + i for i in range(count + 1)],
        diameter_factor=factor * width,
        float32_diameter_unit=width,
    )
    guide = _size_key(raw, headers, stop, rect)
    if guide:
        spec["size_key"] = guide
    return spec, (255 - header[313]) / 255, frame, (at, count)
