"""Decode Origin polar layers with calibrated angles or worksheet spokes."""

import math
import struct
from dataclasses import dataclass

from . import opju, originaxisstyle, origincolumns, originmarks, originpack, origintext
from .patchspec import make_patch


def _axis_packets(
    body,
    spans=None,
    *,
    near_offsets=None,
    value_offsets=None,
    root_options=((), b""),
    version=b"\x0d\x04",
    side_counts=(2, 2),
):
    pos = values_at = 0

    def packet():
        nonlocal pos, values_at
        length, begin = opju.varint(body, pos)
        end = begin + length
        if end >= len(body) or body[end]:
            raise opju.OriginFormatError("Incomplete polar axis properties")
        pos = end + 1
        data = body[begin:end]
        if not data:
            values_at = end
            return (), b""
        if len(data) < 3 or data[:2] not in (version, b"\x0d\x04") or 3 + data[2] > len(data):
            raise opju.OriginFormatError("Unsupported polar axis property version")
        flags = opju.property_mask(data)
        if flags is None:
            raise opju.OriginFormatError("Invalid polar property mask")
        values_at = begin + 3 + data[2]
        bits, values = opju.property_bits(flags), data[3 + data[2] :]
        if data[:2] != version:  # An older record that Origin 2027 wrote again.
            opju.note_resaved_layout("polar axis version")
            return opju.without_resaved_property(bits, values)
        return bits, values

    def expect(value):
        nonlocal pos
        if body[pos : pos + 1] != bytes([value]):
            raise opju.OriginFormatError("Unsupported polar axis layout")
        pos += 1

    root = packet()
    if root != root_options:
        raise opju.OriginFormatError("Unsupported polar projection settings")
    expect(2)
    axes = []
    for count in side_counts:
        length_at = pos
        axis = packet()
        if value_offsets is not None:
            value_offsets.append(values_at)
        if spans is not None:
            _, start = opju.varint(body, length_at)
            spans.append((length_at, start, pos - 1))
        expect(count)
        near = packet()
        if near_offsets is not None:
            near_offsets.append(values_at)
        axes.append((axis, near, packet() if count == 2 else None))
        expect(0)
    if body[pos:] != b"\0":
        raise opju.OriginFormatError("Unresolved polar axis trailer")
    return axes


def radial_vectors(raw, start, stop, layer, plots, ids, records, fields, layout):
    """Decode radial strokes from the pole to the plotted angular/radius cells."""
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    if not obj or len(plots) != 1:
        raise opju.OriginFormatError("Unresolved radial vector coordinate system")
    angular, radial = _axis_packets(obj[-1], version=b"\x0b\x04", side_counts=(2, 1))
    flags, values = angular[0]
    lo, hi = struct.unpack_from("<2d", layer, 15)
    rlo, rhi = struct.unpack_from("<2d", layer, 58)
    left, top, right, bottom = opju.layer_bounds(layer)
    if (
        flags != (124, 129, 130, 131, 201, 243, 244, 246, 247)
        or len(values) < 4
        or values[:2] != bytes(2)
        or angular[1][0] != (243, 244, 246, 247)
        or angular[2][0] != (91, 243, 244, 246, 247)
        or angular[2][1][:1] != bytes(1)
        or radial[0][0] != (124, 128, 143, 192, 193, 196, 197, 201, 243, 244, 246, 247)
        or right - left != bottom - top
        or right <= left
        or rlo != 0
        or not math.isfinite(rhi)
        or rhi <= 0
        or layer[104] & 64
        or lo != 0
        or not (math.isfinite(hi) and hi > 0)
    ):
        raise opju.OriginFormatError("Unresolved radial vector axes")
    zero, at = opju.decode_number(values, 3, values[2])
    if at >= len(values):
        raise opju.OriginFormatError("Missing full angular period")
    period, at = opju.decode_number(values, at + 1, values[at])
    if (
        zero != 0
        or not math.isfinite(period)
        or period <= 0
        or values[at:] != bytes.fromhex("baf5ffff0fd836d836d836d836")
    ):
        raise opju.OriginFormatError("Unresolved angular origin or direction")
    ((r, begin, end),) = plots
    _, x, y, first, last = opju.plot_columns(r, ids)
    if (
        r[76] != 114
        or r[83:86] != bytes.fromhex("ff0000")
        or r[93] != 255
        or struct.unpack_from("<f", r, 86)[0] != 1
        or r[105] not in (0x40, 0x41)
        or r[18] != 0
        or r[6] & 48
        or x not in records
        or y not in records
        or x == y
        or not 0 < r[104] < 180
        or r[310] != 255
    ):
        raise opju.OriginFormatError("Unsupported radial vector style or endpoints")
    columns = {}
    keys = []
    last = last or min(records[x].used, records[y].used)
    for key in (x, y):
        rec = records[key]
        values = opju._column(raw, rec, opju.MAX_JSON_NODES - sum(map(len, columns.values())))
        if not 0 <= first < last <= len(values) or any(
            not math.isfinite(v) or opju.is_missing(v) for v in values[first:last]
        ):
            raise opju.OriginFormatError("Unresolved radial vector worksheet row")
        alias = (
            key
            if not first
            and all(type(v) in (int, float) and opju.is_missing(v) for v in values[last:])
            else f"{key}[{first}:{last}]"
        )
        columns[alias] = values[first:last]
        keys.append(alias)
        if layout is not None:
            layout.setdefault("worksheet_views", {})[alias] = rec, range(first, last)
            if alias != key:
                layout.setdefault("column_views", {})[alias] = {"column": key, "start": first}
    side = opju.uint16(r, 102) * 72 / 420
    half_angle = math.radians(r[104] / 2)
    series = dict(
        id="plot1",
        node="plot1",
        axes="axis",
        kind="line",
        x=keys[0],
        y=keys[1],
        style=dict(color=opju.color(r, 306), linewidth=opju.uint16(r, 106) / 500),
        event_span=dict(
            axis="y",
            baseline=0.0,
            head_pt=[2 * side * math.sin(half_angle), side * math.cos(half_angle)],
            filled_head=not bool(r[105] & 1),
        ),
    )
    if layout is not None:
        layout["vector_heads"] = {"plot1": (opju.record_frame(raw, begin), r[105])}
    ax = dict(
        id="axis",
        kind="polar",
        xlim=[0, math.tau],
        ylim=[rlo, rhi],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        polar=dict(angle_scale=dict(period=period, zero_deg=180, clockwise=True)),
    )
    if fields is not None:
        fields["series:plot1", "color"] = (begin, end), 306, "color"
        fields["series:plot1", "linewidth"] = (begin, end), 106, "points"
    return ax, series, dict(columns=columns)


