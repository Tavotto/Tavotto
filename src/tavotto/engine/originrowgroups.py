"""Origin lines split by a categorical worksheet column, in first-appearance order."""

import re
import struct

from . import chartlooks, opju
from .originbarcolors import color_list, point_lists

_LEGEND = re.compile(r"(\\l\((\d+),m([1-9]\d{0,3}),(4 7 12|7 12|1|2)\) *)(.*)")


# Physical ink bounds in nominal point diameters. The vertex centroid stays
# on the data row for triangles, including when the marker size changes.
_FILLED = {
    "s": (1.02, 1.02, 0),
    "o": (1.16, 1.16, 0),
    "^": (1.36, 1.17, 0.195),
    "v": (1.36, 1.17, -0.195),
    "D": (1.45, 1.45, 0),
}


def filled_markers():
    return [
        dict(shape=shape, width=w, height=h, offset_y=dy) for shape, (w, h, dy) in _FILLED.items()
    ]


def closed_markers(shapes=("<", ">", "h", "p")):
    # 界面能换到的左右三角、六边形、五边形同样要有墨迹尺寸，缺了换形状后存不回
    return filled_markers() + [
        {k: v for k, v in m.items() if k != "stem_bounds"}
        for m in column_markers()
        if m["shape"] in shapes
    ]


def _plot_markers(code):
    # "*" 在 Origin 里是两个形状：8 号八线星号画描边，18 号与界面新选的星形是实心五角星
    as_rays = code in (8, None)
    rays = ("+", "x", "*") if as_rays else ("+", "x")
    star = () if as_rays else ("*",)
    return closed_markers(("<", ">", "h", "p", *star)), rays


def column_markers():
    markers = filled_markers() + [
        dict(shape="<", width=1.17, height=1.36, offset_x=-0.195, offset_y=0),
        dict(shape=">", width=1.17, height=1.36, offset_x=0.195, offset_y=0),
        dict(shape="h", width=1.11, height=1.28, offset_y=0),
        dict(shape="*", width=1.28, height=1.21, offset_y=0),
        dict(shape="p", width=1.28, height=1.21, offset_y=0),
        dict(shape="+", width=1.02, height=1.02, offset_y=0, stroke_width=0.08),
        dict(shape="x", width=1.16, height=1.16, offset_y=0, stroke_width=0.08),
    ]
    # The two error arms meet the interior of the selected symbol. The gap
    # scales with the symbol diameter, independently of the error pen width.
    stems = {
        "s": (-0.48, 0.48),
        "o": (-0.54, 0.54),
        "^": (-0.36, 0.72),
        "v": (-0.72, 0.36),
        "D": (-0.68, 0.68),
        "<": (-0.42, 0.42),
        ">": (-0.42, 0.42),
        "h": (-0.6, 0.6),
        "*": (-0.23, 0.62),
        "p": (-0.5, 0.62),
        "+": (-0.48, 0.48),
        "x": (0, 0),
    }
    return [{**symbol, "stem_bounds": list(stems[symbol["shape"]])} for symbol in markers]


def solid_markers():
    """分组实心散点的全部可选符号；界面换形状后仍能查到墨迹尺寸。"""
    return [{k: v for k, v in m.items() if k != "stem_bounds"} for m in column_markers()]


def stroke_markers(shapes, pen=0.08):
    # Diagonal rays extend to the corners of the glyph; pen width scales with size.
    dimensions = {
        "+": (1.03, 1.03),
        "x": (1.215, 1.215),
        "asterisk": (1.215, 1.215),
        "_": (1.03, pen),
        "|": (pen, 1.03),
    }
    markers = []
    for shape in shapes:
        width, height = dimensions["asterisk" if shape == "*" else shape]
        markers.append(dict(shape=shape, width=width, height=height, offset_y=0, stroke_width=pen))
    return markers


def marker_profile(header, star_code, *, pen_floor=False):
    """Keep the stroke independent of a solid symbol's switch to a separate fill."""
    code = header[24]
    pen = opju.symbol_thickness(header)
    interior = {0: "open", 1: "open", 2: "dot", 5: "cross"}[code]
    # The stroke is centred on the boundary, inside the measured ink extent.
    closed, rays = _plot_markers(star_code)
    return [
        {
            **m,
            "width": m["width"] - pen,
            "height": m["height"] - pen,
            "interior": interior,
            "stroke_width": pen,
            **({"min_stroke": opju.MIN_SYMBOL_PEN} if pen_floor else {}),
        }
        for m in closed
    ] + stroke_markers(rays, pen)


def grouped_marker_profile(header, *, pen_floor=False):
    """成组实心符号带连线：组内第 9 号是实心五角星，不是单独曲线的星号线。"""
    pen = opju.symbol_thickness(header)
    star = next(m for m in solid_markers() if m["shape"] == "*")
    return [m for m in marker_profile(header, None, pen_floor=pen_floor) if m["shape"] != "*"] + [
        {**star, "width": star["width"] - pen, "height": star["height"] - pen}
    ]


