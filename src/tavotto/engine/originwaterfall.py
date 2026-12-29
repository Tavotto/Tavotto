"""Read the depth axis and page displacement of a 2D Origin waterfall layer."""

import math
import re
import struct
from dataclasses import dataclass

from . import opju


@dataclass(frozen=True)
class Projection:
    z_min: float
    z_max: float
    z_step: float
    x_fraction: float
    y_fraction: float
    source: str
    grid_planes: tuple[str, ...]
    floor_fill: str | None
    labels_in_plane: bool

    def plane_offset(self, z):
        """Axis fractions relative to the back plane, positive to the right and up."""
        level = (z - self.z_min) / (self.z_max - self.z_min)
        return level * self.x_fraction, level * self.y_fraction


def _grid_planes(raw, start, stop):
    # Plane entries live in the layer's framed SYSTEM group. A stored colour
    # of zero still enables the plane. Only an absent entry hides its grids.
    source, data = opju.depth_settings(raw, start, stop)
    if data[:4] != bytes.fromhex("a2020100"):
        raise opju.OriginFormatError("Unsupported waterfall plane settings")
    data = data[4:]
    planes = {346: "xy", 348: "yz", 350: "xz"}
    fields = {}
    i = 0
    while i < len(data) and data[i]:
        key, i = opju.varint(data, i)
        if key not in (*planes, 352) or key in fields or data[i : i + 1] != b"\x01":
            raise opju.OriginFormatError("Unresolved waterfall plane setting")
        fields[key], i = opju.varint(data, i + 1)
    if data[i : i + 3] != bytes(3):
        raise opju.OriginFormatError("Invalid waterfall plane settings")
    fills = {}
    for key, plane in planes.items():
        if key in fields:
            # 平面颜色是带符号整数（zigzag）；直接 RGB 时整面填色，-4 与 0 不填
            value = (fields[key] >> 1) ^ -(fields[key] & 1)
            if value >> 24 == 1:
                fills[plane] = opju.color(struct.pack("<i", value), 0)
    enabled = tuple(plane for key, plane in planes.items() if key in fields)
    # 键 352 是瀑布图页的“In Plane Z Axis Title”（Origin 2027 切换实测：开 4、关 0）。
    # 名字只提标题，深度轴的刻度字也一起躺进底面。
    in_plane = fields.get(352) == 4
    # 只有底面画得出填色；瀑布图页面本来就带坐标轴外观的提示
    return source, enabled, fills.get("xz"), in_plane


def read(raw, start, stop, *, prefixes=opju.framed_prefixes):
    """Only the layer's typed &0 annotation identifies this non-Cartesian layout."""
    skew = None
    for header, _, end in prefixes(raw, start, stop, 104):
        if header[:2] != bytes(2):
            continue
        name = bytes(header[70:]).split(b"\0", 1)[0]
        if (header[2], name) == (6, b"&0"):
            if skew is not None or raw[end : end + 2] != b"\0\x80":
                raise opju.OriginFormatError("Ambiguous waterfall offsets")
            value, pad, _ = opju.indexed_text_frame(raw, end + 1, stop)
            if len(value + pad) != struct.unpack_from("<I", header, 35)[0]:
                raise opju.OriginFormatError("Invalid waterfall offset record")
            number = rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
            if len(value) > 80 or not re.fullmatch(number + b"," + number, value):
                raise opju.OriginFormatError("Invalid waterfall offset pair")
            skew = tuple(float(v) / 100 for v in value.split(b","))
    if skew is None:
        return None
    _, scale = opju.z_axis_record(raw, prefixes(raw, start, stop, 104), stop)
    low, high, step = struct.unpack_from("<3d", scale)
    if (
        not all(map(math.isfinite, (low, high, step, high - low)))
        or low >= high
        or step <= 0
        or scale[41]
    ):
        raise opju.OriginFormatError("Unsupported waterfall depth scale")
    return Projection(low, high, step, *skew, *_grid_planes(raw, start, stop))


