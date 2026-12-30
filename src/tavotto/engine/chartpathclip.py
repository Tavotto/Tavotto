"""Page clipping for chart-document strokes and markers."""

from __future__ import annotations

import numpy as np


def dash_entry(renderer, first, last, offset):
    """Return a new start and dash offset (points) if the raster page clips the lead-in."""
    delta = last - first
    at = 0.0
    for origin, step, limit in zip(first, delta, (renderer.width, renderer.height)):
        if step:
            at = max(at, min(-origin / step, (limit - origin) / step))
    if 0 < at < 1:
        return first + at * delta, offset + at * np.hypot(*delta) / renderer.points_to_pixels(1)
    return None