def _radial_grid(raw, frames, layer, axis, fields, layout, unit):
    step = struct.unpack_from("<d", layer, 74)[0]
    mode = layer[88] & 3
    if mode not in (0, 1) or not math.isfinite(step) or step < 0:
        return False
    pens, sources = {}, {}
    for dim, index in (("x", 0), ("y", 6)):
        for level, frame in zip(("minor", "major"), frames[index : index + 2], strict=True):
            _, begin, end = frame
            pen = originaxisstyle.grid_pen(raw[begin:end], 1, visibility_mask=64)
            if pen is not None:
                key = dim + "_" + level
                pens[key], sources[key] = pen, frame
                if fields is not None and level == "major":
                    fields["axes_0", "grid_" + dim] = (begin, end), 38, "grid_visible_bit"
    if not pens:
        return False
    axis["polar"]["radial_grid"] = dict(step=step, minor_count=layer[98])
    if mode == 1:
        axis["polar"]["radial_grid"]["count"] = opju.uint16(layer, 86)
    axis["gridlines"] = pens
    axis["grid_dash_stroke"] = originaxisstyle.grid_dash_pen(unit)
    if layout is not None:
        layout["grid_frames"] = sources
    return True


def radial_ticks(raw, start, stop, layer, axis, fields, layout, *, native_rim, grid_unit):
    """Map the angular label row to the ordinary Matplotlib tick group."""
    from . import chartmodel, originmarks, origintext

    frames = opju.axis_format_frames(raw, start, stop)
    if len(frames) != 12:
        return []
    _, end, step = struct.unpack_from("<3d", layer, 15)
    mode = layer[45] & 3
    if mode not in (0, 1) or (mode == 0 and not (math.isfinite(step) and step > 0)):
        return []
    if not 0 < end < axis["polar"]["angle_scale"]["period"]:
        return []
    near, _, label, marks = [
        opju.sparse(raw[begin:finish], 0, 366, minimum=80) for _, begin, finish in frames[2:6]
    ]
    if near[38] & 64 or label[37] & 15 or originaxisstyle.tick_rotation(label) or len(label) < 366:
        return []
    family = origintext.native_family(label, 17)
    if family is None:
        return []
    try:
        ink = "#000000" if label[362:366] == opju.AUTO_COLOR else opju.color(label, 362)
    except opju.OriginFormatError:
        ink = "#000000"
        opju.note_unread("text_appearance")
    # The far angular axis switches to a decimal interval outside its manual range.
    # Native range boundaries in dial-tick-intervals.tsv select 2, 5, or 10
    # on successive decades. The renderer only consumes the two candidate steps.
    automatic = chartmodel.decimal_grid_interval(end)
    if not 0 < automatic <= end:
        return []
    schedule = axis["polar"]["angular_ticks"] = dict(
        end=end,
        step=step if math.isfinite(step) and step > 0 else automatic,
        max_intervals=40,
        automatic_step=automatic,
        inset_em=3.0,
        mark_offset=1.125,
    )
    if mode == 1:
        schedule["count"] = opju.uint16(layer, 43)
    if native_rim and len(marks) >= 366:
        # The outer edge and both tick levels share one native pen. The
        # stored arm length uses 700 units/in, the inspector uses tenths of a point.
        directions = originmarks.directions(marks)
        try:
            rim_color = opju.color(marks, 362)
        except opju.OriginFormatError:
            if marks[38]:
                opju.note_unread("axis_format")
            rim_color = None
        if rim_color is not None:
            schedule["rim"] = dict(
                visible=bool(marks[38]),
                color=rim_color,
                linewidth=opju.uint16(marks, 21) / 500,
                minor_count=layer[55],
                length_scale=originmarks.LENGTH_SCALE,
                outside_label_offset=0.625,
                minor_ratio=0.5,
                **directions,
            )
            if fields is not None:
                pen = frames[5][1:]
                fields["axes_0.xticks", "direction"] = pen, 37, "rim_directions"
                fields["axes_0.xticks", "minor_length"] = (
                    pen,
                    (74, schedule["rim"]["minor_ratio"], "tenth_points"),
                    "scaled_points",
                )
                for prop in ("spine_color", "spine_top_color"):
                    fields["axes:axis", prop] = pen, 362, "color"
                for prop in ("spine_linewidth", "spine_top_linewidth"):
                    fields["axes:axis", prop] = pen, 21, "points"
                fields["axes:axis", "spine_top"] = pen, 38, "axis_edge_visible"
    radial_edits = []
    if (
        grid_unit
        and "rim" in schedule
        and _radial_grid(raw, frames, layer, axis, fields, layout, grid_unit)
    ):
        grid = axis["polar"]["radial_grid"]
        schedule["label_background"] = "#FFFFFF"
        auto = "count" in grid or not grid["step"]
        radial_step = (
            chartmodel.radial_grid_interval(axis["ylim"][1], grid["step"], grid.get("count"))
            if auto
            else grid["step"]
        )
        radial_edits = [
            make_patch("axes_0.yticks", "major_mode", "auto" if auto else "step"),
            make_patch("axes_0.yticks", "major_step", radial_step),
        ]
        if fields is not None:
            fields["axes_0.yticks", "major_mode"] = (
                (start, opju.record_end(raw, start)),
                (88, 74, radial_step),
                "radial_tick_mode",
            )
            fields["axes_0.yticks", "major_step"] = (start, opju.record_end(raw, start)), 74, "step"
            fields["axes_0.yticks", "minor_visible"] = (
                (start, opju.record_end(raw, start)),
                98,
                "subdivisions_visible",
            )
    interval = chartmodel.angular_interval(schedule)
    gid = "axes_0.xticks"
    appearance = dict(
        major_mode="auto" if mode == 1 else "step",
        major_step=interval,
        fontsize=opju.uint16(label, 21) or origintext.INHERITED_SIZE_PT,
        fontfamily=family or origintext.INHERITED_FAMILY,
        color=ink,
        visible=bool(label[38] & 64),
        length=opju.uint16(marks, 74) / 10,
        **originaxisstyle.tick_face(label),
    )
    if fields is not None:
        span = frames[4][1:]
        if "label_background" in schedule:
            fields[gid, "bbox_visible"] = span, originaxisstyle.TICK_FACE_OFFSET, "tick_white_out"
        for prop, offset, encoding in (
            ("fontsize", 21, "integer_points"),
            ("fontfamily", 17, "tick_family"),
            ("color", 362, "text_color"),
            ("visible", 38, "tick_labels"),
        ):
            fields[gid, prop] = span, offset, encoding
        for prop in originaxisstyle.TICK_FACE:
            fields[gid, prop] = span, originaxisstyle.TICK_FACE_OFFSET, "tick_" + prop
        fields[gid, "length"] = frames[5][1:], 74, "tenth_points"
        header = (start, opju.record_end(raw, start))
        if "rim" in schedule:
            fields[gid, "minor_visible"] = header, 55, "subdivisions_visible"
        if mode == 1:
            fields[gid, "major_mode"] = header, (45, 31, interval), "counted_tick_mode"
        fields[gid, "major_step"] = header, 31, "step"
    if layout is not None:
        layout["axis_frames"] = frames
    if "label_background" in schedule:
        appearance["bbox_visible"] = bool(
            label[originaxisstyle.TICK_FACE_OFFSET] & originaxisstyle.TICK_WHITE_OUT
        )
    return [make_patch(gid, key, value) for key, value in appearance.items()] + radial_edits


