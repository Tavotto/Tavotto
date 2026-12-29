"""Read the three component axes of an Origin phase diagram in physical page units."""

import math
import re
import struct
import xml.etree.ElementTree as ET
from fractions import Fraction

from . import chartbars, chartmodel, opju, originarrows, originaxisstyle
from .patchspec import make_patch


def archived_tick_pens(model, previous, defaults):
    """Keep the inherited colours that older panels stored as literal overrides.

    Compare against the complete old edge and its original default. This avoids
    detaching a native colour just because an unrelated edit saved an old panel.
    """
    archived = {a["id"]: a["direction_arrows"] for a in previous["axes"] if "direction_arrows" in a}
    if not archived:
        return model, defaults
    axes = model["axes"].copy()
    explicit = {p["gid"] for p in defaults if p["prop"] == "color"}
    restored = []
    for index, axis in enumerate(axes):
        arrows = axis.get("direction_arrows", ())
        if not any("tick_axis" in a for a in arrows):
            continue
        original = [{k: v for k, v in a.items() if k != "tick_axis"} for a in arrows]
        if archived.get(axis["id"]) != original:
            continue
        axes[index] = {**axis, "direction_arrows": original}
        for edge in arrows:
            if dim := edge.get("tick_axis"):
                gid = f"axes_{index}.{dim}ticks"
                if gid not in explicit:
                    restored.append(make_patch(gid, "color", edge["pen"]["color"]))
    return {**model, "axes": axes}, [*defaults, *restored]


def vertex_caption_parts(text, curves, ids, labels, bind, mode, *, cyclic=False):
    """Resolve each substitution to the plotted worksheet view and its title settings."""
    parts = []
    pos = 0
    for match in re.finditer(r"%\(\?([XYZ])\)", text):
        which = match[1]
        # Cyclic titles address the ordinary DataPlot X/Y pair first. The
        # separate component column follows it, independent of the projection.
        offsets = {"X": 35, "Y": 4, "Z": 77} if cyclic else {"X": 77, "Y": 35, "Z": 4}
        offset = offsets[which]
        names = {ids.get(opju.uint16(curve[0], offset)) for curve in curves}
        if len(names) != 1 or None in names:
            raise opju.OriginFormatError("Unresolved ternary vertex caption")
        if match.start() > pos:
            parts.append(text[pos : match.start()])
        key = names.pop()
        parts.append(
            dict(
                column=bind(key, *curves[0][3:]),
                fallback=labels(key)[1][0],
                include_unit=mode in ("LG", "LN"),
                prefer_comment=which == "Y" and mode in ("LN", "LM"),
            )
        )
        pos = match.end()
    if pos < len(text):
        parts.append(text[pos:])
    if any(isinstance(part, str) and "%(" in part for part in parts):
        raise opju.OriginFormatError("Unresolved ternary caption expression")
    return parts


def title_position(record, key, x_vertex, triangle, baseline, *, cyclic=False):
    """Axis-relative titles store the first and second component, even outside the triangle."""
    if cyclic and record[113] == 8 and key in ("XB", "YR", "ZF"):
        # The saved rectangles can predate the assignment of the component vertices.
        align = {"XB": "right", "YR": "center", "ZF": "left"}[key]
        cell = vertex_font_cell(
            align, triangle, triangle[1] + triangle[3], (0, 0), (0, 0), cyclic=True
        )
        return cell["x"], cell["y"] + baseline, align
    if record[113] != 9 or key not in ("XB", "YR", "ZF"):
        return None
    a, b = struct.unpack_from("<dd", record, 19)
    if not all(map(math.isfinite, (a, b))):
        raise opju.OriginFormatError("Invalid ternary vertex title anchor")
    left, top, width, height = triangle
    horizontal = a + b / 2
    if x_vertex == "left":
        horizontal = 1 - horizontal
    align = (
        "center" if key == "YR" else "left" if (key == "XB") == (x_vertex == "left") else "right"
    )
    return left + horizontal * width, top + (1 - b) * height + baseline, align


def vertex_font_cell(align, triangle, base_top, steps, counts, *, cyclic=False):
    """Anchor the live font cell to the displayed triangle and the native signed offsets."""
    left, top, width, height = triangle
    if align == "center":
        # Saved panels bind to the exact original coordinates. Multiplying
        # by the reciprocal can change the final bit of their stored Y.
        divisor = 10 if cyclic else 20
        x, y, edge = left + width / 2, top - height / divisor, "bottom"
        fx, fy = 0.5, 1 + 1 / divisor
    else:
        fx, fy = -0.1 if align == "left" else 1.1, 0
        x = left + fx * width
        y, edge = base_top, "top"
    return dict(
        x=x + steps[0] * counts[0],
        y=y + steps[1] * counts[1],
        font_cell_edge=edge,
        font_cell_anchor=dict(axes="axis", x=fx, y=fy),
    )


