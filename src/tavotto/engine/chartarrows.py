"""A line's data endpoints stay fixed while its arrowheads use physical units."""

from __future__ import annotations

from math import hypot


def vertices(first, last, heads, *, scale=1, y_down=False):
    """Both devices draw the first wing, tip and second wing in that order."""
    width, length = heads["head_pt"]
    for side, tip, other in (("first", first, last), ("last", last, first)):
        if heads["ends"] not in (side, "both"):
            continue
        dx, dy = other[0] - tip[0], other[1] - tip[1]
        distance = hypot(dx, dy)
        # The zero vector has angle zero in grid, so its two wings point right.
        ux, uy = (dx / distance, dy / distance) if distance else (1, 0)
        x, y = tip[0] + scale * ux * length, tip[1] + scale * uy * length
        half = scale * width / 2 * (-1 if y_down else 1)
        yield (x - half * uy, y + half * ux), tuple(tip), (x + half * uy, y - half * ux)


def attach(line, heads, render_scale):
    """Use the same paths for the native drawing, object bounds and picking."""
    from matplotlib.colors import to_rgba
    from matplotlib.lines import segment_hits
    from matplotlib.path import Path
    from matplotlib.patheffects import Normal
    from matplotlib.transforms import Bbox, IdentityTransform

    closed = heads["type"] == "closed"
    effects = line.get_path_effects() or [Normal()]
    contains_line = line.contains

    def paths(renderer, points):
        scale = renderer.points_to_pixels(1) / render_scale
        for v in vertices(*points, heads, scale=scale):
            yield Path([*v, v[0]], closed=True) if closed else Path(v)

    def projected():
        return line.get_transform().transform_path(line.get_path())

    def display_heads():
        """Export the same wings for path-based picking, retaining open and hollow heads."""
        scale = line.get_figure().dpi / (72 * render_scale)
        parts = [
            (Path(v).vertices, closed) for v in vertices(*projected().vertices, heads, scale=scale)
        ]
        painted = closed and heads.get("fill") != "none" and line.get_alpha() != 0
        return parts, painted

    def extent(renderer=None):
        renderer = renderer or line.get_figure()._get_renderer()
        shaft = projected()
        boxes = [shaft.get_extents(), *(p.get_extents() for p in paths(renderer, shaft.vertices))]
        return Bbox.union(boxes).padded(renderer.points_to_pixels(line.get_linewidth()) / 2)

    def contains(event):
        if not line.get_visible():
            return False, {}
        hit, details = contains_line(event)
        if hit:
            return hit, details
        renderer = line.get_figure()._get_renderer()
        pad = renderer.points_to_pixels(line.get_pickradius() + line.get_linewidth() / 2)
        for path in paths(renderer, projected().vertices):
            x, y = path.vertices.T
            if len(segment_hits(event.x, event.y, x, y, pad)) or (
                closed and heads.get("fill") != "none" and path.contains_point((event.x, event.y))
            ):
                return True, {"ind": [0, 1]}
        return False, details

    class WithHeads(Normal):
        def draw_path(self, renderer, gc, tpath, affine, rgbFace=None):
            # Separate coats matter where a translucent head meets its shaft.
            for effect in effects:
                effect.draw_path(renderer, gc, tpath, affine, rgbFace)
            face = None
            if closed and heads.get("fill") != "none":
                face = to_rgba(heads.get("fill", line.get_color()), line.get_alpha())
            for path in paths(renderer, affine.transform(tpath.vertices)):
                for effect in effects:
                    effect.draw_path(renderer, gc, path, IdentityTransform(), face)

    line._tavotto_segment_heads = display_heads
    line.set_path_effects([WithHeads()])
    line.get_window_extent = extent
    line.contains = contains
