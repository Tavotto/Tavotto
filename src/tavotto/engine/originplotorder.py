"""Preserve DataPlot identities while changing their position in the layer list."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from . import opju, originlegend

# A modern DataPlot may have an individual four-byte identifier. Grouped or
# earlier files can leave it zero, share it or omit it altogether.
_PLOT_ID = 482


@dataclass(frozen=True)
class PlotOrder:
    # Positions are one-based in Origin legend keys and plot references.
    numbers: tuple[int, ...]
    spans: tuple[tuple[int, int], ...]
    groups: tuple[tuple[int, ...], ...]
    legend: tuple[int, int] | None
    pens: bool

    def series_order(self):
        return [
            ([] if self.pens or len(group) == 1 else [f"band{group[0]}"])
            + [f"plot{i}" for i in group]
            for group in self.groups
        ]

    def canonical(self, items):
        return [item for _, item in sorted(zip(self.numbers, items, strict=True))]


def _end(raw, at, stop):
    # The property list and settings packet follow the sparse header.
    for _ in range(2):
        length, start = opju.varint(raw, at)
        at = start + length
        if length:
            if at >= stop or raw[at] != 10:
                raise opju.OriginFormatError("Invalid DataPlot packet")
            at += 1
    if at >= stop or raw[at]:
        raise opju.OriginFormatError("Unresolved DataPlot attachment")
    return at + 1


def read(raw, curves, locations, stop, texts, text_locations, *, pen_heads=None):
    """Resolve independently identified XY plots with explicit bindings only."""
    if len(curves) < 2 or any(
        r[76] not in (200, 201, 202) or r[28] not in (0, 2) for r, *_ in curves
    ):
        return None
    ids = [struct.unpack_from("<I", r, _PLOT_ID)[0] for r, *_ in curves]
    if not all(ids) or len(set(ids)) != len(ids):
        return None
    if any("%(" in row[0] or (key != "Legend" and r"\l(" in row[0]) for key, row in texts.items()):
        return None
    legend = None
    spans = []
    try:
        if "Legend" in texts:
            originlegend.read(texts["Legend"][0])
            legend = text_locations["Legend"][0]
        for start, end in locations:
            frame = opju.record_frame(raw, start)
            if not frame:
                return None
            first, after = frame
            if after != end or (spans and spans[-1][1] != first):
                return None
            spans.append((first, _end(raw, after, stop)))
    except opju.OriginFormatError:
        return None
    by_id = {key: index for index, key in enumerate(sorted(ids), 1)}
    numbers = tuple(by_id[key] for key in ids)
    groups = []
    i = 0
    while i < len(curves):
        key = numbers[i]
        if pen_heads and i + 1 in pen_heads:
            # Palette positions belong to the group, not to a sortable
            # member. Only the whole block has a stable native rank.
            end = i + 1
            while pen_heads.get(end + 1) == i:
                end += 1
            if numbers[i:end] != tuple(range(key, key + end - i)):
                return None
            groups.append(numbers[i:end])
            i = end
        elif curves[i][0][28] == 2:
            # Fill to the next curve is a positional reference. Neither
            # boundary may be moved away from its partner.
            if i + 1 >= len(curves) or curves[i + 1][0][28] or numbers[i + 1] != key + 1:
                return None
            groups.append((key, key + 1))
            i += 2
        else:
            groups.append((key,))
            i += 1
    if len(groups) < 2:
        return None
    return PlotOrder(numbers, tuple(spans), tuple(groups), legend, bool(pen_heads))