def head_changes(series, archived, frames):
    """Map a fill switch to its vector plot while preserving the archived model identity."""
    if not frames:
        return series, {}
    result, changes = [], {}
    for live, old in zip(series, archived, strict=True):
        span = live.get("event_span", {})
        source = frames.get(live["id"])
        if source and live["id"] == old["id"] and "head_pt" in span:
            frame, flags = source
            native_fill = not bool(flags & 1)
            # Earlier compass panels only accepted filled heads and omitted this field.
            previous = old.get("event_span", {})
            if "head_pt" in previous and previous.get("filled_head", True) is native_fill:
                if span.get("filled_head", True) != native_fill:
                    changes[frame] = [(105, bytes([flags]), bytes([flags ^ 1]))]
                live = {**live, "event_span": {**span, "filled_head": native_fill}}
        result.append(live)
    return result, changes


def _label_angle(body):
    angular, radial = _axis_packets(body)
    fields, edge = radial[1]
    if (
        angular[0] != ((124, 212), b"\0\x80\x80\x08")
        or angular[1] != ((), b"")
        or angular[2] != ((91,), b"\0")
        or radial[0][0] != (201, 212, 266)
        or fields != (91, 100, 120, 134, 138, 139, 176)
        or edge[:4] != b"\x01\x01\0\x02"
        or len(edge) < 12
        or radial[2][0] != (91, 100, 120, 134, 139)
        or radial[2][1][:1] != b"\0"
    ):
        raise opju.OriginFormatError("Unsupported polar orientation or radial axes")
    return struct.unpack_from("<d", edge, 4)[0]


