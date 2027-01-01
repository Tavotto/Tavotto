"""Drawing refinements that change the ink of a chart but not its model.

A saved panel must replay byte for byte before it opens, so a refinement would
lock out every panel saved before it. The worker reports the refinements it
applied; archive verification then asks for the drawing without them.

Add a name at the end of ``ORDER`` and draw the refinement only if ``applies``.
Never reorder or remove a name: an archive lacks every refinement that came
after it was saved, and that is how its own drawing is found.
"""

from __future__ import annotations

import contextlib

ORDER = (
    "legend_fill",
    "cell_seams",
    "bar_legend_group",
    "rotated_layers",
    "waterfall_planes",
    "grid_below",
    "interval_rows",
    "volume_seams",
    "box_ink",
    "bar_ramp",
    "bare_floor",
    "script_xheight",
    "chord_labels",
    "open_grid_ends",
    "title_perspective",
    "edge_tick_room",
    "diagonal_ticks",
    "band_whiteout",
    "symbols_over_lines",
    "unedged_floor",
    "unmarked_arms",
    "upright_right_title",
    "grid_on_top_alone",
    "scale_seams",
    "image_key_drop",
    "strip_seams",
    "scale_end_seams",
    "area_key_pen",
    "blank_category_ends",
    "front_rules",
    "region_key_hairline",
    "open_category_rows",
    "outline_over_frame",
    "waterfall_back_wall",
    "whole_hatch_strokes",
    "key_hatch_pitch",
)

_applied: set[str] = set()
_skipped: frozenset[str] = frozenset()


def applies(name: str) -> bool:
    """Ask at the point where the refinement would change the drawing."""
    if name not in ORDER:
        raise ValueError(f"unknown drawing refinement {name!r}")
    if name in _skipped:
        return False
    _applied.add(name)
    return True


@contextlib.contextmanager
def without(names=()):
    """Draw once without these refinements; yields the set of those applied."""
    global _applied, _skipped
    if (
        not isinstance(names, (list, tuple))
        or not all(isinstance(name, str) for name in names)
        or not set(names) <= set(ORDER)
    ):
        raise ValueError("unknown drawing refinement")
    previous = _applied, _skipped
    _applied, _skipped = set(), frozenset(names)
    try:
        yield _applied
    finally:
        _applied, _skipped = previous


def former(applied) -> list[list[str]]:
    """What to leave out for each earlier version, most recent version first."""
    used = [name for name in ORDER if name in applied]
    return [used[i:] for i in reversed(range(len(used)))]


# Row metrics of the colour key of a radial bubble plot, in font sizes, measured on
# Origin 2027 (Arial). They live here because the packaged chart process draws with
# them and ships without the project readers.
BUBBLE_KEY_PADDING = [0.235, 0.174, 0, 0]
# The line the text itself takes in one row.
BUBBLE_TEXT_LINE = 0.957
