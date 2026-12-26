"""Column geometry derived from the bound worksheet at render time."""

import math
from decimal import ROUND_HALF_UP, Decimal, localcontext
from functools import partial
from itertools import groupby

from .patchspec import with_patch_value


def sign_targets(gid, primary, values):
    """A whole-series colour edit owns both sign classes. A bar owns its current class."""
    if gid == primary:
        return ("positive", "negative")
    prefix = primary + ".bar_"
    row = gid.removeprefix(prefix)
    if row == gid or not row.isascii() or not row.isdecimal() or int(row) >= len(values):
        return ()
    height = values[int(row)]
    return ("positive",) if height > 0 else ("negative",) if height < 0 else ()


def bridge_rows(values, groups, totals):
    """Subtotal indices restart in each panel. Zero denotes its final observation."""
    from collections import Counter

    sizes = Counter(groups)
    subtotals = set(totals)
    indices, levels = {}, {}
    bottoms, slots = [], []
    for value, group in zip(values, groups, strict=True):
        index = indices.get(group, 0) + 1
        indices[group] = index
        total = index in subtotals or (0 in subtotals and index == sizes[group])
        bottom = 0 if total else levels.get(group, 0)
        levels[group] = bottom + value
        if not math.isfinite(levels[group]):
            raise ValueError("Cumulative bar exceeds the coordinate range")
        bottoms.append(bottom)
        slots.append(2 if total else int(value < 0))
    return bottoms, slots


def panel_bars(ax, xs, ys, groups, levels, label, kwargs):
    """Paint a panel at a time in the common clipping frame. Keep worksheet row identities."""
    from matplotlib.container import BarContainer
    from matplotlib.transforms import Affine2D

    count = len(levels)
    indices = {name: i for i, name in enumerate(levels)}
    order = sorted(range(len(groups)), key=lambda row: indices[groups[row]])
    transforms = [
        (ax.transData - ax.transAxes)
        + Affine2D().scale(1 / count, 1).translate(i / count, 0)
        + ax.transAxes
        for i in range(count)
    ]
    ordered = dict(kwargs)
    for key in ("bottom", "color"):
        ordered[key] = [kwargs[key][row] for row in order]
    painted = ax.bar([xs[row] for row in order], [ys[row] for row in order], label=label, **ordered)
    by_row = list(painted.patches)
    for row, bar in zip(order, painted.patches, strict=True):
        bar.set_transform(transforms[indices[groups[row]]])
        by_row[row] = bar
    # The patch insertion order controls overpainting across a panel boundary.
    # The editor indexes the same artists by worksheet row, including after regrouping.
    ax.containers.remove(painted)
    container = BarContainer(
        by_row, datavalues=ys, orientation="vertical", label=painted.get_label()
    )
    ax.add_container(container)
    return container


def panel_ticks(ax, ticks, levels):
    """Repeat each visible native category in every panel after a change to the X limits."""
    from matplotlib.ticker import FixedLocator, FuncFormatter

    count = len(levels)

    lo, hi = ax.get_xlim()
    visible = [
        (x, ticks.get(x, ""))
        for x in ax.xaxis.get_majorticklocs()
        if min(lo, hi) <= x <= max(lo, hi)
    ]
    labels = {
        lo + ((x - lo) + i * (hi - lo)) / count: word for i in range(count) for x, word in visible
    }
    ax.xaxis.set_major_locator(FixedLocator(list(labels)))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: labels.get(x, "")))


def _strip_height(fontsize):
    # Line box measured in em at 6, 9, 12 and 16 points on the source page.
    return 1.53 * fontsize


def panel_strip(ax, levels, header):
    """Create the strip before instrumentation so its lettering and fill are editable."""
    from matplotlib.patches import Rectangle
    from matplotlib.transforms import Affine2D, ScaledTranslation, blended_transform_factory

    vertical = (
        Affine2D().scale(1 / 72) + ax.figure.dpi_scale_trans + ScaledTranslation(0, 1, ax.transAxes)
    )
    transform = blended_transform_factory(ax.transAxes, vertical)
    count = len(levels)
    height = _strip_height(header["fontsize"])
    pen = ax.spines["top"]
    band = Rectangle(
        (0, 0),
        1,
        height,
        transform=transform,
        clip_on=False,
        facecolor=header["fill"],
        edgecolor=pen.get_edgecolor(),
        linewidth=pen.get_linewidth(),
        zorder=2.6,
    )
    ax.add_artist(band)
    labels = []
    for i, name in enumerate(levels):
        labels.append(
            ax.text(
                (i + 0.5) / count,
                height / 2,
                header.get("label", name),
                transform=transform,
                ha="center",
                va="center",
                fontsize=header["fontsize"],
                fontfamily=header["fontfamily"],
                fontweight=header.get("weight", "normal"),
                fontstyle=header.get("style", "normal"),
                color=header["color"],
                parse_math=False,
            )
        )
    return band, labels