def _properties(data):
    """Decode field membership independently of sparse compression choices."""
    if len(data) < 3 or data[:2] not in (b"\x0b\x04", b"\x0d\x04"):
        raise opju.OriginFormatError("Unknown ternary property schema")
    mask = opju.property_mask(data)
    if mask is None:
        raise opju.OriginFormatError("Invalid ternary property mask")
    return mask, 3 + data[2]


def _edge_head(record, active):
    # This edge schema serializes the start and end head triples after the
    # first 19 scalar properties. Never interpret an unfamiliar field order.
    mask, pos = _properties(record)
    if record[:2] != b"\x0d\x04" or mask != bytes.fromhex(
        "000000 10000000 00000000 08000000 01006201 442cf80d 0100fc03 000080fc f8fbc33f"
    ):
        raise opju.OriginFormatError("Unsupported cyclic axis edge schema")
    values = []
    for _ in range(28):
        value, pos = opju.varint(record, pos)
        values.append(value)
    if values[27] != (5 if active else 0) or values[19] or values[22] != 1:
        raise opju.OriginFormatError("Unsupported cyclic axis arrow orientation")
    return originarrows.head_size(*values[23:25])


def direction_arrows(raw, headers, end, blocks, heads, remember):
    """Return the component edges and freestanding axes-relative annotation lines."""
    arrows = []
    for index, (a, b, slot) in enumerate(
        (([0, 0], [1, 0], 3), ([1, 0], [0.5, 1], 11), ([0.5, 1], [0, 0], 15))
    ):
        _, lo, hi = blocks[slot]
        edge = opju.sparse(raw[lo:hi], 0, 366)
        gid = f"axes_0.lines_{index}"
        remember(gid, "color", (lo, hi), 362, "color")
        remember(gid, "linewidth", (lo, hi), 21, "points")
        arrows.append(
            dict(
                start=a,
                end=b,
                head_pt=heads[index],
                tick_axis="xyz"[index],
                pen=dict(
                    visible=True,
                    color=opju.color(edge, 362),
                    linestyle="-",
                    linewidth=opju.uint16(edge, 21) / 500,
                ),
            )
        )
    for h, lo, hi in headers(85):
        if h[2] != 34 or h[35] != 0x90 or raw[hi : hi + 2] != b"\0\x80":
            continue
        record, body = originarrows.drawing_body(raw, hi, end)
        if record[18]:
            raise opju.OriginFormatError("Unsupported ternary drawing pen")
        head = originarrows.end_head(record)
        pen = originarrows.drawing_pen(raw, (lo, hi), record)
        originarrows.bind_pen((lo, hi), body, len(arrows), remember)
        xs = struct.unpack_from("<dd", record, 32)
        ys = struct.unpack_from("<dd", record, 64)
        a, b = ([x + y / 2, y] for x, y in zip(xs, ys, strict=True))
        arrows.append(
            dict(
                start=a,
                end=b,
                head_pt=head,
                pen=pen,
            )
        )
    return arrows


def _axis_layout(raw, start, end, heads):
    obj = opju.layer_axis_object(raw, start, end, b"\x1d_ternary_object\x05\x01")
    if obj is None:
        return False
    body = obj[-1]

    def packet(pos):
        length, begin = opju.varint(body, pos)
        end = begin + length
        if end >= len(body) or body[end]:
            raise opju.OriginFormatError("Invalid ternary axis property length")
        return body[begin:end], end + 1

    def values(data):
        if not data:
            return {}
        mask, tail = _properties(data)
        fields, data = opju.property_bits(mask), data[tail:]
        # A re-save adds 212 beside the 210 stamp, where it has no value of its
        # own or the usual fixed one. Alone it carries the stamp itself.
        if 210 in fields or b"\x80\x80\x08" in data:
            fields, data = opju.without_resaved_property(fields, data)
        scalars, tail = {}, 0
        for field in fields:
            if field == 212:
                opju.note_resaved_layout("added axis property")
            if field not in (120, 210, 212, 253):
                return None
            scalars[field], tail = opju.varint(data, tail)
        return scalars if tail == len(data) else None

    root, pos = packet(0)
    # The cyclic variant stores its orientation in the root. Each axis
    # still owns exactly two bounded edge packets. The layer's format
    # records below hold the displayed pens, labels and font sizes.
    cyclic = bool(root)
    if cyclic:
        mask, at = _properties(root)
        if (
            root[:2] != b"\x0d\x04"
            or int.from_bytes(mask, "little") != (1 << 110) | (1 << 118)
            or root[at:] != b"\x08"
        ):
            return False
    if body[pos : pos + 1] != b"\x03":
        return False
    pos += 1

    for vertex_edge in (0, 1, 0):
        axis, pos = packet(pos)
        if cyclic:
            mask, at = _properties(axis)
            if (
                axis[:2] != b"\x0d\x04"
                or at >= len(axis)
                or mask
                != bytes.fromhex(
                    "0000 00000000 00000000 00000000 00088081 00802300 80003302 14000000 00000038"
                )
            ):
                return False
        elif values(axis) is None:
            return False
        if body[pos : pos + 1] != b"\x02":
            return False
        pos += 1
        for edge in range(2):
            props, pos = packet(pos)
            if cyclic:
                head = _edge_head(props, edge == vertex_edge)
                if edge == vertex_edge:
                    heads.append(head)
                continue
            fields = values(props)
            # In this layout the vertex title is governed by its axis edge.
            # Changing property 253 independently changes its native placement.
            if fields is None or fields.get(253) != (6 if edge == vertex_edge else None):
                return False
        if body[pos : pos + 1] != b"\0":
            return False
        pos += 1
    if body[pos:] != b"\0":
        return False
    return "cyclic" if cyclic else "phase"