def paired_markers(code=None):
    closed, rays = _plot_markers(code)
    return closed + stroke_markers(rays)


def indexed_scatter(raw, start, stop, ids, record):
    """Solid scatter markers take their ink from a worksheet-indexed list."""
    version = 0x74
    binding = opju.plot_column_bindings(raw, start, stop, ids, version, roles={18})
    marker = opju.MARKERS.get(record[23])
    if (
        marker not in _FILLED
        or record[24]
        or record[32] & 32
        or record[310] != 255
        or record[302:306] != opju.AUTO_COLOR
    ):
        raise opju.OriginFormatError("Unresolved indexed scatter marker or worksheet column")
    frame, body, slots = point_lists(binding.packet, version)
    slot, count = color_list(slots, 18, "Unresolved indexed scatter palette")
    return (
        dict(
            column=binding.columns[18],
            colors=[opju.color(body, slot + 4 * i) for i in range(count)],
            symbols=dict(fixed_shape=marker, markers=filled_markers()),
        ),
        frame,
        slot,
    )


def scatter(raw, start, stop, ids, record):
    """A colour-subgrouped scatter uses the shared symbol ink for each row group."""
    versions = (0x74, 0x72)
    result = opju.plot_column_bindings(raw, start, stop, ids, versions)
    prediction = 10 in result.columns
    if (
        set(result.columns) != ({10, 19, 62} if prediction else {19, 62})
        or len(set(result.columns.values())) != 1
        or (record[23] != 0 if prediction else opju.MARKERS.get(record[23]) not in _FILLED)
        or record[24] != 0
        or record[306:310] != bytes.fromhex("00000020")
        or record[310] != 255
        or record[32] & 32
    ):
        raise opju.OriginFormatError("Unresolved scatter colour or symbol binding")
    frame, body, members = point_lists(result.packet, versions)
    # Role 19 identifies the worksheet column. In this solid-symbol mode the
    # live ink list is property 18 in the per-point directory.
    slot, count = color_list(members, 18, "Unresolved scatter colour list")
    # The Centroid tab stores its own bounded style object. A sibling template
    # with identical observations and palette selects ellipses instead of rays.
    # Origin 2027 writes version 4: the same 88 bytes, then more settings.
    tags = [bytes.fromhex("95111111" + v + "0100") for v in ("0300", "0400")]
    found = [tag for tag in tags if tag in body]
    tag = found[0] if found else tags[0]
    if tag == tags[1]:
        opju.note_resaved_layout("scatter centroid")
    at = body.find(tag)
    if (
        at < 4
        or len(found) != 1
        or body.find(tag, at + 1) >= 0
        or struct.unpack_from("<I", body, at - 4)[0] < 100
        or at + struct.unpack_from("<I", body, at - 4)[0] > len(body)
        or body[at + 8 : at + 12] != struct.pack("<I", 88)
    ):
        raise opju.OriginFormatError("Unresolved scatter centroid settings")
    center = body[at + 12 : at + 100]
    if (
        center[44:48] != (bytes.fromhex("41000200") if prediction else bytes.fromhex("11000200"))
        or center[20:44] != opju.AUTO_COLOR * 6
        or center[1:3] != bytes(2)
        or center[6:9] != bytes(3)
    ):
        raise opju.OriginFormatError("Unsupported centroid line, label or ellipse appearance")
    group = dict(
        column=result.columns[62], colors=[opju.color(body, slot + 4 * i) for i in range(count)]
    )
    ellipse = None
    # The centroid settings keep one pen per line kind: spokes, then prediction
    # ellipses. Origin 2027 draws each from its own word.
    pen = 12 if prediction else 10
    width = opju.uint16(center, pen) / 500
    pen_offset = at + 12 + pen  # ``at`` is reused below
    if prediction:
        levels = struct.unpack_from("<3d", center, 56)
        if (
            len(set(levels)) != 1
            or not 0 < levels[0] < 100
            or center[:10] != bytes.fromhex("02000032 00030000 0005")
            or set(members) != {18, 65534}
        ):
            raise opju.OriginFormatError("Unsupported scatter prediction region settings")
        tag, at, n = members[65534]
        if (
            tag != opju.POINT_VALUES
            or n != 24
            or struct.unpack_from("<24I", body, at) != tuple(range(n))
        ):
            raise opju.OriginFormatError("Unknown scatter symbol sequence")
        group["symbols"] = dict(markers=column_markers()[:10], sequence_length=n)
        ellipse = dict(level=levels[0] / 100, linewidth=width)
    else:
        group["spokes"] = dict(center="mean", linewidth=width)
        group["symbols"] = dict(fixed_shape=opju.MARKERS[record[23]], markers=filled_markers())
    return group, frame, slot, ellipse, pen_offset