def sync_panel_strip(ax, strip, applied, edits):
    """All captions share one face. Retain each group's own content and position."""
    band, labels = strip
    by_gid = {label.get_gid(): label for label in labels}
    getters = {
        "fontsize": "fontsize",
        "fontfamily": "fontfamily",
        "color": "color",
        "style": "fontstyle",
        "weight": "fontweight",
    }
    # Take the last accepted edit per property, including when a second label
    # was edited in the same transaction. Never broadcast a stale identity.
    sources = {}
    for edit in edits:
        gid, prop = edit["gid"], edit["prop"]
        if gid in by_gid and prop in getters and (gid, prop) in applied:
            sources[getters[prop]] = by_gid[gid]
    values = {key: getattr(src, "get_" + key)() for key, src in sources.items()}
    height = _strip_height(values.get("fontsize", labels[0].get_fontsize()))
    band.set_height(height)
    pen = ax.spines["top"]
    if (band.get_gid(), "edgecolor") not in applied:
        band.set_edgecolor(pen.get_edgecolor())
    if (band.get_gid(), "linewidth") not in applied:
        band.set_linewidth(pen.get_linewidth())
    for label in labels:
        if values:
            label.set(**values)
        if (label.get_gid(), "pos_frac") not in applied:
            label.set_y(height / 2)


def category_slots(groups, count):
    """The first occurrence owns a palette index, including across disjoint runs."""
    slots = {}
    return [slots.setdefault(name, len(slots) % count) for name in groups]


def palette_targets(gid, primary, slots, count):
    if gid == primary:
        return range(count)
    prefix = primary + ".bar_"
    if (
        gid.startswith(prefix)
        and (row := gid[len(prefix) :]).isascii()
        and row.isdecimal()
        and int(row) < len(slots)
    ):
        return (slots[int(row)],)
    return ()


def grouped_category_positions(seats, groups, gap):
    """Compress each run of observations about its category range, retaining duplicate seats."""
    positions = []
    for _, run in groupby(zip(groups, seats, strict=True), key=lambda pair: pair[0]):
        values = [seat for _, seat in run]
        middle = (min(values) + max(values)) / 2
        positions.extend(middle + (v - middle) * (1 - gap) for v in values)
    return positions


def grouped_rows(groups, gap):
    """One numbered row per observation, compressed around each consecutive run's centre."""
    first = 1
    positions, headers, between = [], {}, []
    for label, members in groupby(groups):
        count = sum(1 for _ in members)
        centre = first + (count - 1) / 2
        headers[first - 0.5] = (centre, label)
        for row in range(first, first + count):
            y = centre + (row - centre) * (1 - gap)
            positions.append(y)
            if row > first:
                between.append(y - (1 - gap) / 2)
        first += count
    headers[first - 0.5] = (first - 0.5, "")
    return positions, headers, between


def blank_row_tick_ink(ax):
    """A table of category rows rules its own rows, so no tick arm is inked.

    The tick switch and the saved tick settings stay as they are. A switch
    turned on again must draw what a reopened copy draws, or saving fails.
    """
    for tick in (*ax.yaxis.get_major_ticks(), *ax.yaxis.get_minor_ticks()):
        tick.tick1line.set_alpha(0)


