"""Repack bounded OPJU records and relocate their original preview pointers.

Both worksheet objects and graph edits use these operations. All offsets
refer to the input bytes, even when earlier replacements change size.
"""

import struct
from bisect import bisect_right
from heapq import merge

from .opju import OriginFormatError, early_layout, preview_directory


def _relocated_edits(raw, spans, changes, primary_preview, style_edit):
    """Express every pointer fixup as another replacement at its ORIGINAL offset."""
    pointers = []
    header, directory, _ = preview_directory(raw, pointers=pointers)
    ends = []
    deltas = [0]
    for start, end in spans:
        if not (ends[-1] if ends else header + 144) <= start < end <= directory:
            raise OriginFormatError("Invalid native edit extent")
        ends.append(end)
        deltas.append(deltas[-1] + len(changes[start, end]) - (end - start))

    yield header + 8, header + 16, struct.pack("<Q", directory + deltas[-1])
    # Style edits follow the preview directory and move only the optional label index.
    if style_edit is not None:
        start, end, value = style_edit
        ends.append(end)
        deltas.append(deltas[-1] + len(value) - (end - start))
    if not early_layout(raw):
        yield header + 136, header + 144, struct.pack("<Q", len(raw) + deltas[-1])
    for start, end in spans:
        yield start, end, changes[start, end]
    # Directory fields and any terminal label pointer follow all graph records.
    for field, start, end in pointers:
        j = bisect_right(ends, start)
        yield field, field + 8, struct.pack("<Q", start + deltas[j])
        if j < len(spans) and spans[j][0] < end:
            if (field, start, end) != primary_preview or spans[j] != (start, end):
                raise OriginFormatError("A native field overlaps an indexed preview")
            yield field + 8, field + 12, struct.pack("<I", len(changes[start, end]))


def assemble(raw, changes, *, primary_preview=None, style_edit=None):
    """Join unchanged byte ranges and edited records directly into the immutable copy."""
    if not changes and primary_preview is None and style_edit is None:
        return bytes(raw)
    spans = sorted(changes)
    if (
        primary_preview is not None
        or style_edit is not None
        or any(len(changes[a, b]) != b - a for a, b in spans)
    ):
        edits = _relocated_edits(raw, spans, changes, primary_preview, style_edit)
        if style_edit is not None:
            edits = merge(edits, (style_edit,))
    else:
        edits = ((a, b, changes[a, b]) for a, b in spans)
    source = memoryview(raw)
    parts = []
    pos = 0
    for start, end, value in edits:
        if not pos <= start < end <= len(source):
            raise OriginFormatError("Overlapping or invalid native record edits")
        parts.extend((source[pos:start], value))
        pos = end
    parts.append(source[pos:])
    return b"".join(parts)