def projection(raw, start, stop, layer, *, outer_ticks=True, label_box=True):
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    if obj is None:
        raise opju.OriginFormatError("Missing polar axis properties")
    angle = _label_angle(obj[-1])
    t0, t1, step = struct.unpack_from("<3d", layer, 15)
    r0, r1 = struct.unpack_from("<2d", layer, 58)
    count = opju.uint16(layer, 86)
    left, top, right, bottom = opju.layer_bounds(layer)
    if (
        (t0, t1, r0) != (0, 360, 0)
        or not math.isfinite(r1)
        or r1 <= 0
        or not 1 <= step <= 360
        or not 0 <= angle < 360
        or not 2 <= count <= 101
        or right - left != bottom - top
        or layer[56]
        or layer[99]
        or layer[88] & 3 != 1
        or layer[45] & 3
        or layer[104] & 64
    ):
        raise opju.OriginFormatError("Unsupported polar scale or frame")
    return dict(
        kind="polar",
        xlim=[0, math.tau],
        ylim=[r0, r1],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        polar=dict(
            angular_step_deg=step,
            radial_intervals=count - 1,
            label_angle_deg=angle,
            # 旧面板没有外圈刻度，重读时保持原样
            **(_outer_ticks(raw, start, stop, layer) if outer_ticks else {}),
            **(_label_box(raw, start, stop) if label_box else {}),
        ),
    )


def _outer_ticks(raw, start, stop, layer):
    """The tick strokes the far angular axis saves for the outer circle."""
    from . import originmarks

    frames = opju.axis_format_frames(raw, start, stop)
    if len(frames) != 12:
        return {}
    marks = opju.sparse(raw[slice(*frames[5][1:])], 0, 366, minimum=80)
    if len(marks) < 366 or not marks[38]:
        return {}
    directions = originmarks.directions(marks)
    if not any(directions.values()):
        return {}
    return dict(
        angular_rim=dict(
            color=opju.color(marks, 362),
            linewidth=opju.uint16(marks, 21) / 500,
            length=opju.uint16(marks, 74) / 10 * originmarks.LENGTH_SCALE,
            minor_count=layer[55],
            **directions,
        )
    )


def _label_box(raw, start, stop):
    """How far Origin's tick label boxes stand off the circle and the radius axis."""
    from . import originmarks

    frames = opju.axis_format_frames(raw, start, stop)
    if len(frames) != 12:
        return {}
    angular, radial = (opju.sparse(raw[slice(*frames[i][1:])], 0, 366, minimum=80) for i in (5, 9))
    if min(len(angular), len(radial)) < 366:
        return {}
    angle_arm, radial_arm = (
        opju.uint16(marks, 74) / 10 * originmarks.LENGTH_SCALE for marks in (angular, radial)
    )
    # Measured in Origin 2027: the angular gap follows the tick length alone. Beside
    # the radius axis the gap narrows once the major strokes are saved as reaching out.
    narrow = originmarks.directions(radial)["major"] in ("out", "inout")
    return dict(
        label_box=dict(
            angle_gap=1.125 * angle_arm, radial_gap=(0.7 if narrow else 1.125) * radial_arm
        )
    )


def category_projection(raw, start, stop, layer):
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    if obj is None:
        raise opju.OriginFormatError("Missing categorical polar axis")
    angular, radial = _axis_packets(obj[-1])
    fields, values = angular[0]
    lo, hi, step = struct.unpack_from("<3d", layer, 15)
    rlo, rhi, rstep = struct.unpack_from("<3d", layer, 58)
    left, top, right, bottom = opju.layer_bounds(layer)
    if (
        fields != (129, 130, 131, 212)
        or values[:1] != b"\0"
        or len(values) < 3
        or angular[1] != ((120,), b"\x01" + struct.pack("<d", 2))
        or angular[2] != ((91,), b"\0")
        or radial[0][0] != (135, 201, 212, 266)
        or radial[0][1][:4] != bytes.fromhex("01808008")
        or radial[1]
        != (
            (100, 120, 134, 139),
            bytes.fromhex("0201") + struct.pack("<d", 10) + bytes.fromhex("900300"),
        )
        or radial[2]
        != (
            (91, 100, 120, 134, 139),
            bytes.fromhex("000201") + struct.pack("<d", 10) + bytes.fromhex("900302"),
        )
        or lo != 0.5
        or step != 1
        or not 2 <= hi - lo <= 360
        or not (hi - lo).is_integer()
        or not all(map(math.isfinite, (rlo, rhi, rstep)))
        or rlo >= rhi
        or rstep < 1
        or not rstep.is_integer()
        or right - left != bottom - top
    ):
        raise opju.OriginFormatError("Unsupported categorical polar scale or orientation")
    first, at = opju.decode_number(values, 2, values[1])
    if at >= len(values):
        raise opju.OriginFormatError("Incomplete categorical angular range")
    last, at = opju.decode_number(values, at + 1, values[at])
    amount, end = opju.varint(radial[0][1], 4)
    if (
        (first, last) != (lo, hi)
        or values[at:] != bytes.fromhex("8a8008")
        or end != len(radial[0][1])
        or amount > 20000
    ):
        raise opju.OriginFormatError("Unresolved categorical angular range or inner radius")
    return dict(
        kind="polar",
        xlim=[0, math.tau],
        ylim=[rlo, rhi],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        polar=dict(angular_period=int(hi - lo), inner_ratio=amount / 20000, radial_step=rstep),
    )