def place_row_headers(ax, table):
    """Label the middle of each run. Its major grid and table rule stay on the boundary."""
    from matplotlib.textpath import TextToPath
    from matplotlib.ticker import FixedLocator
    from matplotlib.transforms import Affine2D, ScaledTranslation

    axis = ax.yaxis
    locator = axis.get_major_locator()
    if not isinstance(locator, FixedLocator) or list(locator.locs) != list(table):
        return
    ticks = axis.get_major_ticks(len(table))
    measure = TextToPath()
    widths = {}
    padding = 1.0
    for tick, (_, word) in zip(ticks, table.values(), strict=True):
        props = tick.label1.get_fontproperties()
        key = (word, props)
        if key not in widths:
            widths[key] = measure.get_text_width_height_descent(word, props, False)[0]
    gutter = max(widths.values(), default=0) + 2 * padding
    offset = ScaledTranslation(-padding / 72, 0, ax.figure.dpi_scale_trans)
    boundaries = list(table)
    for row, (tick, (start, (centre, word))) in enumerate(zip(ticks, table.items(), strict=True)):
        label = tick.label1
        label.set_transform(
            Affine2D().translate(0, centre - start) + ax.get_yaxis_transform() + offset
        )
        if not word:
            continue
        edges = [start]
        if row == len(table) - 2:
            edges.append(boundaries[-1])
        # Header separators are independent of the tick arm. The stored length
        # displayed by the inspector remains available for native writeback.
        label.set_bbox(
            dict(
                boxstyle=_row_rules(ax, label, edges, gutter),
                facecolor="none",
                edgecolor=ax.spines["left"].get_edgecolor(),
                linewidth=ax.spines["left"].get_linewidth(),
            )
        )


def _row_rules(ax, label, edges, width):
    from matplotlib.path import Path

    def outline(x0, y0, text_width, text_height, mutation_size):
        left = ax.bbox.x0
        gutter = width * ax.figure.dpi / 72
        points = []
        for bound in edges:
            y = ax.transData.transform((0, bound))[1]
            points.extend(((left - gutter, y), (left, y)))
        patch = label.get_bbox_patch()
        return Path(
            patch.get_transform().inverted().transform(points),
            [Path.MOVETO, Path.LINETO] * len(edges),
        )

    return outline


def regular_xy_positions(xs, ys):
    """Each axis has uniform spacing; unoccupied grid cells are permitted."""
    if len(xs) != len(ys) or not xs:
        return False
    levels = [sorted(set(c)) for c in (xs, ys)]
    return len(set(zip(xs, ys))) == len(xs) and all(
        all(math.isclose(b - a, col[1] - col[0], rel_tol=1e-9) for a, b in zip(col, col[1:]))
        for col in levels
    )


def xy_spacings(xs, ys):
    def step(column):
        levels = sorted(set(column))
        return min((b - a for a, b in zip(levels, levels[1:])), default=math.inf)

    return step(xs), step(ys)


def footprint_pitch(steps, xlim, ylim, lengths):
    """Square footprint in the normalized XY plane, expressed in X data units."""
    dx, dy = (abs(b - a) for a, b in (xlim, ylim))
    pitch = min(steps[0] * lengths[0] / dx, steps[1] * lengths[1] / dy)
    return dx / lengths[0] * (pitch if math.isfinite(pitch) else 1)


def indexed_plane_spacings(xs, depth_step):
    """A repeated X collapses the square footprint even for nonadjacent worksheet rows."""
    return minimum_row_step(sorted(xs)), depth_step


def minimum_row_step(positions):
    """Smallest step between successive source rows, including coincident positions."""
    return min((abs(b - a) for a, b in zip(positions, positions[1:])), default=1.0)


def mean_x_interval(xs):
    """Mean interval between sorted positions, including repeated samples."""
    if len(xs) < 2:
        return 0.0
    low, high = min(xs), max(xs)
    intervals = len(xs) - 1
    span = high - low
    return span / intervals if math.isfinite(span) else high / intervals - low / intervals


def interval_digits(step):
    """Decimal places shared by source and live component tick labels."""
    return len(f"{step:.9f}".partition(".")[2].rstrip("0"))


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


def anchored_segments(columns, members, height, normalize):
    """Return each segment's bottom and height as fractions of the axes height."""
    sizes = [columns[key] for key in members]
    # Normalize percent stacks independently, even if another row is many
    # orders of magnitude larger. Scaling before summation avoids overflow.
    common = max(map(max, sizes)) or 1
    scaled_rows = []
    for row in zip(*sizes, strict=True):
        scale = (max(row) or 1) if normalize else common
        scaled_rows.append([v / scale for v in row])
    totals = [math.fsum(row) for row in scaled_rows]
    maximum = max(totals) or 1
    segments = {key: ([], []) for key in members}
    for row, total in zip(scaled_rows, totals, strict=True):
        divisor = (total or 1) if normalize else maximum
        bottom = -height * (total / divisor) / 2
        for key, value in zip(members, row, strict=True):
            size = height * (value / divisor)
            starts, heights = segments[key]
            starts.append(bottom)
            heights.append(size)
            bottom += size
    return segments


