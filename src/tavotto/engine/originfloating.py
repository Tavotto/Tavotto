"""Paired worksheet columns sharing one floating-bar body, end labels and connectors."""

import struct

from . import opju
from .opju import OriginFormatError


def bound_columns(raw, curves, spans, stop, ids, *, grouped_rows=False):
    """Resolve each plot's numbered role and counted worksheet reference independently."""
    if (
        len(curves) != 2
        or any(row[0][76] != 207 for row in curves)
        or curves[0][1] != curves[1][1]
        or curves[0][3:] != curves[1][3:]
    ):
        raise OriginFormatError("Unsupported floating column grouping")
    r, xcol, lower, _, _ = curves[0]
    high = curves[1][2]
    if (
        r[6] & 48 != 32
        or curves[1][0][6] & 48 != 16
        or (xcol is None) != grouped_rows
        or lower == high
    ):
        raise OriginFormatError("Unresolved floating column endpoints")
    options = opju.plot_column_bindings(
        raw, spans[0][1], spans[1][0], ids, 0x74, roles={32, 62} if grouped_rows else {32}
    )
    partner = opju.plot_column_bindings(raw, spans[1][1], stop, ids, 0x74)
    if partner.columns != options.columns:
        raise OriginFormatError("Unresolved floating column label binding")
    return options


def add_series(r, head, x, baseline, y, linestyles, add, remember):
    """The first plot owns both pens and the fill, even when its endpoint is higher."""
    fill = opju.optional_color(r, 194)
    style = dict(
        facecolor=fill,
        edgecolor=opju.color(r, 210),
        linewidth=opju.uint16(r, 208) / 500,
        bar_width_fraction=opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS,
    )
    add("plot2", "bar", x, y, style, baseline_column=baseline)
    for prop, offset, encoding in (
        ("facecolor", 194, "optional_color"),
        ("edgecolor", 210, "color"),
        ("linewidth", 208, "points"),
        ("bar_width", x, "relative_column_width"),
    ):
        remember("series:plot2", prop, head, offset, encoding)
    if r[17] != 0x70 or r[18] >= len(linestyles):
        raise OriginFormatError("Unsupported floating column connector")
    add(
        "connectors",
        "line",
        x,
        y,
        dict(
            color=opju.color(r, 362),
            linewidth=opju.uint16(r, 21) / 500,
            linestyle=linestyles[r[18]],
        ),
        bar_anchor=dict(series="plot2", gaps=True),
        dash_stroke=dict(
            capstyle="round",
            patterns={style: opju.LINE_PENS[i].grouped for i, style in enumerate(linestyles) if i},
        ),
    )
    for prop, offset, encoding in (
        ("color", 362, "color"),
        ("linewidth", 21, "points"),
        ("linestyle", 18, "linestyle"),
    ):
        remember("series:connectors", prop, head, offset, encoding)


def captions(r, x, y, label_key, rows):
    size = opju.uint16(r, 122)
    dx, dy = struct.unpack_from("<hh", r, 126)
    if not 0 < size <= 512 or r[130] != 1 or r[131] != 0:
        raise OriginFormatError("Unsupported floating column label placement")
    # Native offsets are percentages of typographic line height. In the supported
    # centred placement its baseline is above the level even with zero Y offset.
    labels = []
    for row in range(rows):
        sid = f"level{row + 1}"
        labels.append(
            dict(
                id=sid,
                node=sid,
                text="",
                fontsize=size,
                color=opju.color(r, 134),
                x=size * 1.336 * dx / 100,
                y=size * (0.218 + 1.336 * dy / 100),
                data_anchor=dict(
                    axes="axis", row=row, x_column=x, y_column=y, text_column=label_key
                ),
            )
        )
    return labels


def archived_captions(series, archived, requested):
    """Earlier interval panels contained visible captions with individual visibility."""
    spec = series.get("grouped_intervals", {})
    if (
        spec.get("labels_visible") is True
        and "labels_visible" not in archived.get("grouped_intervals", {})
        and "labels_visible" not in requested.get("grouped_intervals", {})
    ):
        return {
            **series,
            "grouped_intervals": {k: v for k, v in spec.items() if k != "labels_visible"},
        }
    return series


def add_grouped_intervals(
    packet, r, spans, group, start, finish, labels, count, add, remember, notes
):
    """Horizontal floating bars share one colour per category and one plotted row per task."""
    from . import originbarcolors, originplotlabel

    if (
        len(r) <= 506
        or r[506] >= 100
        or r[194:198] != b"\0\0\0\x20"
        or r[130:134] != bytes.fromhex("01200300")
        or r[206]
        or r[207]
    ):
        raise OriginFormatError("Unsupported grouped interval brush or placement")
    frame, body, members = originbarcolors.point_lists(packet, 0x74)
    slot, colors = originbarcolors.color_list(members, 40, "Unresolved grouped interval palette")
    gap = r[506] / 100
    width = (1 - gap) * opju.uint16(r, opju.COLUMN_HALF_WIDTH) / opju.COLUMN_SPAN_STEPS
    add(
        "intervals",
        "bar",
        finish,
        group,
        dict(edgecolor=opju.color(r, 210), linewidth=opju.uint16(r, 208) / 500, bar_width=width),
        orientation="horizontal",
        baseline_column=start,
        grouped_intervals=dict(
            gap_fraction=gap,
            colors=[opju.color(body, slot + 4 * i) for i in range(colors)],
            labels_visible=bool(r[372] & 16),
        ),
    )
    remember("series:intervals", "facecolor", frame, (group, slot, colors), "category_bar_fill")
    for prop, field, encoding in (
        ("edgecolor", 210, "color"),
        ("linewidth", 208, "points"),
        ("bar_thickness", 1 - gap, "interval_thickness"),
    ):
        remember("series:intervals", prop, spans[0], field, encoding)
    style, family = originplotlabel.row_label_style(r)
    for row in range(count):
        sid = f"task{row + 1}"
        remember("text:" + sid, "visible", spans[0], 372, "label_visible")
        notes.append(
            (
                dict(
                    id=sid,
                    node=sid,
                    text="",
                    color=opju.color(r, 134),
                    **style,
                    bar_value=dict(series="intervals", row=row, end_label_column=labels),
                ),
                {"fontfamily": family},
            )
        )
