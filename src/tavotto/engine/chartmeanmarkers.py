"""Draw worksheet means as ordinary editable markers with a shared symbol style."""

import statistics

from matplotlib.colors import to_hex
from matplotlib.markers import MarkerStyle
from matplotlib.transforms import Affine2D

from .chartmodel import digest_of


def _edge_color(band):
    colors = band.get_edgecolor()
    return to_hex(colors[0], keep_alpha=colors[0][3] != 1) if len(colors) else "none"


def _outline(marker):
    # Size measures the outside of a closed mark. Matplotlib strokes its path
    # on both sides, so inset the path without changing its inspector size.
    size = marker.get_markersize()
    fraction = max(0, 1 - marker.get_markeredgewidth() / size) if size else 0
    marker.set_marker(MarkerStyle(marker.get_marker(), transform=Affine2D().scale(fraction)))


def draw(axes, spec, columns, ownership, scale):
    group = []
    for sample in spec["samples"]:
        values = columns[sample["column"]]
        cache = sample.get("cache")
        y = (
            cache["value"]
            if cache and digest_of(values) == cache["digest"]
            else statistics.mean(values)
        )
        band = ownership["series:" + sample["edge_series"]][0]
        edge = spec["markeredgecolor"]
        auto = edge == "auto"
        size = spec["markersize"] / scale
        (marker,) = axes.plot(
            [sample["x"]],
            [y],
            marker=spec["marker"],
            visible=spec["visible"],
            markersize=size,
            linestyle="none",
            color="black",
            markeredgecolor=_edge_color(band) if auto else edge,
            markerfacecolor=spec["markerfacecolor"],
            markeredgewidth=(
                size * spec["edge_width_ratio"]
                if "edge_width_ratio" in spec
                else spec["markeredgewidth"] / scale
            ),
            label="_nolegend_",
            zorder=1.9,
        )
        marker.set_linewidth(marker.get_markeredgewidth())
        _outline(marker)
        group.append((marker, band if auto else None))
    return group


def sync(groups, state, edits):
    for group, ratio in groups:
        markers = {line.get_gid(): line for line, _ in group}
        changed = {}
        for edit in edits:
            gid, prop = edit["gid"], edit["prop"]
            if prop not in (
                "visible",
                "markersize",
                "markerfacecolor",
                "markeredgecolor",
                "marker",
                "linewidth",
            ):
                continue
            if (gid, prop) in state.applied and (line := markers.get(gid)) is not None:
                changed[prop] = getattr(line, "get_" + prop)()
        for line, band in group:
            for prop, value in changed.items():
                getattr(line, "set_" + prop)(value)
            if band is not None and "markeredgecolor" not in changed:
                line.set_markeredgecolor(_edge_color(band))
            if "linewidth" in changed:
                line.set_markeredgewidth(changed["linewidth"])
            elif ratio is not None and "markersize" in changed:
                line.set_markeredgewidth(changed["markersize"] * ratio)
                line.set_linewidth(line.get_markeredgewidth())
            if changed.keys() & {"marker", "markersize", "linewidth"}:
                _outline(line)