def position_anchored_bars(ax, patches, xs, ys):
    from matplotlib.transforms import AffineDeltaTransform, ScaledTranslation

    # The column's size follows the layer frame; its centre follows the data point,
    # including after the shared inspector changes limits or reverses either axis.
    frame_size = AffineDeltaTransform(ax.transAxes)
    for patch, x, y in zip(patches, xs, ys, strict=True):
        patch.set_transform(frame_size + ScaledTranslation(x, y, ax.transData))


def indexed_clusters(series, configs=None):
    clusters = {}
    for item in series:
        if "indexed_stack" in item:
            axis = item["axes"]
            host = configs[axis].get("right_y_of", axis) if configs else axis
            groups = clusters.setdefault(host, {})
            groups.setdefault(item["indexed_stack"]["group"], []).append(item)
    return clusters


def _left_offset(slot, count, width):
    return (slot - count / 2) * width


def stack_baselines(stack, columns, rows):
    positive, negative = [0.0] * rows, [0.0] * rows
    for series in stack:
        bottom = []
        for row, value in enumerate(columns[series["y"]]):
            if value == "":
                bottom.append(positive[row])
                continue
            totals = negative if value < 0 else positive
            bottom.append(totals[row])
            totals[row] += value
            if not math.isfinite(totals[row]):
                raise ValueError("Stacked column height exceeds the coordinate range")
        yield series, bottom


def indexed_positions(clusters, columns, axes, category_positions=None):
    """Return each stack's centres, signed baselines and width in data coordinates."""
    positions = {}
    for axis, groups in clusters.items():
        first = next(iter(groups.values()))[0]
        labels = columns[first["x"]]
        rows = (category_positions or {}).get(axis)
        if rows is None:
            rows = range(1, len(labels) + 1)
            if "x_mode" not in first["indexed_stack"]:
                set_row_tick_labels(axes[axis].xaxis, labels)
        interval = mean_x_interval(labels) if first["indexed_stack"].get("x_mode") == "data" else 1
        width = first["indexed_stack"]["span"] / len(groups) * interval
        for slot, stack in enumerate(groups.values()):
            shift = _left_offset(slot, len(groups), width) + width / 2
            centres = {}
            for series, bottom in stack_baselines(stack, columns, len(labels)):
                mode = series["indexed_stack"].get("x_mode")
                if mode not in centres:
                    values = labels if mode == "data" else rows
                    centres[mode] = [value + shift for value in values]
                positions[series["id"]] = (centres[mode], bottom, width)
    return positions