def archived_scatter_series(current, archived):
    """Project the native circle into the original singleton marker representation."""
    symbols = current.get("row_groups", {}).get("symbols", {})
    if current["kind"] != "scatter" or symbols.get("fixed_shape") != "o":
        return current
    circle = {"markers": [m for m in symbols["markers"] if m["shape"] == "o"]}
    if current["id"] != archived["id"] or archived.get("row_groups", {}).get("symbols") != circle:
        return current
    return {**current, "row_groups": {**current["row_groups"], "symbols": circle}}


def read(raw, start, stop, ids, record, *, symbols):
    roles = {10, 16, 37, 62} if symbols else {10, 37, 62}
    result = opju.plot_column_bindings(raw, start, stop, ids, 0x5B, roles=roles)
    if record[17] != 1 or record[28] or record[362:366] != b"\x65\0\0\0":
        raise opju.OriginFormatError("Unresolved grouped line or connected fill")
    bindings = result.columns
    if len(set(bindings.values())) != 1:
        raise opju.OriginFormatError("Unresolved independent grouping and style columns")
    frame, body, members = point_lists(result.packet, 0x5B)
    slot, count = color_list(members, 10, "Unresolved grouped line colour sequence")
    colors = [opju.color(body, slot + 4 * i) for i in range(count)]
    tag, offset, n = members.get(37, (None, None, 0))
    if tag != bytes.fromhex("98111111 00000100") or not n:
        raise opju.OriginFormatError("Unresolved grouped line dash sequence")
    codes = struct.unpack_from(f"<{n}I", body, offset)
    if any(code >= len(opju.LINE_PENS) for code in codes):
        raise opju.OriginFormatError("Unsupported grouped line pattern")
    spec = dict(
        column=bindings[62], colors=colors, dashes=[opju.LINE_PENS[k].grouped for k in codes]
    )
    if symbols:
        if record[23:25] != b"\x65\0" or record[302:310] != opju.AUTO_COLOR * 2 or 16 in members:
            raise opju.OriginFormatError("Unresolved categorical symbol shape list or marker ink")
        # Bounds in nominal marker diameters from native 6, 9 and 18 pt pages.
        # The observation is the centroid, including for asymmetric triangles.
        spec["symbols"] = dict(
            gap=0.82,
            legend_gap=0.72,
            markers=filled_markers(),
        )
        spec["symbols"]["markers"].extend(stroke_markers(("+", "x", "asterisk", "_", "|")))
    return spec, frame, slot


def legend_entry(row, columns, *, profile=False, indexed_symbols=(), category_fill=False):
    match = _LEGEND.fullmatch(row)
    if not match:
        return None
    prefix, plot, ordinal, attrs, native = match.groups()
    if (attrs == "2") != category_fill or (attrs == "1") != (
        profile or int(plot) in indexed_symbols
    ):
        raise opju.OriginFormatError("Unsupported grouped legend sample")
    linked = native == f"%({plot},m{ordinal},{attrs.split()[0]})"
    if int(plot) not in columns or not 1 <= int(ordinal) <= 1024 or ("%(" in native and not linked):
        raise opju.OriginFormatError("Unresolved grouped line legend reference")
    return int(plot), int(ordinal) - 1, linked, native, prefix


# Line samples, measured on Origin 2027 exports of one Arial grouped legend at
# 12, 16, 24 and 32 pt with 1, 2, 4 and 8 rows: the box grows 1.227 em a row and
# the first row sits lower than in the categorical legend below.
LINE_KEY_STYLE = dict(handlelength=2.23, handletextpad=0.26, labelspacing=0.293)
LINE_KEY_HEADROOM = 0.162


# The colour key of a radial bubble plot, measured on Origin 2027 (Arial) at
# 12, 18, 24 and 32 pt with 4, 8 and 12 rows. The saved box is the painted one:
# (rows - 1) rows plus 1.14 em, with swatches 0.8 em high and 1.79 em wide.
BUBBLE_KEY_STYLE = dict(borderpad=0.0, handlelength=1.79, handletextpad=0.51)
BUBBLE_KEY_HEIGHT = 0.8
_BUBBLE_EDGES = 1.14


def bubble_key_spacing(height, fontsize, rows):
    """The labelspacing which puts the rows of the saved box where Origin does."""
    return (height / fontsize - _BUBBLE_EDGES) / max(1, rows - 1) - chartlooks.BUBBLE_TEXT_LINE


def legend_style(border, *, marker_only=False):
    # Centre-line widths, adjacent text gaps and baseline pitch were measured
    # on native 12, 16 and 24 pt pages of the same categorical legend.
    style = dict(handlelength=2.32, handletextpad=0.32, borderpad=0.135, labelspacing=0.27)
    if marker_only:
        # Square-only keys have a shorter sample and inset their first label
        # farther from the frame. Dimensions are measured in legend font sizes.
        style.update(handlelength=1.82, handletextpad=0.48, borderpad=0.34, labelspacing=0.294)
    if border == 128:
        style.update(frame_rounded=False, frame_linewidth=0.5, edgecolor="#000000", framealpha=1.0)
    return style