def category_rim(near, far, ink_record, layer_scale):
    """分类极坐标的外圈与刻度线用同一支笔；笔宽和刻度长度都按层缩放画。"""
    placement = originmarks.read(near, far)
    if not placement:
        return None
    marks, length = placement
    try:
        color = opju.color(opju.sparse(ink_record, 0, 366), 362)
    except opju.OriginFormatError:
        return None
    return dict(
        visible=bool(far[38]),
        color=color,
        linewidth=origintext.page_points(opju.uint16(far, 21) / 500, layer_scale),
        length=origintext.page_points(length, layer_scale),
        major=marks["major"]["direction"] if marks["major"]["far"] else None,
        minor=marks["minor"]["direction"] if marks["minor"]["far"] else None,
    )


def matrix_projection(raw, start, stop, layer):
    """Full-circle matrix sectors with angular worksheet ticks and an absolute radial origin."""
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    if obj is None:
        raise opju.OriginFormatError("Missing matrix polar axis")
    angular, radial = _axis_packets(obj[-1], root_options=((98, 99), bytes(5)))
    lo, hi, step = struct.unpack_from("<3d", layer, 15)
    r0, r1, rstep = struct.unpack_from("<3d", layer, 58)
    left, top, right, bottom = opju.layer_bounds(layer)
    # The axis packets carry the projection in addition to the layer's numeric
    # bounds. A full-circle extent alone does not identify the first sector or
    # distinguish clockwise from counter-clockwise worksheet order.
    common = {
        124,
        128,
        129,
        130,
        131,
        135,
        143,
        192,
        193,
        196,
        197,
        201,
        212,
        243,
        244,
        246,
        247,
        278,
    }
    fields, values = angular[0]
    if (
        set(fields) != common | {183}
        or not values.startswith(bytes.fromhex("feff03feff0300"))
        or len(values) < 9
        or set(radial[0][0]) != common | {123, 136, 165, 266, 268, 269}
        or radial[0][1]
        != bytes.fromhex("8001feff03feff03006565010100000000b9ffffff0fa61da61da61da61d00641af03f00")
        or lo != 0.5
        or not 2 <= hi - lo <= 360
        or not (hi - lo).is_integer()
        or step != 1
        or rstep != 1
        or not 0 <= r0 < r1
        or not math.isfinite(r1)
        or left >= right
        or right - left != bottom - top
        or layer[56]
        or layer[99]
        or layer[104] & 64
    ):
        raise opju.OriginFormatError("Unsupported matrix angular orientation or radial scale")
    first, at = opju.decode_number(values, 8, values[7])
    if at >= len(values):
        raise opju.OriginFormatError("Missing matrix angular endpoint")
    last, at = opju.decode_number(values, at + 1, values[at])
    if (first, last) != (lo, hi) or values[at:] != bytes.fromhex(
        "010001300000808008a61da61da61da61d00"
    ):
        raise opju.OriginFormatError("Unresolved matrix sector origin or angular range")
    return dict(
        kind="polar",
        xlim=[0, math.tau],
        ylim=[r0, r1],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        polar={},
    )


@dataclass(frozen=True)
class SpokeExtent:
    layer_frame: tuple
    envelope: tuple
    body: bytes
    group: tuple
    number: tuple
    previous: float

    def resize(self, raw, packets, rows):
        # Viewer projects points using the angular group. The layer header also
        # stores its end. The nested reference lines have independent positions.
        new = rows + 1
        originpack.replace_header_fields(
            raw,
            packets,
            self.layer_frame,
            [(23, struct.pack("<d", self.previous), struct.pack("<d", new))],
        )
        length_at, start, end = self.group
        lo, hi = self.number
        group = self.body[start:lo] + opju.encode_number(new) + self.body[hi:end]
        body = self.body[:length_at] + opju.encode_varint(len(group)) + group + self.body[end:]
        span, packet = opju.replace_axis_object(raw, *self.envelope, body)
        packets[span] = packet