def apply_cluster_widths(
    clusters, ownership, state, owners, edits, positions, *, collapse_hidden_columns, source_visible
):
    """A width edit on an indexed stack reflows the adjacent stacks on that axis."""
    axes_of = {
        "series:" + item["id"]: axis
        for axis, groups in clusters.items()
        for stack in groups.values()
        for item in stack
    }
    widths = {}
    for edit in edits:
        role = owners.get(edit["gid"])
        if edit["prop"] != "bar_width" or role not in axes_of:
            continue
        target = state.resolve(edit["gid"])
        if (edit["gid"], "bar_width") in state.applied and getattr(
            target, "container", None
        ) is ownership[role]:
            widths[axes_of[role]] = edit

    effective = []
    width_fields = {}
    for axis, groups in clusters.items():
        edit = widths.get(axis)
        visible = []
        if axis in collapse_hidden_columns:
            # Only side-by-side groups redistribute their common span. Stacks
            # keep their signed baselines and slots even for an empty stack.
            visible = [
                key
                for key, stack in groups.items()
                if any(source_visible(ownership["series:" + s["id"]]) for s in stack)
            ]
        slots = {key: i for i, key in enumerate(visible or groups)}
        scale = len(groups) / len(slots)
        head = next(iter(groups.values()))[0]
        old_width = positions[head["id"]][2]
        max_width = old_width / head["indexed_stack"]["span"]
        if axis in collapse_hidden_columns:
            for stack in groups.values():
                for item in stack:
                    width_fields["series:" + item["id"]] = scale, max_width
        if not edit and scale == 1:
            continue
        # Store edits in data units per authored slot. Only the presentation
        # expands, so removing a visibility override cannot invalidate a width
        # or change the authored span when the page is saved and reopened.
        width = old_width
        if edit:
            width = edit["value"]
            if type(width) not in (int, float) or not 0 < width <= max_width:
                raise ValueError("Indexed column stacks must fit inside their X interval")
            if steps := head["indexed_stack"].get("span_steps"):
                ticks = max(1, round(width / max_width * steps))
                width = ticks / steps * max_width
                effective.append(with_patch_value(edit, width))
        width *= scale
        for slot, (key, stack) in enumerate(groups.items()):
            shift = (slot - (len(groups) - 1) / 2) * (width - old_width)
            if scale != 1:
                before = (slot - (len(groups) - 1) / 2) * old_width
                after = (slots.get(key, 0) - (len(slots) - 1) / 2) * width
                shift = after - before
            for item in stack:
                container = ownership["series:" + item["id"]]
                old = positions[item["id"]][0]
                for centre, patch in zip(old, container.patches, strict=True):
                    patch.set_x((centre + shift) - width / 2)
                    patch.set_width(width)
                if container.errorbar is not None:
                    from matplotlib.transforms import Affine2D

                    for member in container.errorbar.get_children():
                        member.set_transform(
                            Affine2D().translate(shift, 0) + member.get_transform()
                        )
    return effective, width_fields


