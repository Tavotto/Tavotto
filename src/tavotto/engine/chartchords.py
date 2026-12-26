"""Angular layout of paired, independently weighted chord endpoints."""

import math
from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Sector:
    name: str
    start: float
    end: float
    total: float


@dataclass(frozen=True)
class Ribbon:
    color_row: int
    first: tuple[float, float]
    second: tuple[float, float]


def layout(sources, targets, weights, start, gap):
    """Place each node's ports in decreasing width, clockwise in radians.

    The first directed row owns a pair's colour. Each directed row owns
    the width at its source. A diagonal entry carries no visible link.
    """
    names = list(dict.fromkeys(sources))
    ranks = {name: i for i, name in enumerate(names)}
    if len(names) < 2 or len(names) > 128 or set(targets) != ranks.keys():
        raise ValueError("Unresolved chord node categories")
    endpoints = defaultdict(dict)
    pairs = {}
    for row, (a, b, weight) in enumerate(zip(sources, targets, weights, strict=True)):
        if not math.isfinite(weight) or weight < 0 or b in endpoints[a]:
            raise ValueError("Invalid or duplicate chord weight")
        endpoints[a][b] = weight
        if a != b:
            key = (a, b) if ranks[a] < ranks[b] else (b, a)
            pairs.setdefault(key, row)
    if any(a not in endpoints[b] or b not in endpoints[a] for a, b in pairs):
        raise ValueError("Unpaired chord endpoints")
    angles = math.tau - gap * len(names)
    totals = [math.fsum(w for b, w in endpoints[a].items() if b != a) for a in names]
    if not 0 < angles <= math.tau or not all(t > 0 for t in totals):
        raise ValueError("Empty chord sector or insufficient angular space")
    total_weight = math.fsum(totals)
    ports = {}
    cursor = start
    sectors = []
    for a, total in zip(names, totals, strict=True):
        begin = cursor
        for b, weight in sorted(endpoints[a].items(), key=lambda item: -item[1]):
            if b == a:
                continue
            end = cursor + angles * (weight / total_weight)
            ports[a, b] = (cursor, end)
            cursor = end
        sectors.append(Sector(a, begin, cursor, total))
        cursor += gap

    def paint_order(key):
        a, b = key
        return ranks[a], -max(endpoints[a][b], endpoints[b][a]), ranks[b]

    ribbons = []
    for a, b in sorted(pairs, key=paint_order):
        ab, ba = endpoints[a][b], endpoints[b][a]
        first, second = ports[a, b], ports[b, a]
        if ab < ba:
            first, second = second, first
        ribbons.append(Ribbon(pairs[a, b], first, second))
    return sectors, ribbons


def tick_interval(sectors, requested):
    total = math.fsum(sector.total for sector in sectors)
    if requested >= total / 40:
        return requested
    # Keep dense scales legible on the shared canvas. Origin can choose a
    # different interval for an unbalanced matrix; the importer reports axis_format.
    wanted = total / 30
    magnitude = max(math.ulp(0.0), 10.0 ** math.floor(math.log10(wanted)))
    return next(step * magnitude for step in (1, 2, 5, 10) if step * magnitude >= wanted)


