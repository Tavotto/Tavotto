"""Grouped horizontal columns and their worksheet-bound row captions on exchanged axes."""

import re
import struct

from . import opju, originbarcolors, origincolumns, originplotlabel


def _group_palette(plot, role):
    frame, body, members = originbarcolors.point_lists(plot.packet, 0x74)
    slot, count = originbarcolors.color_list(members, role, "Unresolved grouped column palette")
    return frame, slot, [opju.color(body, slot + 4 * i) for i in range(count)]


def _label_settings(plot, *, caption):
    _, body = plot.packet
    child = plot.child
    style = child + 13
    head = body[style : style + 8]
    # Origin 2027 writes a longer block: five more settings in 16 more bytes.
    sizes = {struct.pack("<II", 39, 600): 608, struct.pack("<II", 44, 616): 624}
    if (
        body[child + 8 : style] != bytes.fromhex("01000000 00")
        or bytes(head) not in sizes
        or body[style + 46 : style + 47] != bytes([24 if caption else 8])
    ):
        raise opju.OriginFormatError("Unsupported grouped plot label mode")
    if sizes[bytes(head)] != 608:
        opju.note_resaved_layout("pyramid label block")
    pos = style + sizes[bytes(head)]

    def take(size=None):
        nonlocal pos
        if pos + 4 > len(body):
            raise opju.OriginFormatError("Truncated grouped plot label settings")
        n = struct.unpack_from("<I", body, pos)[0]
        pos += 4 + n
        if pos > len(body) or (size is not None and n != size):
            raise opju.OriginFormatError("Invalid grouped plot label record")
        return body[pos - n : pos]

    take(16)
    take(12)
    palette = take()
    if (
        len(palette) < 16
        or palette[:8] != opju.POINT_VALUES
        or len(palette) != 16 + 4 * struct.unpack_from("<I", palette, 8)[0]
    ):
        raise opju.OriginFormatError("Invalid grouped plot label palette")
    take(4)
    take(4)
    expr = take()
    if not caption and expr == b"\0":
        return None
    if (
        caption
        and (match := re.fullmatch(rb"Y2\*([0-9]+(?:\.[0-9]+)?)\x00", expr))
        and len(expr) <= 32
    ):
        return float(match[1])
    raise opju.OriginFormatError("Unsupported grouped plot label coordinate")


def add_series(
    raw,
    curves,
    spans,
    stop,
    ids,
    category,
    records,
    use,
    use_text_group,
    add,
    remember,
    notes,
    unit,
):
    types = [r[76] for r, *_ in curves]
    if types not in ([203], [203, 201]):
        raise opju.OriginFormatError("Unsupported horizontal column overlays")
    r, xcol, ycol, first, last = curves[0]
    if (
        xcol != category
        or first
        or last not in (0, records[ycol].used)
        or r[6] & 48
        or r[156]
        or r[206]
        or r[207]
        or r[506] >= 100
        or r[372] & ~16 != 3
        or r[130:134] != bytes.fromhex("01000300")
        or r[134:138] != opju.AUTO_COLOR
        or r[194:198] not in (bytes.fromhex("65000800"), bytes.fromhex("66000800"))
    ):
        raise opju.OriginFormatError("Unsupported grouped horizontal column style")
    end = spans[1][0] if len(spans) > 1 else stop
    bindings = opju.plot_column_bindings(raw, spans[0][1], end, ids, 0x74, roles={40, 62})
    if bindings.columns[40] != bindings.columns[62]:
        raise opju.OriginFormatError("Unresolved grouped column worksheet")
    group = use_text_group(bindings.columns[62], first, last)
    x, y = use(ycol, first, last), use(xcol, first, last)
    span, slot, colors = _group_palette(bindings, 40)
    _label_settings(bindings, caption=False)
    gap = r[506] / 100
    spec = dict(
        group_column=group, gap_fraction=gap, colors=colors, labels_visible=bool(r[372] & 16)
    )
    style = dict(
        edgecolor=opju.color(r, 210),
        linewidth=opju.uint16(r, 208) / 500,
        bar_width=(1 - gap) * opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS,
    )
    add("plot1", "bar", x, y, style, orientation="horizontal", grouped_intervals=spec)
    owner = "series:plot1"
    remember(owner, "facecolor", span, (group, slot, len(colors)), "category_bar_fill")
    remember(owner, "edgecolor", spans[0], 210, "color")
    remember(owner, "linewidth", spans[0], 208, "points")
    remember(owner, "bar_thickness", spans[0], 1 - gap, "interval_thickness")
    count = records[ycol].used
    if (
        count != records[xcol].used
        or count != records[bindings.columns[62]].used
        or count > opju.MAX_JSON_NODES // 24
    ):
        raise opju.OriginFormatError("Unaligned or oversized grouped worksheet")
    number_format = {
        **origincolumns.worksheet_number_format(raw, records[ycol]),
        "minus_sign": "-",
    }
    for i, (plot, labels, values, begin, finish) in enumerate(curves):
        anchor = dict(at_end=True, page_unit_pt=unit, number_format=number_format)
        if i:
            if (
                (labels, values, begin, finish) != (xcol, ycol, first, last)
                or opju.uint16(plot, 25)
                or plot[372] & ~16
                or plot[506] != r[506]
                or plot[130:134] != bytes.fromhex("01080300")
            ):
                raise opju.OriginFormatError("Unsupported grouped row label overlay")
            label_bindings = opju.plot_column_bindings(raw, spans[i][1], stop, ids, 0x74)
            if label_bindings.columns != {
                62: bindings.columns[62],
                18: bindings.columns[62],
            }:
                raise opju.OriginFormatError("Unresolved grouped row label source")
            _, _, palette = _group_palette(label_bindings, 18)
            spec.update(row_label_colors=palette, row_labels_visible=bool(plot[372] & 16))
            anchor = dict(
                end_label_column=y,
                x_max_factor=_label_settings(label_bindings, caption=True),
            )
        style, family = originplotlabel.row_label_style(plot)
        appearance = {"fontfamily": family}
        if i:
            appearance.update(ha="center", weight="bold")
        for row in range(count):
            name = f"{'row' if i else 'value'}{row + 1}"
            notes.append(
                (
                    dict(
                        id=name,
                        node=name,
                        text="",
                        color="auto",
                        **style,
                        bar_value=dict(series="plot1", row=row, **anchor),
                    ),
                    appearance,
                )
            )
            remember("text:" + name, "visible", spans[i], 372, "label_visible")
