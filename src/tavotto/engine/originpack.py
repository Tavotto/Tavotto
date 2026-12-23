"""Repack bounded OPJU records and relocate their original preview pointers.

Both worksheet objects and graph edits use these operations. All offsets
refer to the input bytes, even when earlier replacements change size.
"""

import struct
from bisect import bisect_right
from functools import reduce
from heapq import merge
from operator import or_

from .opju import (
    OriginFormatError,
    early_layout,
    encode_varint,
    preview_directory,
    sparse,
    sparse_tokens,
    varint,
)


def pack_exact(data, size):
    """Find an exact-size encoding or leave the bounded OPJU field untouched.

    Bit b of costs[i] means the suffix at i fits in b bytes. A literal
    ending at j adds j - i + 1 bytes. Keep the same bits shifted by j so
    all possible literal ends share a single shift for the start at i.
    """
    n = len(data)
    if not 0 < n <= 1024 or not 0 < size <= n * 2:
        return None
    costs = [0] * (n + 1)
    literals = costs.copy()
    costs[n], literals[n] = 1, 1 << n
    repeats = bytearray(n)
    mask = (1 << (size + 1)) - 1
    for i in range(n - 1, -1, -1):
        bits = (reduce(or_, literals[i + 1 : i + 128]) >> i) << 1
        repeats[i] = min(66, repeats[i + 1] + 1) if i + 1 < n and data[i] == data[i + 1] else 1
        if repeats[i] >= 3:
            cost = 1 if data[i] == 0 else 2
            bits |= reduce(or_, costs[i + 3 : i + repeats[i] + 1]) << cost
        costs[i] = bits & mask
        literals[i] = costs[i] << i
    if not costs[0] >> size:
        return None

    # Keep the original tie-breaks: prefer repeats, then the longest run.
    pos = 0
    encoded = bytearray()
    while pos < n:
        remaining = size - len(encoded)
        value = data[pos]
        cost = 1 if value == 0 else 2
        suffix = (1 << remaining) >> cost
        for end in range(pos + repeats[pos], pos + 2, -1):
            if costs[end] & suffix:
                encoded.append((192 if value else 128) + end - pos - 3)
                if value:
                    encoded.append(value)
                break
        else:
            target = 1 << (pos + remaining - 1)
            limit = min(n, pos + 127, pos + remaining - 1)
            end = next(j for j in range(limit, pos, -1) if literals[j] & target)
            encoded.append(end - pos)
            encoded.extend(data[pos:end])
        pos = end
    return bytes(encoded)


def literal_runs(data):
    encoded = bytearray()
    for pos in range(0, len(data), 127):
        chunk = data[pos : pos + 127]
        encoded.append(len(chunk))
        encoded.extend(chunk)
    return bytes(encoded)


def _repack_field(record, offset, value, *, allow_resize, prefix_size):
    # Preserve the identifying prefix and all tokens outside the local field neighbourhood.
    # Prefer the original byte length. Framed DataPlots can also be relocated.
    tokens = []
    for token in sparse_tokens(record):
        if token[2] >= offset + len(value) + 96:
            break
        if token[2] >= prefix_size and token[3] > offset - 64:
            tokens.append(token)
    if tokens:
        start, _, first, _ = tokens[0]
        _, end, _, last = tokens[-1]
        if first <= offset and last >= offset + len(value):
            before = sparse(record[start:end], 0, last - first)
            before[offset - first : offset - first + len(value)] = value
            packed = pack_exact(before, end - start)
            if packed is None and allow_resize:
                packed = literal_runs(before)
            if packed is not None:
                record[start:end] = packed
                return
    raise OriginFormatError("This value needs a larger native record")


def replace_sparse(record, offset, value, *, allow_resize=False, prefix_size=7):
    """Preserve sibling fields and resize only when the caller owns the frame length."""
    if not value:
        return
    limit = offset + len(value)
    if offset < 0:
        raise OriginFormatError("Invalid native record offset")
    # Defer literal edits until all the affected runs are known. A later
    # repeat run may require repacking the original, unmodified record.
    edits = []
    for pos, end, first, last in sparse_tokens(record):
        if last <= offset:
            continue
        a, b = max(offset, first), min(limit, last)
        chunk = value[a - offset : b - offset]
        if record[pos] < 128:
            edits.append((pos + 1 + a - first, chunk))
        else:
            stored = end == pos + 2
            old = record[pos + 1] if stored else 0
            if chunk != bytes([old]) * len(chunk):
                if not stored or chunk != bytes([chunk[0]]) * (last - first):
                    return _repack_field(
                        record, offset, value, allow_resize=allow_resize, prefix_size=prefix_size
                    )
                edits.append((pos + 1, chunk[:1]))
        if last >= limit:
            break
    else:
        raise OriginFormatError("Truncated native record")
    for pos, data in edits:
        record[pos : pos + len(data)] = data


def replace_header_fields(raw, packets, frame, updates):
    """Compose checked field replacements with any edits already made to this sparse frame."""
    if frame is None:
        raise OriginFormatError("Unresolved native record header")
    start, end = frame
    _, body = varint(raw, start + 1)
    if frame in packets:
        packet = packets[frame]
        size, at = varint(packet, 1)
        if packet[0] != 128 or at + size != len(packet):
            raise OriginFormatError("Invalid updated native frame")
        header = bytearray(memoryview(packet)[at:])
    else:
        header = bytearray(packets.get((body, end), memoryview(raw)[body:end]))
    for offset, previous, wanted in updates:
        if sparse(header, 0, offset + len(previous))[offset:] != previous:
            raise OriginFormatError("Native header differs from the displayed source")
        if wanted != previous:
            replace_sparse(header, offset, wanted, allow_resize=True)
    updated = b"\x80" + encode_varint(len(header)) + header
    if frame not in packets:
        packets.pop((body, end), None)
    packets[frame] = updated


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
