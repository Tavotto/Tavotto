"""Worksheet endpoints and physical layout of an Origin correlation chord DataPlot."""

import math
import struct

from . import opju, originbarcolors, origincategories, originmatrix, origintext
from .opju import OriginFormatError

_LAYOUT = bytes.fromhex("87111111 14000100")


def read(raw, plot, stop, ids, records, unit, layout):
    record, _, end = plot
    bound = opju.plot_column_bindings(raw, end, stop, ids, 0x74, roles={44, 84})
    roles, settings = bound.columns, bound.style
    _, source, target, first, last = opju.plot_columns(record, ids)
    keys = (source, target, roles[84], roles[44])
    if first or len(set(keys)) != 4 or any(key not in records for key in keys):
        raise OriginFormatError("Unresolved chord worksheet range")
    last = last or records[source].used
    if not 0 < last <= 16384 or any(records[key].used < last for key in keys):
        raise OriginFormatError("Incomplete chord worksheet range")
    columns = {}
    for key in keys:
        rec = records[key]
        if key in (source, target):
            if not rec.text_table:
                raise OriginFormatError("Unsupported chord node storage")
            cells = origincategories.read(raw, rec, opju.MAX_JSON_NODES, worksheet_order=True)[0]
        else:
            cells = opju._column(raw, rec, opju.MAX_JSON_NODES)
        columns[key] = cells[:last]
    # The two categorical ranks on this matrix-derived plot are aligned. A
    # first-seen ordering of a partial or independently sorted view would move nodes.
    names = list(dict.fromkeys(columns[source]))
    if (
        not 2 <= len(names) <= 128
        or last != len(names) ** 2
        or any(
            (a, b) != (names[i % len(names)], names[i // len(names)])
            for i, (a, b) in enumerate(zip(columns[source], columns[target], strict=True))
        )
    ):
        raise OriginFormatError("Unsupported chord matrix category order")
    tag = settings.find(_LAYOUT)
    if (
        tag < 4
        or tag + 164 > len(settings)
        or settings.find(_LAYOUT, tag + 1) >= 0
        or record[230:236] != bytes.fromhex("f7ffffff 0000")
        or record[238:242] != opju.AUTO_COLOR
        or settings[tag + 8 : tag + 16] != bytes.fromhex("a0000000 7d25c07a")
        or settings[tag + 92 : tag + 100] != bytes.fromhex("00010001 00000000")
    ):
        raise OriginFormatError("Unsupported chord layout options")
    thickness, gap = struct.unpack_from("<HH", settings, tag + 32)
    angle, radius = struct.unpack_from("<hH", settings, tag + 88)
    step = struct.unpack_from("<d", settings, tag + 100)[0]
    _, palette, members = originbarcolors.point_lists(bound.packet, 0x74)
    offset, count = originbarcolors.color_list(members, 40, "Unresolved chord colour list")
    if not math.isfinite(step) or step <= 0:
        raise OriginFormatError("Unresolved chord tick spacing")
    scale, _ = originmatrix.palette(bound.packet)
    # Origin 2027 draws the tick numbers at the size held here, also after it
    # saves the page again; the value at tag + 38 does not move them.
    if settings[tag + 265 : tag + 267] == b"\x70\x81":
        tick_size = opju.uint16(settings, tag + 267)
    else:
        tick_size = opju.uint16(settings, tag + 38) / 100
    spec = dict(
        weight=roles[84],
        color_column=roles[44],
        scale=scale,
        colors=[opju.color(palette, offset + 4 * i) for i in range(count)],
        radius=radius / 10000,
        thickness=thickness / 1000,
        start_angle=(90 - angle / 100) % 360,
        gap_angle=360 * gap / 1000,
        tick_step=step,
        label_fontsize=opju.uint16(record, 122),
        tick_fontsize=tick_size,
        fontfamily=origintext.INHERITED_FAMILY,
        edgewidth=math.floor(opju.uint16(record, 236) / (500 * unit) + 0.5) * unit,
        link_alpha=(255 - record[229]) / 255,
        node_alpha=(255 - record[286]) / 255,
    )
    if layout is not None:
        layout["worksheet_views"] = {key: (records[key], range(last)) for key in keys}
    return dict(
        id="chords", node="chords", axes="axis", kind="chord", x=source, y=target, chord=spec
    ), dict(columns=columns)