def axis_frames(raw, start, end):
    """Three consecutive X/Y/Z six-record groups, each with its own terminator.

    Waterfall edge records can name a different Origin font than the grids.
    Their physical framing, not the font in the sparse prefix, delimits an axis.
    """
    for match in opju.AXIS_GROUP_FORMAT.finditer(raw, start, end):
        opju.note_axis_group(raw, match)
        pos = match.start()
        groups = []
        for _ in range(3):
            frames = []
            for _ in range(6):
                if pos >= end or raw[pos] != 128:
                    break
                size, begin = opju.varint(raw, pos + 1)
                finish = begin + size
                if finish > end or raw[begin : begin + 3] != b"\x01\x11\x82":
                    break
                frames.append((pos, begin, finish))
                pos = finish
            if len(frames) != 6 or raw[pos : pos + 6] != b"\0\0\0\0\0\n":
                break
            groups.append(frames)
            pos += 6
        if len(groups) == 3:
            return groups
    raise opju.OriginFormatError("Unresolved waterfall axis records")


def add_series(
    raw,
    curves,
    locations,
    axis,
    projection,
    use,
    add,
    remember,
    linestyles,
    depth_frames,
    read_scale,
    bind_color_scale,
    page_unit,
    layer_scale,
):
    from . import origingroupstyle
    from .originaxisstyle import grid_pen
    from .origingroupstyle import (
        FILL_ABOVE_CURVE,
        FILL_FLAGS,
        FILL_TRANSPARENCY,
        LINE_TRANSPARENCY,
        OPACITY_STEPS,
        SEPARATE_FILL_TRANSPARENCY,
        band_transparency,
    )

    if not curves:
        raise opju.OriginFormatError("Missing curves on a projected depth axis")
    head = curves[0][0]
    mapped = head[30] == 16 and head[FILL_ABOVE_CURVE : FILL_ABOVE_CURVE + 4] == bytes.fromhex(
        "ffff6000"
    )
    if any(
        r[76] != 200
        or r[17] != 1
        or r[18] >= len(linestyles)
        or r[38] in (0x20, 0x21)
        or r[28] != 2
        or r[30] != (16 if mapped else 80)
        or r[200]
        or r[201]
        or r[206]
        or (r[6] & 48) != (32 if i == 0 else 16)
        for i, (r, *_) in enumerate(curves)
    ):
        raise opju.OriginFormatError("Unsupported fill or stroke on a projected depth axis")
    if mapped:
        origingroupstyle._sequential_slots(raw, curves, ((),), group_flags=3)
        for r, *_ in curves:
            if (
                r[18]
                or r[194:198] != r[362:366]
                or r[364:366] != b"\x60\0"
                or r[LINE_TRANSPARENCY]
                or band_transparency(r)
            ):
                raise opju.OriginFormatError("Unsupported mapped waterfall pen or brush")
        scale, table, colorbar, coordinates = read_scale(locations[0][1])
    else:
        brushes = origingroupstyle._sequential_slots(raw, curves, ((1,),), group_flags=5)
    spec = dict(
        limits=[projection.z_min, projection.z_max],
        step=projection.z_step,
        offset=[projection.x_fraction, projection.y_fraction],
        source=projection.source,
    )
    if set(projection.grid_planes) != {"xz", "yz"}:
        spec["grid_planes"] = list(projection.grid_planes)
    if projection.floor_fill:
        spec["floor_fill"] = projection.floor_fill
    if projection.labels_in_plane:
        spec["labels_in_plane"] = True
    _, a, b = depth_frames[1]
    grid = grid_pen(memoryview(raw)[a:b], layer_scale)
    if grid and grid["visible"]:
        axis.setdefault("gridlines", {})["z_major"] = grid
    edges = {}
    for side, (label_frame, pen_frame) in zip(
        ("near", "far"), (depth_frames[2:4], depth_frames[4:6]), strict=True
    ):
        label, pen = (
            opju.sparse(memoryview(raw)[a:b], 0, 366) for _, a, b in (label_frame, pen_frame)
        )
        if (
            pen[37] >> 4 not in (0, 10)
            or label[38] & 64
            and (label[37] & 15 or struct.unpack_from("<h", label, 19)[0])
        ):
            raise opju.OriginFormatError("Unresolved projected axis labels or ticks")
        edges[side] = dict(
            visible=bool(pen[38]),
            color=opju.color(pen, 362),
            linewidth=opju.uint16(pen, 21) / 500 * layer_scale,
            length=opju.uint16(pen, 74) / 10 * layer_scale if pen[37] & 48 else 0,
            label_size=opju.uint16(label, 21) * layer_scale if label[38] & 64 else 0,
            label_color=opju.color(pen if label[362:366] == opju.AUTO_COLOR else label, 362),
        )
        # 与平面坐标轴同一对字节：数字的水平、垂直偏移（右、上为正，每格字号的 5%）。
        if edges[side]["label_size"] and any(shift := struct.unpack_from("<2b", label, 55)):
            edges[side]["label_shift_em"] = [step / 20 for step in shift]
    spec["edges"] = edges
    axis["depth_projection"] = spec
    left, top, width, height = axis["rect"]
    axis["rect"] = [
        left + spec["offset"][0] * width,
        top - spec["offset"][1] * height,
        width,
        height,
    ]
    stroke = (
        {}
        if mapped
        else {
            "alpha": (OPACITY_STEPS - head[LINE_TRANSPARENCY]) / OPACITY_STEPS,
            "color": opju.color(head, 362),
            "linewidth": opju.uint16(head, 21) / 500 * layer_scale,
            "linestyle": linestyles[head[18]],
        }
    )
    for i, ((_, xcol, ycol, first, last), span) in enumerate(
        zip(curves, locations, strict=True), 1
    ):
        x, y = use(xcol, first, last), use(ycol, first, last)
        sid = f"plot{i}"
        bid = f"band{i}"
        if mapped:
            add(
                bid,
                "band",
                x,
                y,
                {"linewidth": page_unit},
                to_axis_floor=True,
                interval_scale_source="plot1",
            )
            if i == 1:
                scale["column"] = y
                add(
                    sid,
                    "line",
                    x,
                    y,
                    {"linewidth": opju.uint16(head, 21) / 500 * layer_scale},
                    stroke_scale=scale,
                )
                bind_color_scale(sid, table, colorbar, coordinates)
            else:
                add(
                    sid,
                    "line",
                    x,
                    y,
                    {},
                    interval_scale_source="plot1",
                    style_sources={"linewidth": "plot1"},
                )
            for name in (sid, bid):
                remember("series:" + name, "cmap", table.span, table, "palette")
            remember(
                "series:" + sid,
                "linewidth",
                locations[0],
                (21, layer_scale, "points"),
                "shared_scaled_points",
            )
            continue
        ink, slot = brushes[i, "facecolor"]
        style = dict(facecolor=ink, edgecolor="none", linewidth=0, alpha_steps=OPACITY_STEPS)
        if i == 1:
            style["alpha"] = (OPACITY_STEPS - band_transparency(head)) / OPACITY_STEPS
        band_links = {} if i == 1 else {"style_sources": {"alpha": "band1"}}
        add(bid, "band", x, y, style, to_axis_floor=True, **band_links)
        remember("series:" + bid, "facecolor", span, (FILL_ABOVE_CURVE, slot), "group_color")
        remember("series:" + bid, "alpha", locations[0], FILL_TRANSPARENCY, "shared_band_alpha")
        links = {} if i == 1 else {"style_sources": {k: "plot1" for k in stroke}}
        add(sid, "line", x, y, dict(stroke if i == 1 else {}, alpha_steps=OPACITY_STEPS), **links)
        if head[FILL_FLAGS] & SEPARATE_FILL_TRANSPARENCY:
            remember("series:" + sid, "alpha", locations[0], LINE_TRANSPARENCY, "shared_opacity")
        for prop, offset, encoding in (
            ("color", 362, "color"),
            ("linewidth", (21, layer_scale, "points"), "scaled_points"),
            ("linestyle", 18, "linestyle"),
        ):
            remember("series:" + sid, prop, locations[0], offset, "shared_" + encoding)