def radar_projection(raw, start, stop, layer, spoke_column, layout=None, *, references=None):
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    if obj is None:
        raise opju.OriginFormatError("Missing radar axis properties")
    spans, value_offsets = [], []
    angular, radial = _axis_packets(obj[-1], spans, value_offsets=value_offsets)
    x0, x1, xstep = struct.unpack_from("<3d", layer, 15)
    lo, hi, rstep = struct.unpack_from("<3d", layer, 58)
    left, top, right, bottom = opju.layer_bounds(layer)
    if (
        angular[0][0] != (124, 129, 130, 131, 183, 192, 193, 201, 212, 278)
        or angular[1:] != (((120,), b"\0"), ((91, 120), b"\0\0"))
        or radial[0][0] != (192, 212, 266)
        or radial[1] != ((91, 100, 120, 134, 139, 176), bytes(6))
        or not spoke_column
        or x0 != 1
        or xstep != 1
        or not x1.is_integer()
        or not 3 <= x1 - x0 <= 360
        or right - left != bottom - top
        or layer[56]
        or layer[99]
        or layer[104] & 64
        or not all(math.isfinite(v) for v in (lo, hi, rstep))
        or not lo < hi
        or rstep < 0
        or not math.isfinite(hi - lo)
    ):
        raise opju.OriginFormatError("Unresolved radar scale or spoke orientation")
    values = angular[0][1]
    if len(values) <= 2 or values[:2] != bytes(2):
        raise opju.OriginFormatError("Unresolved angular range mode")
    first, low_end = opju.decode_number(values, 3, values[2])
    if low_end >= len(values):
        raise opju.OriginFormatError("Missing radar angular endpoint")
    last, high_end = opju.decode_number(values, low_end + 1, values[low_end])
    if (first, last) != (x0, x1):
        raise opju.OriginFormatError("Radar spoke count differs from its angular scale")
    if references is not None:
        from . import originreference

        # Angular scale properties include a length-prefixed decimal parameter
        # after the two limits. The radial collection starts at the first field.
        size, pos = opju.varint(values, high_end)
        references["x"] = originreference.dormant_bounds(values, pos + size, opju.LINESTYLES)
        references["y"] = originreference.dormant_bounds(radial[0][1], 0, opju.LINESTYLES)
    if layout is not None:
        offset = value_offsets[0]
        owner = SpokeExtent(
            opju.record_frame(raw, start),
            obj[:4],
            bytes(obj[-1]),
            spans[0],
            (offset + low_end, offset + high_end),
            last,
        )
        layout.setdefault("spoke_axes", {}).setdefault(spoke_column, []).append(owner)
    return dict(
        kind="polar",
        xlim=[0, math.tau],
        ylim=[lo, hi],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
        polar=dict(spoke_column=spoke_column, radial_step=rstep, label_angle_deg=90),
    )


def radar_rulers(raw, layer, frames, axis, unit, padding, remember, patch):
    """A full circle uses the outer angular edge and the first radial edge."""
    from . import originmarks

    if layer[55] or layer[98] or layer[88] & 3 or len(frames) != 12:
        return False
    rulers = dict(length_scale=originmarks.LENGTH_SCALE, unit_pt=unit, **padding)
    inherited = {}
    groups = {}
    sources = []
    for dim, side, index in (("x", "top", 5), ("y", "left", 9)):
        span = frames[index][1:]
        label_span = frames[index - 1][1:]
        marks = opju.sparse(raw[slice(*span)], 0, 366, minimum=76)
        label = opju.sparse(raw[slice(*label_span)], 0, 366, minimum=76)
        if len(marks) < 366 or len(label) < 366 or marks[38] not in (0, 64):
            return False
        try:
            ink = opju.color(marks, 362)
            if label[362:366] == originaxisstyle.INHERITED_INK:
                inherited[dim] = side
            else:
                opju.color(label, 362)
        except opju.OriginFormatError:
            return False
        direction = originmarks.directions(marks)["major"]
        sources.append((dim, side, span, label_span, direction, marks[38], label[38] & 64))
        groups[dim + "_major"] = dict(
            near=bool(direction and dim == "y"),
            far=bool(direction and dim == "x"),
            direction=direction or "in",
            length=opju.uint16(marks, 74) / 10,
            width=opju.uint16(marks, 21) / 500,
            color=ink,
        )
        # Signed offsets follow the local tangent and outward normal, in
        # twentieths of the live em. They are independent of arm length.
        rulers[dim + "_offset_em"] = [v / 20 for v in struct.unpack_from("<bb", label, 55)]
    if inherited:
        axis["tick_label_spines"] = inherited
    axis["polar"]["rulers"] = rulers
    axis["tick_marks"] = groups
    for dim, side, span, label_span, direction, edge_visible, labels_visible in sources:
        gid = "axes_0." + dim + "ticks"
        if dim in inherited:
            remember(gid, "color", label_span, (362, side), "tick_label_ink")
        remember(gid, "visible", label_span, 38, "tick_labels")
        if not labels_visible:
            patch(gid, "visible", False)
        prefix = "spine_" + side
        remember("axes_0", prefix, span, 38, "axis_edge_visible")
        remember("axes_0", prefix + "_color", span, 362, "color")
        remember("axes_0", prefix + "_linewidth", span, 21, "points")
        remember(gid, "width", span, 21, "points")
        remember(gid, "mark_color", span, 362, "color")
        if not edge_visible:
            patch("axes_0", prefix, False)
        if direction:
            remember(gid, "direction", span, 37, "edge_tick_direction")
    return True


