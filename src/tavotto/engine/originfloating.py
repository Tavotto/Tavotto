"""Paired worksheet columns sharing one floating-bar body, end labels and connectors."""

import struct

from . import opju
from .opju import OriginFormatError


def bound_columns(raw, curves, spans, stop, ids):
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
    if r[6] & 48 != 32 or curves[1][0][6] & 48 != 16 or xcol is None or lower == high:
        raise OriginFormatError("Unresolved floating column endpoints")
    options = opju.plot_column_bindings(raw, spans[0][1], spans[1][0], ids, 0x74, roles={32})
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
