"""Read an Origin image window's own float plane and display range."""

import math
import struct
from dataclasses import dataclass

from . import chartmodel, opju
from .opju import OriginFormatError

_LIMIT = 4 * opju.MAX_JSON_NODES + (1 << 16)
_PIXEL_OFFSET = 224


@dataclass(frozen=True)
class ImagePlane:
    span: tuple[int, int]
    width: int
    height: int
    missing: float

    def update(self, raw, changes, *, rows=None, display=None):
        # Colour limits and pixel values share a single compressed object.
        packet = changes.get(self.span, memoryview(raw)[slice(*self.span)])
        body = opju.lz4_object(packet, 0, len(packet), limit=_LIMIT)
        if rows is not None:
            if len(rows) != self.height or any(len(row) != self.width for row in rows):
                raise OriginFormatError("Native image edits require the original pixel dimensions")
            for row, cells in enumerate(rows):
                if self.missing in cells:
                    raise OriginFormatError("A finite pixel equals the native no-data marker")
                struct.pack_into(
                    f"<{self.width}f",
                    body,
                    _PIXEL_OFFSET + 4 * row * self.width,
                    *(self.missing if value is None else value for value in cells),
                )
        if display is not None:
            offset, value = display
            if not math.isfinite(value):
                raise OriginFormatError("Invalid native image display range")
            struct.pack_into("<d", body, offset, value)
        changes[self.span] = opju.encode_lz4_object(body)


def read(raw, start, stop):
    # The counted annotation name belongs to the selected window. Pixel data
    # in a separate matrix book or cached PNG belongs to a different object.
    objects = [
        end
        for hdr, _, end in opju.framed_prefixes(raw, start, stop, 84)
        if hdr[:3] == b"\0\0\x23" and hdr[70:79] == b"__OMEDIA\0"
    ]
    if not objects:
        return None
    if len(objects) != 1:
        raise OriginFormatError("Multiple media objects in an Origin image window")
    (end,) = objects
    if raw[end : end + 2] != b"\0\x80":
        raise OriginFormatError("Invalid image object descriptor")
    size, at = opju.varint(raw, end + 2)
    pos = at + size
    if pos >= stop or raw[pos] != 129:
        raise OriginFormatError("Missing image object payload")
    descriptor = opju.sparse(raw[at:pos], 0, 33, minimum=33)
    declared, size_at = opju.varint(raw, pos + 1)
    packed, payload_at = opju.varint(raw, size_at)
    payload_end = payload_at + packed
    if payload_end > stop or struct.unpack_from("<I", descriptor, 5)[0] != declared:
        raise OriginFormatError("Incomplete native image")
    body = opju.lz4_block(raw, payload_at, payload_end, declared, limit=_LIMIT)
    if len(body) < 240 or body[:12] != bytes.fromhex("6b111111 09000100 78000000"):
        raise OriginFormatError("Unsupported native media representation")
    if struct.unpack_from("<I", body, 16)[0] != 247 or body[40:44] != bytes.fromhex("fcffffff"):
        raise OriginFormatError("Unsupported image display settings")
    # Single frame, single channel, little-endian OpenCV float32 plane.
    if (
        body[160:164] != b"IPIO"
        or struct.unpack_from("<II", body, 164) != (64, 2)
        or struct.unpack_from("<I", body, 148)[0] != 1
    ):
        raise OriginFormatError("Unsupported native image frame")
    height, width, channels, stride, frames = struct.unpack_from("<5I", body, 172)
    n = width * height
    if (
        not 0 < n <= opju.MAX_JSON_NODES
        or stride != 4 * width
        or channels != 1
        or frames != 1
        or struct.unpack_from("<I", body, 200)[0] != 5
        or struct.unpack_from("<I", body, 144)[0] != 64 + 4 * n
        or struct.unpack_from("<I", body, 132)[0] != 88 + 4 * n
    ):
        raise OriginFormatError("Unsupported image dimensions or pixel format")
    tail = _PIXEL_OFFSET + 4 * n
    if tail + 24 > len(body):
        raise OriginFormatError("Truncated image pixel data")
    extras = struct.unpack_from("<I", body, tail + 16)[0]
    end = tail + 20 + extras
    if end + 12 != len(body) or struct.unpack_from("<I", body, end)[0] != 8:
        raise OriginFormatError("Unresolved native no-data marker")
    missing = struct.unpack_from("<d", body, end + 4)[0]
    low, high = struct.unpack_from("<dd", body, 20)
    if not all(map(math.isfinite, (low, high))) or low >= high:
        raise OriginFormatError("Invalid native image display range")
    if (
        not abs(missing) <= float.fromhex("0x1.fffffep127")
        or struct.unpack("<f", struct.pack("<f", missing))[0] != missing
    ):
        raise OriginFormatError("Native no-data marker is not a finite float32 value")
    plane = ImagePlane((pos, payload_end), width, height, missing)
    rows = []
    for index in range(height):
        values = struct.unpack_from(f"<{width}f", body, _PIXEL_OFFSET + index * stride)
        if not all(map(math.isfinite, values)):
            raise OriginFormatError("Unknown nonfinite native image pixel")
        rows.append(chartmodel.float_grid_row([None if v == missing else v for v in values]))
    return plane, dict(encoding="float32le", values=rows), (low, high)