def add(ax, series, columns, render_scale, palette, norm):
    from matplotlib.patches import PathPatch, Wedge
    from matplotlib.path import Path
    from matplotlib.transforms import ScaledTranslation

    from . import chartlooks
    from .chartsectors import inscribed_circle

    spec = series["chord"]
    sectors, ribbons = layout(
        columns[series["x"]],
        columns[series["y"]],
        columns[spec["weight"]],
        math.radians(spec["start_angle"]),
        math.radians(spec["gap_angle"]),
    )
    transform = inscribed_circle(ax.bbox)
    ax.set_axis_off()
    artists = []
    radius = spec["radius"]
    inner = radius * (1 - spec["thickness"])

    def point(angle, r):
        return math.sin(angle) * r, math.cos(angle) * r

    def arc(start, end):
        # Path.arc traverses counterclockwise. Reflect its unit circle to
        # follow our clockwise angle measured from the top of the page.
        if end == start:
            return [], []
        path = Path.arc(math.degrees(start), math.degrees(end))
        return [(y * inner, x * inner) for x, y in path.vertices[1:]], list(path.codes[1:])

    # The common inspector numbers patches in insertion order. Keep that order
    # tied to worksheet rows, independently of which ribbons paint on top.
    paint_order = {r.color_row: i / len(ribbons) for i, r in enumerate(ribbons)}
    for ribbon in sorted(ribbons, key=lambda r: r.color_row):
        a, b = ribbon.first, ribbon.second
        vertices = [point(a[1], inner)]
        codes = [Path.MOVETO]
        for lo, hi in (b, a):
            vertices.extend([(0, 0), point(lo, inner)])
            codes.extend([Path.CURVE3, Path.CURVE3])
            points, commands = arc(lo, hi)
            vertices.extend(points)
            codes.extend(commands)
        vertices.append(vertices[0])
        codes.append(Path.CLOSEPOLY)
        ink = palette(norm(columns[spec["color_column"]][ribbon.color_row]))
        patch = PathPatch(
            Path(vertices, codes),
            visible=a[0] != a[1] or b[0] != b[1],
            zorder=1 + paint_order[ribbon.color_row],
            transform=transform,
            clip_on=False,
            facecolor=(*ink[:3], ink[3] * spec["link_alpha"]),
            edgecolor=ink,
            linewidth=spec["edgewidth"] / render_scale,
        )
        ax.add_patch(patch)
        artists.append(patch)

    def caption(text, theta, size, offset):
        sin, cos = point(theta, 1)
        # Baselines flip on the lower half to keep tangential labels upright.
        offset += 0.7 * size if cos < 0 else 0
        dx, dy = point(theta, offset / (72 * render_scale))
        shifted = transform + ScaledTranslation(dx, dy, ax.figure.dpi_scale_trans)
        angle = -math.degrees(theta) + (180 if cos < 0 else 0)
        artists.append(
            ax.text(
                radius * sin,
                radius * cos,
                text,
                transform=shifted,
                clip_on=False,
                fontsize=size / render_scale,
                fontfamily=spec["fontfamily"],
                ha="center",
                va="baseline",
                rotation_mode="anchor",
                rotation=angle,
            )
        )

    step = tick_interval(sectors, spec["tick_step"])
    ticksize = spec["tick_fontsize"]
    # Distances outward from the ring, measured on Origin 2027 with ticks of 8,
    # 12, 18 and 24 pt and names of 16, 28 and 32 pt. The ticks stand a fixed
    # gap off the ring; a name stands beyond the line the ticks take.
    if chartlooks.applies("chord_labels"):
        near = 4.8 + 0.47 * ticksize
        far = 4.8 + 1.58 * ticksize + 0.14 * spec["label_fontsize"]
    else:
        near = 0.74 * ticksize
        far = 0.74 * ticksize + 0.72 * spec["label_fontsize"]
    for i, sector in enumerate(sectors):
        wedge = Wedge(
            (0, 0),
            radius,
            90 - math.degrees(sector.end),
            90 - math.degrees(sector.start),
            width=radius - inner,
            zorder=2,
            transform=transform,
            clip_on=False,
            facecolor=spec["colors"][i % len(spec["colors"])],
            alpha=spec["node_alpha"],
            edgecolor="none",
            label=sector.name,
        )
        ax.add_patch(wedge)
        artists.append(wedge)
        total_label = f"{sector.total:.3g}"
        caption(total_label, sector.end, ticksize, near)
        caption(
            sector.name,
            (sector.start + sector.end) / 2,
            spec["label_fontsize"],
            far,
        )
    # Numeric labels follow the node labels. Number their slots by (tick, node)
    # so a changed total cannot move an existing edit to another named node.
    for n in range(1, math.ceil(max(s.total for s in sectors) / step)):
        value = n * step
        for sector in sectors:
            angle = sector.start
            label = ""
            # The sector total replaces a regular tick in the last fifth of a step.
            if (sector.total - value) / step > 0.2:
                angle += (sector.end - sector.start) * (value / sector.total)
                label = f"{value:g}"
            caption(label, angle, ticksize, near)
    return artists
