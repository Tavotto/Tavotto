"""Column geometry derived from the bound worksheet at render time."""

import math
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import partial


def format_row_number(value, spec):
    mode, digits = spec["mode"], spec["digits"]
    number = Decimal(str(value)) if value else Decimal(0)
    with localcontext() as ctx:
        ctx.rounding = ROUND_HALF_UP
        if mode == "fixed":
            return format(number, f".{digits}f")
        if mode == "significant":
            if not number:
                return format(number, f".{digits - 1}f")
            exponent = number.adjusted()
            if abs(value) < 1e-3 or exponent >= digits:
                mantissa, power = format(number, f".{digits - 1}E").split("E")
                return f"{mantissa}E{int(power):+d}"
            return format(number, f".{digits - 1 - exponent}f")
        if not number:
            return "0"
        scientific = abs(value) < 1e-3 or abs(value) >= 1e7
        rounded = format(number, f".{digits}{'E' if scientific else 'f'}")
        mantissa, _, power = rounded.partition("E")
        if "." in mantissa:
            mantissa = mantissa.rstrip("0").rstrip(".")
        return f"{mantissa}E{int(power)}" if scientific else mantissa


def _row_label(value, _, *, labels, number_format):
    if not math.isfinite(value) or value != int(value) or not 1 <= value <= len(labels):
        return ""
    label = labels[int(value) - 1]
    if not isinstance(label, (float, int)):
        return label
    return format_row_number(label, number_format) if number_format else format(label, ".15g")


def set_row_tick_labels(axis, labels, number_format=None):
    """Format integer tick positions from their one-based worksheet rows."""
    axis.set_major_formatter(partial(_row_label, labels=labels, number_format=number_format))


def tinted_rgb(rgb, tint, *, toward=255):
    return tuple(
        ((round(channel * 255) * (100 - tint) + toward * tint) // 100) / 255 for channel in rgb[:3]
    )


def apply_axis_inks(links, applied=()):
    """Inherit a curve pen without copying its opacity."""
    for ax, target, source in links:
        gid = ax.get_gid()
        if target == "ylabel":
            if (f"{gid}.ylabel", "color") not in applied:
                ax.yaxis.label.set_color(source.get_color())
        elif (gid, "spine_color") not in applied and (gid, f"spine_{target}_color") not in applied:
            ax.spines[target].set_edgecolor(source.get_color())


def _marker_edge(strokes, segments, centres, line, markers):
    """Draw each nonzero arm from its marker edge to the data endpoint, even inside the symbol."""
    import numpy as np
    from matplotlib.markers import MarkerStyle

    marker = MarkerStyle(line.get_marker())
    scale = line.figure.dpi * line.get_markersize() / 72
    bounds = marker.get_path().get_extents(marker.get_transform())
    low, high = next(
        (
            m["stem_bounds"]
            for m in markers
            if m["shape"] == line.get_marker() and "stem_bounds" in m
        ),
        (bounds.ymin, bounds.ymax),
    )
    transform = strokes.get_transform()
    ends = transform.transform(np.asarray(segments).reshape(-1, 2)).reshape(-1, 2, 2)
    centres = transform.transform(centres)
    delta = ends[:, :, 1] - centres[:, None, 1]
    visible = delta != 0
    start = ends.copy()
    offsets = (
        np.where(delta < 0, low, high) * scale
        if line.get_visible() and len(marker.get_path().vertices)
        else 0
    )
    start[:, :, 1] = centres[:, None, 1] + offsets
    parts = np.stack((start[visible], ends[visible]), axis=1)
    return transform.inverted().transform(parts.reshape(-1, 2)).reshape(-1, 2, 2)


def _error_band(strokes, anchor):
    """Keep the fill and the open limits in the same editable collection."""
    import numpy as np
    from matplotlib.colors import to_rgb

    lower, upper = np.asarray(strokes.get_segments()).transpose(1, 0, 2)
    direction = anchor["direction"]
    edges = [
        edge for edge, opposite in ((upper, "minus"), (lower, "plus")) if direction != opposite
    ]
    fill = anchor["band_fill"]
    if fill == "none":
        strokes.set_segments(edges)
        return
    ink = strokes.get_color()[0]
    rgb = to_rgb(fill) if isinstance(fill, str) else tinted_rgb(ink, fill)
    # The fill is a closed loop. Drawing its outline would add two end caps.
    strokes.set_alpha(None)
    strokes.set_segments([np.vstack((upper, lower[::-1])), *edges])
    strokes.set_facecolors([(*rgb, ink[3])] + ["none"] * len(edges))
    strokes.set_edgecolors(["none"] + [ink[:3]] * len(edges))


def follow_series_anchors(anchors, ownership, explicit_colors):
    """Follow the rendered parent after edits to symbol size, colour or column positions."""
    from matplotlib.container import ErrorbarContainer

    for series, anchor in anchors.items():
        ink = None
        symbol = ownership["series:" + anchor["symbol"]][0]
        xs, ys = symbol.get_data()
        profiles = anchor.get("markers", ())
        if anchor.get("color") == "edge":
            ink = symbol.get_markeredgecolor()
        role = "series:" + series
        artists = ownership[role]
        if not isinstance(artists, ErrorbarContainer):
            artists[0].set_data(xs, ys)
            continue
        line, caps, collections = artists.lines
        if line is not None:
            line.set_data(xs, ys)
        for cap in caps:
            # Native zero-length arms have no cap, including the unused side of a one-sided error.
            tips = [(x, end) for x, y, end in zip(xs, ys, cap.get_ydata(), strict=True) if end != y]
            cap.set_data([x for x, _ in tips], [y for _, y in tips])
        if ink is not None and role not in explicit_colors:
            from matplotlib.colors import to_hex

            ink = to_hex(ink)
            for member in artists.get_children():
                member.set_color(ink)
            for cap in caps:
                cap.set_markeredgecolor(ink)
        for strokes in collections:
            if "band_fill" in anchor:
                _error_band(strokes, anchor)
                continue
            segments = strokes.get_segments()
            for x, seg in zip(xs, segments, strict=True):
                seg[:, 0] = x
            segments = _marker_edge(
                strokes, segments, list(zip(xs, ys, strict=True)), symbol, profiles
            )
            strokes.set_segments(segments)
