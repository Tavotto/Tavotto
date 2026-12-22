"""Reconstruct the reader settings of an archived Origin chart.

These are internal import options, never project or request fields. A fresh
import uses the defaults of ReadOptions. Original bytes are always
re-read and checked against the complete binding before writing a copy.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import asdict, dataclass, replace

from . import (
    originlayers,
)


@dataclass(frozen=True, kw_only=True)
class _Standalone:
    """Older readers applied these settings only to a standalone layer."""

    hidden_grids: bool = True
    legacy_captions: bool = False
    legacy_text: bool = False
    omit_hidden_titles: Collection[str] = ()
    saved_note_positions: dict[str, tuple[float, float]] | None = None
    decimal_axes: dict | None = None
    log_tick_axes: dict | None = None
    native_tick_marks: bool = True
    native_tick_styles: bool = True
    native_band_opacity: bool = True
    native_plot_order: bool = True
    native_symbols: bool = True
    native_frame: bool = True


@dataclass(frozen=True, kw_only=True)
class ReadOptions(_Standalone):
    """Settings that follow the source into each layer of a composite page."""

    native_plot_opacity: bool = True
    native_numeric_scales: bool = True
    native_axis_breaks: bool = True
    native_cartesian_scale: bool = True
    native_column_widths: bool = True
    native_row_positions: bool = True
    saved_column_pens: dict[str, tuple[bool, bool]] | None = None
    native_title_spacing: bool = True
    native_top_title_spacing: bool = True
    native_cartesian_captions: bool = True
    native_worksheet_titles: bool = True
    native_title_alignment: bool = True
    native_edge_lengths: bool = True
    native_mean_lines: bool = True
    native_identity_line: bool = True
    native_power_guides: bool = True
    native_panel_layout: bool = True
    native_group_pens: bool = True
    archived_scatter_defaults: bool = False
    native_column_bodies: bool = True
    native_far_axes: bool = True
    native_axis_lines: bool = True
    native_calendar: bool = True
    native_y_stack: bool = True
    native_worksheet_legends: bool = True
    native_ylabel_layout: bool = True
    native_curve_gaps: bool = True
    native_drawing_polygons: bool = True
    native_drawing_outlines: bool = True
    saved_segments: dict[str, int] | None = None
    saved_sample_notes: Collection[str] = ()
    legacy_caption_mode: str | None = None

    def for_composite(self):
        # Children use their own plot order and start with fresh standalone
        # defaults. The page supplies each child's actual caption context.
        return replace(self, **asdict(_Standalone(native_plot_order=False)))


def layer_control(saved, sid, layer):
    """Look up the archived binding in this layer, including single-layer views."""
    if saved is None:
        return None
    key = sid if sid in saved else originlayers.layer_prefix(layer) + sid
    return saved.get(key)


def column_controls(saved, sid, layer):
    if saved is None:
        return True, True
    return layer_control(saved, sid, layer) or (False, False)


def unbound_titles(layout, axis_id):
    for layer in layout.get("layers", ()):
        if axis_id.startswith(layer["prefix"]):
            return layer["layout"].get("unbound_titles", {})
    return layout.get("unbound_titles", {})