def _component_ticks(record, offset):
    low, high, step = struct.unpack_from("<3d", record, offset)
    minor = record[offset + 40]
    if (low, high) != (0, 1) or record[offset + 41] or not 1 / 128 <= step <= 1:
        raise opju.OriginFormatError("Unsupported ternary component scale")
    major = round(1 / step)
    # Full divisions meet exactly at the shared vertex (including thirds).
    # A partial final interval ends at the last in-range subdivision.
    interval = (
        Fraction(1, major)
        if math.isclose(major * step, 1)
        else Fraction(step).limit_denominator(10**9)
    )
    stride = interval / (minor + 1)
    total = 1 // stride
    if total > 2048:
        raise opju.OriginFormatError("Unsupported ternary tick interval")
    ticks = {i * stride: i % (minor + 1) == 0 for i in range(total + 1)}
    digits = chartbars.interval_digits(step)
    return ticks, digits


def phase_guides(raw, start, end, layer, box, root, unit, *, headers, component_grid, base_ticks):
    heads = []
    layout = _axis_layout(raw, start, end, heads)
    cyclic = layout == "cyclic"
    if not layout or cyclic and (component_grid is None or not base_ticks or layer[45] & 8):
        raise opju.OriginFormatError("Unsupported ternary coordinate system or axis layout")
    blocks = []
    for match in opju.AXIS_GROUP_FORMAT.finditer(raw, start, end):
        opju.note_axis_group(raw, match)
        size, p = opju.varint(raw, match.start() + 1)
        if p + size > end or len(blocks) == 18:
            raise opju.OriginFormatError("Incomplete ternary coordinate system")
        if component_grid is not None:
            component_grid.append((match.start(), p, p + size))
        blocks.append(opju.sparse(memoryview(raw)[p : p + size], 0, 366))
    if len(blocks) != 18 or any(r[76] != 201 for r, _, _ in opju.plot_headers(raw, start, end)):
        raise opju.OriginFormatError("Unsupported ternary coordinate system")
    # Six records per component: minor grid, major grid, near labels and pen,
    # far labels and pen. A phase diagram displays Y and Z from the same vertex.
    visible = [i for i in range(18) if i % 6 >= 2 and blocks[i][38] & 64]
    expected = [2, 3, 4, 5, 8, 9, 10, 11, 14, 15, 16, 17] if cyclic else [10, 11, 15, 16, 17]
    if visible != expected or (cyclic and any(blocks[i][37] & 0xF0 for i in (3, 11, 15))):
        raise opju.OriginFormatError("Unsupported ternary axes arrangement")
    z_record, z_scale = opju.z_axis_record(raw, headers(104), end)
    if layer[88] & 8 or z_scale[30] & 8:
        raise opju.OriginFormatError("Unsupported ternary component scale")
    (xticks, _), (yticks, ydigits), (zticks, zdigits) = (
        _component_ticks(record, offset)
        for record, offset in ((layer, 15), (layer, 58), (z_scale, 0))
    )
    x0, y0, w, h = box
    height = math.sqrt(3) * h / 2
    bottom = y0 + h
    # Origin scales the equilateral template independently in the two layer dimensions.
    a_left = bool(layer[45] & 8)
    a = (x0 if a_left else x0 + w, bottom)
    b = (x0 + w / 2, bottom - height)
    c = (x0 + w if a_left else x0, bottom)
    # The bound axes role replaces its source paths during composition. Keep
    # the other component guides in their original page coordinate system.
    grid_node = ET.SubElement(root, "g", id="axis_frame") if component_grid is not None else None
    # Cyclic frames have no unbound decoration. An empty sibling here would
    # split the axis and scatter slots, forcing the frame behind every dot.
    guides = grid_node if cyclic else ET.SubElement(root, "g", id="ternary_guides")

    def between(one, two, fraction):
        return tuple(x + (y - x) * fraction for x, y in zip(one, two, strict=True))

    def line(p, q, record, *, group=guides):
        if not record[38] & 64:
            return
        ink = opju.color(record, 362)
        width = opju.uint16(record, 21) / 500
        attrs = {"stroke-width": str(width)}
        if record[18] == 1:
            attrs["stroke-dasharray"] = "2 2"
        elif record[18]:
            raise opju.OriginFormatError("Unsupported ternary grid dash")
        ET.SubElement(
            group,
            "line",
            x1=str(p[0]),
            y1=str(p[1]),
            x2=str(q[0]),
            y2=str(q[1]),
            stroke=ink,
            **attrs,
        )

    def ticklabel(p, value, record, edge, digits, *, slope):
        size = opju.uint16(record, 21)
        mode = originaxisstyle.tick_formats(False).get(
            (record[37], record[38] & 63 if record[37] == 0x80 else None)
        )
        if mode is None or opju.uint16(record, 35) or not size or record[19:21] != bytes(2):
            raise opju.OriginFormatError("Unsupported ternary tick format")
        color = (
            opju.color(edge, 362) if record[362:366] == opju.AUTO_COLOR else opju.color(record, 362)
        )
        side = -1 if a_left else 1
        anchor = ("end" if a_left else "start") if slope else "middle"
        if grid_node is not None and base_ticks:
            dx, dy = chartmodel.component_tick_label_offset(
                side, opju.uint16(edge, 74) / 10, bool(edge[37] & 0x20), size, base=not slope
            )
        else:
            # Reproduce the source geometry embedded in earlier saved panels.
            clearance = opju.uint16(edge, 74) / 10 + size * 0.3
            dx, dy = (
                (side * clearance, size * 0.27)
                if slope
                else (side * clearance * 0.5, clearance * math.sqrt(3) / 2 + size * 0.76)
            )
        x, y = p[0] + dx, p[1] + dy
        ET.SubElement(
            grid_node if (slope or base_ticks) and grid_node is not None else guides,
            "text",
            x=str(x),
            y=str(y),
            fill=color,
            **{"text-anchor": anchor, "font-size": str(size)},
        ).text = chartbars.format_row_number(
            value, {"mode": "fixed", "digits": digits if mode == "decimal" else record[38] & 63}
        )

    for position in sorted(xticks.keys() | yticks.keys() | zticks.keys()):
        f = float(position)
        if 0 < f < 1:
            for vertex, one, two, group, ticks in (
                (a, c, b, 0, xticks),
                (b, a, c, 6, yticks),
                (c, b, a, 12, zticks),
            ):
                if position in ticks:
                    line(
                        between(one, vertex, f),
                        between(two, vertex, f),
                        blocks[group + ticks[position]],
                        group=grid_node
                        if (group in (0, 6) or base_ticks) and grid_node is not None
                        else guides,
                    )
        if cyclic:
            continue  # All three label sets are drawn by the attached component axes.
        base = between(a, c, f)
        slope = between(a, b, f)
        if yticks.get(position):
            ticklabel(slope, f, blocks[10], blocks[11], ydigits, slope=True)
        if zticks.get(position):
            ticklabel(base, f, blocks[16], blocks[17], zdigits, slope=False)
        side = -1 if a_left else 1
        for point, ux, uy, pen, ticks in (
            (base, side * 0.5, math.sqrt(3) / 2, blocks[17], zticks),
            (slope, side, 0, blocks[11], yticks),
        ):
            if position not in ticks:
                continue
            major = ticks[position]
            direction = (pen[37] >> (4 if major else 6)) & 3
            if direction:
                length = opju.uint16(pen, 74) / 10 * (1 if major else 0.5)
                inside = length if direction in (1, 3) else 0
                outside = length if direction in (2, 3) else 0
                line(
                    (point[0] - ux * inside, point[1] - uy * inside),
                    (point[0] + ux * outside, point[1] + uy * outside),
                    pen,
                    group=grid_node
                    if (ticks is yticks or base_ticks) and grid_node is not None
                    else guides,
                )
    if not cyclic:
        for p, q, record in ((a, b, 11), (b, c, 15), (c, a, 17)):
            line(p, q, blocks[record])
    # The lower titles clear the base tick label cell. The projected clearance
    # changes when the major arm extends outward, including two-sided ticks.
    label, pen = (blocks[2], blocks[3]) if cyclic else (blocks[16], blocks[17])
    base_cell_top = bottom + chartmodel.ternary_base_clearance(
        opju.uint16(label, 21), opju.uint16(pen, 74) / 10, pen[37] & 0x20, unit
    )
    return (
        [x0, bottom - height, w, height],
        ("left" if a_left else "right"),
        base_cell_top,
        (z_record, z_scale),
        heads,
    )