def add_radar(raw, curves, locations, axis, use, add, remember):
    from . import origingroupstyle

    colors, _ = origingroupstyle._group_slots_with_mode(
        raw, curves, ((0,), (0, 1)), group_flags=5, group_fill=True
    )
    for i, ((row, x, y, first, last), span) in enumerate(zip(curves, locations, strict=True), 1):
        if (
            row[76] != 200
            or x != axis["polar"]["spoke_column"]
            or first
            or row[17] != 1
            or row[28] != 2
            or row[30] != 20
            or row[157] != 14
            or row[156]
            or row[18] >= len(opju.LINESTYLES)
        ):
            raise opju.OriginFormatError("Unresolved radar polygon pen or fill")
        ink, slot = colors[i, "color"]
        head = curves[0][0]
        style = dict(edgecolor=ink, fill_opacity=(255 - head[286]) / 255)
        links = {}
        if i == 1:
            style.update(linewidth=opju.uint16(head, 21) / 500, linestyle=opju.LINESTYLES[head[18]])
        else:
            links["style_sources"] = {"linewidth": "plot1", "linestyle": "plot1"}
        face, fill_slot = colors[i, "facecolor"]
        if face is None:
            style["face_tint"] = 65
        else:
            style["facecolor"] = face
        sid = f"plot{i}"
        add(
            sid,
            "region",
            use(x, first, last),
            use(y, first, last),
            style,
            region={"shape": "radar_polygon"},
            **links,
        )
        owner = "series:" + sid
        remember(owner, "edgecolor", span, (362, slot), "group_color")
        remember(owner, "facecolor", span, (194, fill_slot), "group_color")
        remember(owner, "linewidth", locations[0], 21, "shared_points")
        remember(owner, "linestyle", locations[0], 18, "shared_linestyle")


def _circular_axis(raw, frames, axis, fields, layout, scale, obj, offset, position):
    flags, data = position
    if flags != (120,) or len(data) != 9 or data[0] not in (0, 1, 2) or not frames:
        return False
    value = struct.unpack_from("<d", data, 1)[0]
    if not math.isfinite(value):
        return False
    edges = [
        opju.sparse(memoryview(raw)[begin:end], 0, 366, minimum=76) for _, begin, end in frames
    ]
    near = edges[3]
    if (
        len(near) < 366
        or near[18]
        or near[38] not in (0, 64)
        or not math.isfinite(scale)
        or scale <= 0
    ):
        return False
    try:
        ink = opju.color(near, 362)
    except opju.OriginFormatError:
        if not near[38]:
            return False
        ink = "#000000"
        opju.note_unread("axis_format")
    axis["inner_angular_axis"] = dict(
        units="radius" if data[0] == 2 else "percent",
        position=value if data[0] else 0,
        visible=bool(near[38]),
        color=ink,
        linewidth=opju.uint16(near, 21) / 500 * scale,
    )
    if fields is not None:
        span = frames[3][1:]
        fields["axes_0", "angular_axis_position"] = span, (obj, offset), "angular_axis_position"
        fields["axes_0", "spine_bottom"] = span, 38, "axis_edge_visible"
        fields["axes_0", "spine_bottom_color"] = span, 362, "color"
        fields["axes_0", "spine_bottom_linewidth"] = span, (21, scale, "points"), "scaled_points"
    if layout is not None:
        layout["axis_frames"] = frames
    return not any(edge[38] for i, edge in enumerate(edges) if i != 3) and not (
        near[38] and near[37] >> 4
    )