def tinted_rgb(rgb, tint, *, toward=255):
    return tuple(
        ((round(channel * 255) * (100 - tint) + toward * tint) // 100) / 255 for channel in rgb[:3]
    )


def apply_axis_inks(links, applied=()):
    """Inherit a curve pen or shade a column fill without copying its opacity."""
    for ax, target, source, shade in links:
        gid = ax.get_gid()
        if target == "ylabel":
            if (f"{gid}.ylabel", "color") not in applied:
                ax.yaxis.label.set_color(source.get_color())
        elif (gid, "spine_color") not in applied and (gid, f"spine_{target}_color") not in applied:
            color = (
                source.get_color()
                if shade is None
                else tinted_rgb(source.patches[0].get_facecolor(), shade, toward=0)
            )
            ax.spines[target].set_edgecolor(color)


def apply_fill(bar, style, explicit=False):
    """Resolve an outline-derived pigment independently of the face's opacity."""
    face = bar.get_facecolor()
    if len(face) == 4 and face[3] == 0:
        return  # "No fill" has no pigment for the source opacity to restore.
    if "face_tint" in style and not explicit:
        ink = bar.get_edgecolor()
        if len(ink) == 4 and ink[3] == 0:
            # Removing the outline must not repaint the face from transparent black.
            from matplotlib.colors import to_rgb

            ink = to_rgb(style["edgecolor"])
        face = tinted_rgb(ink, style["face_tint"])
    bar.set_facecolor((*face[:3], style.get("fill_opacity", face[3] if len(face) == 4 else 1)))


def bar_tops(bars, anchor):
    points = [(bar.get_x() + bar.get_width() / 2, bar.get_y() + bar.get_height()) for bar in bars]
    if anchor.get("order") == "x":
        points.sort(key=lambda point: point[0])
    return zip(*points, strict=True)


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


def follow_series_anchors(anchors, ownership, explicit_colors, placed=frozenset()):
    """Follow the rendered parent after edits to symbol size, colour or column positions.

    ``placed``: series whose points the user positioned one by one; their geometry stays."""
    from matplotlib.container import ErrorbarContainer

    for series, anchor in anchors.items():
        symbol = None
        profiles = ()
        ink = None
        if "symbol" in anchor:
            symbol = ownership["series:" + anchor["symbol"]][0]
            xs, ys = symbol.get_data()
            profiles = anchor.get("markers", ())
            if anchor.get("color") == "edge":
                ink = symbol.get_markeredgecolor()
        else:
            bars = ownership["series:" + anchor["series"]].patches
            xs, ys = bar_tops(bars, anchor)
            if "marker_edge" in anchor:
                symbol = ownership["series:" + anchor["marker_edge"]][0]
                owner = anchors[anchor["marker_edge"]]
                profiles = owner.get("stem_profiles", owner.get("markers", ()))
            if anchor.get("color") == "edge":
                ink = bars[0].get_edgecolor()
        role = "series:" + series
        artists = ownership[role]
        if not isinstance(artists, ErrorbarContainer):
            if role not in placed:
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
            if symbol is not None:
                segments = _marker_edge(
                    strokes, segments, list(zip(xs, ys, strict=True)), symbol, profiles
                )
            else:
                segments = [seg for seg in segments if seg[0, 1] != seg[-1, 1]]
            strokes.set_segments(segments)


def _place_radial_label(label, note, bar, applied):
    from matplotlib.transforms import ScaledTranslation

    gid = label.get_gid()
    ax = bar.axes
    theta = bar.get_x() + bar.get_width() / 2
    outer = "end_label_column" in note["bar_value"]
    rotation = theta if outer else theta - math.pi / 2
    flip = math.cos(rotation) < 0
    if flip:
        rotation += math.pi
    # Native text uses a radial baseline outside the tip for the category,
    # and a centred tangent inside the tip for the numeric value.
    size = label.get_fontsize()
    distance = note["x"] - (0 if outer else 0.565 * size)
    tangent = note["y"]
    dx = distance * math.cos(theta) - tangent * math.sin(theta)
    dy = distance * math.sin(theta) + tangent * math.cos(theta)
    if not any((gid, prop) in applied for prop in ("pos_frac", "pos_data")):
        label.set_position((theta, bar.get_y() + bar.get_height()))
        label.set_transform(
            ax.transData
            + ScaledTranslation(
                (dx + 0.35 * size * math.sin(rotation)) / 72,
                (dy - 0.35 * size * math.cos(rotation)) / 72,
                ax.figure.dpi_scale_trans,
            )
        )
    if (gid, "rotation") not in applied:
        label.set_rotation(round(math.degrees(rotation), 1))
    label.set_rotation_mode("anchor")
    if (gid, "ha") not in applied:
        label.set_ha(("right" if flip else "left") if outer else "center")
    if (gid, "va") not in applied:
        label.set_va("baseline")


def position_value_label(label, note, bar, applied):
    """Place a worksheet value just inside the baseline, including reversed horizontal axes."""
    from matplotlib.transforms import ScaledTranslation

    gid = label.get_gid()
    ax = bar.axes
    value = note["bar_value"]
    if ax.name == "polar":
        _place_radial_label(label, note, bar, applied)
        return
    positive = (bar.get_width() >= 0) != ax.xaxis_inverted()
    pad_sign = 1 if positive else -1
    if unit := value.get("page_unit_pt"):
        # Native endpoint labels choose a side after projecting onto the page grid.
        # A bar spanning zero page units retains its axis alignment and a rightward pad.
        starts = (bar.get_x(), bar.get_x() + bar.get_width())
        scale = 72 / (ax.figure.dpi * unit)
        start, end = (ax.transData.transform((x, 0))[0] * scale for x in starts)
        if math.isfinite(start) and math.isfinite(end) and round(start) == round(end):
            positive = not ax.xaxis_inverted()
            pad_sign = 1
    if not any((gid, prop) in applied for prop in ("pos_frac", "pos_data")):
        x = bar.get_x()
        if "x_max_factor" in value:
            x = max(ax.get_xlim()) * value["x_max_factor"]
        elif "end_label_column" in value or value.get("at_end"):
            x += bar.get_width()
        label.set_position((x, bar.get_y() + bar.get_height() / 2))
        label.set_transform(
            ax.transData
            + ScaledTranslation(
                pad_sign * note["x"] / 72, note["y"] / 72, ax.figure.dpi_scale_trans
            )
        )
    if (gid, "ha") not in applied:
        label.set_ha("left" if positive else "right")
    if (
        note["bar_value"].get("at_end")
        and note["color"] == "auto"
        and (gid, "color") not in applied
    ):
        label.set_color(bar.get_facecolor())
    elif (
        "x_max_factor" not in note["bar_value"]
        and note["color"] == "auto"
        and (gid, "color") not in applied
    ):
        r, g, b, _ = bar.get_facecolor()
        label.set_color("black" if 0.299 * r + 0.587 * g + 0.114 * b >= 0.5 else "white")
