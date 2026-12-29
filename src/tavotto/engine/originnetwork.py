"""Translate a keyed correlation network DataPlot into the shared XY chart model."""

import math
import re
import struct

from . import opju, originmatrix, originrowgroups, origintext
from .opju import OriginFormatError


def add_network(
    raw,
    plot,
    stop,
    frame_rect,
    unit,
    layer_scale,
    ids,
    bind,
    add,
    read_colorbar,
    bind_scale,
    remember,
    notes,
):
    record, _, end = plot
    bound = opju.plot_column_bindings(
        raw, end, stop, ids, 0x5C, roles={10, 38, 84, 89, 98, 99, 132}
    )
    roles, settings = bound.columns, bound.style
    _, source, target, first, last = opju.plot_columns(record, ids)
    if (
        len({roles[k] for k in (10, 38, 84, 132)}) != 1
        or len({source, target, roles[10], roles[89], roles[98], roles[99]}) != 6
        or not source
        or not target
        or record[27:31] != bytes.fromhex("01000080")
        or record[362:366] != bytes.fromhex("65004000")
        or record[24] != 1
        or record[310] != 255
        or first < 0
    ):
        raise OriginFormatError("Unresolved network node or edge references")
    # Shape 2 is the flat ringed circle drawn below, checked against Origin 2027;
    # other node symbols are drawn as that circle too.
    if record[23] != 2:
        notes.append("symbol_appearance")
    # Origin 2027 writes version 4 of the same record.
    tags = [bytes.fromhex("8f111111" + v + "0100") for v in ("0300", "0400")]
    found = [m.start() for tag in tags for m in re.finditer(re.escape(tag), settings)]
    at = found[0] if len(found) == 1 else -1
    if found and settings.startswith(tags[1], at):
        opju.note_resaved_layout("network settings")
    if (
        at < 4
        or at + 92 > len(settings)
        or not 92 <= struct.unpack_from("<I", settings, at - 4)[0] <= len(settings) - at
        or settings[at + 8 : at + 18] != bytes.fromhex("50000000 18000000 0200")
        or settings[at + 19] != 1
    ):
        raise OriginFormatError("Unresolved native network link settings")
    transparency = list(struct.unpack_from("<2I", settings, at + 84))
    curvature = settings[at + 18] / 200
    if max(transparency) > 100 or curvature > 0.5:
        raise OriginFormatError("Invalid native strength or curvature settings")
    # Version 92 stores the full-strength line width in points in the fixed
    # prefix before the palette and the variable-length network options.
    if at < 269:
        raise OriginFormatError("Incomplete network line format")
    width = struct.unpack_from("<f", settings, 265)[0]
    if not math.isfinite(width) or not 0 < width <= 100:
        raise OriginFormatError("Unsupported network line width")
    scale, table = originmatrix.palette(bound.packet)
    scale["links"] = dict(curvature=curvature, transparency_percent=transparency)
    source, target, weight = (bind(key, first, last) for key in (source, target, roles[10]))
    names, x, y = (bind(roles[role], 0, 0) for role in (89, 98, 99))
    width_offset = table.expanded_size - len(settings) + 265
    fontsize = opju.uint16(record, 122)
    if not fontsize or record[130] != 1 or any(record[126:130]) or record[131]:
        raise OriginFormatError("Unsupported network node label layout")
    # Round the physical ink radius to the page grid before subtracting half
    # the outline. Line2D specifies the centre line of a circular marker.
    nominal = opju.uint16(record, 25) / 500
    circle = next(shape for shape in originrowgroups.filled_markers() if shape["shape"] == "o")
    radius = math.floor(nominal * circle["width"] / (2 * unit) + 0.5) * unit
    outline = math.floor(1 / unit + 0.5) * unit
    if radius * 2 <= outline:
        raise OriginFormatError("Unresolved network symbol extent")
    scale["column"] = weight
    scale["links"].update(
        node_keys=names, source=source, target=target, markers="nodes", page_unit_pt=unit
    )
    add("edges", "line", x, y, {"linewidth": width}, stroke_scale=scale)
    remember("series:edges", "linewidth", table.span, width_offset, "network_linewidth")
    coords = {}
    guide = read_colorbar(scale, table, coords, layer_rect=frame_rect, layer_scale=layer_scale)
    bind_scale("edges", table, guide, coords)
    add(
        "nodes",
        "line",
        x,
        y,
        dict(
            linestyle="none",
            marker="o",
            markersize=2 * radius - outline,
            markerfacecolor=opju.color(record, 302),
            markeredgecolor=opju.color(record, 306),
            markeredgewidth=outline,
        ),
    )
    for prop, offset in (("markerfacecolor", 302), ("markeredgecolor", 306)):
        remember("series:nodes", prop, plot[1:], offset, "color")
    return names, x, y, fontsize, radius


def captions(names, x, y, fontsize, count, radius, record):
    for row in range(count):
        sid = f"node_label{row + 1}"
        appearance = dict(ha="center", fontfamily=origintext.INHERITED_FAMILY)
        if not record[372] & 16:
            appearance["visible"] = False
        yield (
            dict(
                id=sid,
                node=sid,
                text="",
                fontsize=fontsize,
                color=opju.color(record, 134),
                x=0.0,
                y=radius + fontsize * 0.218,
                data_anchor=dict(axes="axis", row=row, x_column=x, y_column=y, text_column=names),
            ),
            appearance,
        )