def circular_bars(raw, start, stop, layer, plots, ids, records, fields, layout):
    from . import originbarcolors, origincategories, originplotlabel

    if len(plots) != 2 or [r[76] for r, _, _ in plots] != [203, 201]:
        raise opju.OriginFormatError("Unresolved radial bar overlays")
    (bar, begin, end), (label, other, finish) = plots
    obj = opju.layer_axis_object(raw, start, stop, b"\x19_polar_object\x05\x01")
    if not obj:
        raise opju.OriginFormatError("Missing radial bar axis")
    near_offsets = []
    angular, radial = _axis_packets(obj[-1], near_offsets=near_offsets, version=b"\x0a\x04")
    lo, hi, step = struct.unpack_from("<3d", layer, 15)
    rlo, rhi = struct.unpack_from("<2d", layer, 58)
    left, top, right, bottom = opju.layer_bounds(layer)
    flags, values = angular[0]
    if (
        flags != (129, 130, 131)
        or len(values) < 3
        or values[0]
        or angular[2] != ((91,), b"\0")
        or radial[0][0] != (266,)
        or radial[1:]
        != (
            (
                (100, 120, 134, 139),
                bytes.fromhex("0201") + struct.pack("<d", 10) + bytes.fromhex("900300"),
            ),
            (
                (91, 100, 120, 134, 139),
                bytes.fromhex("000201") + struct.pack("<d", 10) + bytes.fromhex("900302"),
            ),
        )
        or lo != 0.5
        or step != 1
        or rlo != 0
        or not math.isfinite(rhi)
        or rhi <= 0
        or right - left != bottom - top
        or layer[56]
        or layer[99]
    ):
        raise opju.OriginFormatError("Unsupported grouped polar bar axes")
    low, at = opju.decode_number(values, 2, values[1])
    if at >= len(values):
        raise opju.OriginFormatError("Incomplete angular interval")
    high, at = opju.decode_number(values, at + 1, values[at])
    amount, used = opju.varint(radial[0][1], 0)
    if (low, high) != (lo, hi) or at != len(values) or used != len(radial[0][1]) or amount > 20000:
        raise opju.OriginFormatError("Unresolved radial bar origin or angular range")
    _, x, y, first, last = opju.plot_columns(bar, ids)
    version = 0x5B
    groups = opju.plot_column_bindings(raw, end, other, ids, version, roles={40, 62})
    labels = opju.plot_column_bindings(raw, finish, stop, ids, version)
    if (
        groups.columns[40] != groups.columns[62]
        or labels.columns != {62: groups.columns[62]}
        or opju.plot_columns(label, ids)[1:] != (x, y, first, last)
        or opju.uint16(label, 25)
        or bar[506] >= 100
        or label[506] != bar[506]
        or bar[194:198] != bytes.fromhex("65000800")
        or bar[206]
        or bar[207]
        or bar[6] & 48
        or set((x, y, groups.columns[62])) - records.keys()
    ):
        raise opju.OriginFormatError("Unresolved circular bar worksheets or style")
    group = groups.columns[62]
    count = records[y].used
    if (
        first
        or last not in (0, count)
        or not 2 <= count <= 360
        or hi - lo != count
        or any(records[k].used != count for k in (x, group))
    ):
        raise opju.OriginFormatError("Unaligned radial bar rows")
    columns = {
        k: origincategories.read(raw, records[k], opju.MAX_JSON_NODES, worksheet_order=k == group)[
            0
        ][:count]
        for k in (x, group)
    }
    columns[y] = opju._column(raw, records[y], opju.MAX_JSON_NODES)
    if not all(
        type(v) in (float, int) and math.isfinite(v) and v >= 0 and not opju.is_missing(v)
        for v in columns[y]
    ):
        raise opju.OriginFormatError("Unresolved radial bar heights")
    span, body, palette = originbarcolors.point_lists(groups.packet, version)
    slot, n = originbarcolors.color_list(palette, 40, "Missing radial bar palette")
    colors = [opju.color(body, slot + i * 4) for i in range(n)]
    gap = bar[506] / 100
    pitch = (1 - gap) * math.tau / count
    fraction = opju.uint16(bar, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS
    axis = dict(
        id="axis",
        kind="polar",
        polar=dict(bar_inner_ratio=amount / 20000),
        xlim=[0, math.tau],
        ylim=[rlo, rhi],
        xscale="linear",
        yscale="linear",
        invert_x=False,
        invert_y=False,
    )
    frames = opju.axis_format_frames(raw, start, stop)
    complete = _circular_axis(
        raw,
        frames,
        axis,
        fields,
        layout,
        struct.unpack_from("<d", layer, 139)[0],
        obj,
        near_offsets[0],
        angular[1],
    )
    series = dict(
        id="plot1",
        kind="bar",
        axes="axis",
        node="plot1",
        x=x,
        y=y,
        radial_bars=dict(group_column=group, gap_fraction=gap, colors=colors),
        style=dict(
            bar_width=pitch * fraction,
            edgecolor=opju.optional_color(bar, 210),
            linewidth=opju.uint16(bar, 208) / 500,
        ),
    )
    if fields is not None:
        owner = "series:plot1"
        fields[owner, "facecolor"] = span, (group, slot, n), "category_bar_fill"
        fields[owner, "bar_width"] = (begin, end), pitch, "interval_thickness"
        fields[owner, "linewidth"] = (begin, end), 208, "points"
        fields[owner, "edgecolor"] = (begin, end), 210, "color"
    if layout is not None:
        layout["worksheet_views"] = {k: (records[k], range(count)) for k in columns}
        layout["column_copy_outputs"] = tuple(columns)
    originplotlabel.circular_mode(groups, 24)
    originplotlabel.circular_mode(labels, 8)
    annotations = []
    for record, outside in ((bar, True), (label, False)):
        # Origin 2027 stores 3 in byte 132 of the same bar labels.
        if record[372] & ~16 != (3 if outside else 8) or record[130:134] not in (
            b"\x01\x00\x00\x00",
            b"\x01\x00\x03\x00",
        ):
            raise opju.OriginFormatError("Unsupported circular bar label source")
        if record[132] == 3:
            opju.note_resaved_layout("circular bar labels")
        style, family = originplotlabel.row_label_style(record)
        size = style["fontsize"]
        ink = "#000000" if record[134:138] == opju.AUTO_COLOR else opju.color(record, 134)
        placement = (
            {"end_label_column": x}
            if outside
            else {
                "number_format": {
                    **origincolumns.worksheet_number_format(raw, records[y]),
                    "minus_sign": "-",
                }
            }
        )
        for row in range(count):
            name = f"plot1_{'category' if outside else 'value'}_{row}"
            note = dict(
                id=name,
                node=name,
                text="",
                x=style["y"] + 1.336 * size / 4,
                y=style["x"],
                fontsize=size,
                color=ink,
                bar_value=dict(series=series["id"], row=row, **placement),
            )
            appearance = {"fontfamily": family}
            if not record[372] & 16:
                appearance["visible"] = False
            annotations.append((note, appearance))
    return axis, series, {"columns": columns}, annotations, complete
