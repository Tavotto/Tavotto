"""Data-coordinate polygon brushes and multipart outlines attached to an Origin layer."""

import math
import struct
from dataclasses import dataclass

from . import chartmodel, opju
from .opju import OriginFormatError

# Two column values per vertex count against the shared editable data budget.
_BODY_LIMIT = 172 + 16 * (opju.MAX_JSON_NODES // 2)
_STYLE = {
    "edgecolor": (28, "color"),
    "color": (28, "color"),
    "facecolor": (64, "optional_color"),
    "linewidth": (26, "points"),
}


# Origin 2027 writes a longer brush block, with one more zero word before the
# length at 140. A polygon also becomes version 2, and the last zero word after
# its vertices gives way to a 32-byte block.
_BRUSH = bytes.fromhex("54000000 12111111 03000100 1c000000")
_RESAVED_BRUSH = bytes.fromhex("58000000 12111111 05000100 1c000000")
_POLYGON = bytes.fromhex("15111111 01000100")
_RESAVED_POLYGON = bytes.fromhex("15111111 02000100")
_OUTLINE = bytes.fromhex("32111111 02000100")
_RESAVED_TAIL = bytes.fromhex("01000000 18000000")


def _layout(body):
    """The body in the older layout, and the way back to the stored one."""
    head = bytes(body[:8])
    polygon = head == _RESAVED_POLYGON
    if not (
        (polygon or head == _OUTLINE)
        and bytes(body[48:64]) == _RESAVED_BRUSH
        and len(body) >= 208
        and not any(body[136:140])
        and (not polygon or bytes(body[-32:-24]) == _RESAVED_TAIL)
    ):
        return body, None
    tail = bytes(body[-32:]) if polygon else b""
    older = bytearray(body[:136] + body[140 : len(body) - len(tail)] + bytes(4 if polygon else 0))
    older[:8], older[48:64] = _POLYGON if polygon else head, _BRUSH

    def stored(new):
        end = len(new) - (4 if polygon else 0)
        new = bytearray(new[:136] + bytes(4) + new[136:end] + tail)
        new[:8], new[48:64] = head, _RESAVED_BRUSH
        return new

    return older, stored


@dataclass(frozen=True)
class Drawing:
    header: tuple[int, int]
    properties: tuple[int, int]
    frame: tuple[int, int]
    columns: tuple[str, str]
    multipart: bool

    def write(self, raw, changes, columns, edits, encode, replace_header):
        start, end = self.frame
        stored = opju.lz4_object(raw, start, end, limit=_BODY_LIMIT)
        original, restore = _layout(stored)
        body = bytearray(original)
        if columns is not None:
            xs, ys = (columns[key] for key in self.columns)
            if len(xs) != len(ys) or not 3 <= len(xs) <= opju.MAX_JSON_NODES // 2:
                raise OriginFormatError("Invalid native polygon vertex count")
            if self.multipart:
                groups = [
                    b"".join(struct.pack("<2d", x, y) for x, y in ring)
                    for ring in chartmodel.closed_paths(xs, ys)
                ]
                sizes = [len(ring) // 16 for ring in groups]
                body[152:-20] = (
                    struct.pack("<I", len(groups))
                    + struct.pack(f"<{len(groups)}I", *sizes)
                    + b"".join(groups)
                )
                struct.pack_into("<I", body, 140, len(body) - 156)
            else:
                vertices = b"".join(struct.pack("<2d", x, y) for x, y in zip(xs, ys, strict=True))
                body[164:-8] = vertices
                struct.pack_into("<I", body, 140, len(body) - 148)
                struct.pack_into("<I", body, 160, len(xs))
        for prop, value in edits.items():
            off, encoding = _STYLE[prop]
            # Origin renders a zero-width pen as a device hairline.
            if prop == "linewidth" and value == 0:
                raise OriginFormatError("Origin polygon pens require a positive width")
            ink = encode(encoding, value, body[off : off + 4])
            body[off : off + len(ink)] = ink
        if body == original:
            return
        length = len(stored)
        if restore:
            body = restore(body)
        if len(body) > _BODY_LIMIT:
            raise OriginFormatError("Edited drawing exceeds the native vertex budget")
        if len(body) != length:
            for frame, off, fmt, mask in (
                (opju.record_frame(raw, self.header[0]), 37, "<H", 0xFFFF),
                (self.properties, 5, "<I", 0xFFFFFFFF),
            ):
                replace_header(
                    raw,
                    changes,
                    frame,
                    [
                        (
                            off,
                            struct.pack(fmt, length & mask),
                            struct.pack(fmt, len(body) & mask),
                        )
                    ],
                )
        changes[self.frame] = opju.encode_lz4_object(body)


def _read(raw, h, at, end, stop, *, layer, counts, reserved):
    if h[41] != 1 or raw[end : end + 2] != b"\0\x80":
        raise OriginFormatError("Unsupported drawing attachment")
    size, pos = opju.varint(raw, end + 2)
    start = pos + size
    if start >= stop or raw[start] != 129:
        raise OriginFormatError("Missing drawing body")
    size, packed = opju.varint(raw, start + 1)
    length, packed = opju.varint(raw, packed)
    props = opju.sparse(raw[pos:start], 0, 9)
    if (
        packed + length > stop
        or struct.unpack_from("<I", props, 5)[0] != size
        or opju.uint16(h, 37) != (size & 0xFFFF)
    ):
        raise OriginFormatError("Inconsistent drawing length")
    body, restore = _layout(opju.lz4_object(raw, start, packed + length, limit=_BODY_LIMIT))
    if restore:
        opju.note_resaved_layout("polygon drawing")
        size = len(body)  # The checks below count the older layout.
    multipart = body[:8] == bytes.fromhex("32111111 02000100")
    if (
        len(body) < 172
        or not (multipart or body[:8] == bytes.fromhex("15111111 01000100"))
        or body[8:24] != bytes.fromhex("20000000 11111111 01000100 10000000")
        or body[24:26] != bytes(2)
        or body[48:64] != bytes.fromhex("54000000 12111111 03000100 1c000000")
        or body[88:92] != bytes.fromhex("fcffffff")
        or struct.unpack_from("<I", body, 140)[0] != size - (156 if multipart else 148)
    ):
        raise OriginFormatError("Unsupported native drawing, pen or brush")
    width = opju.uint16(body, 26) / 500
    stroke = opju.color(body, 28)
    fill = opju.optional_color(body, 64)
    if multipart:
        if (
            body[144:152] != bytes.fromhex("30111111 01000100")
            or body[84:88] != bytes(4)
            or fill != "none"
            or body[-20:] != bytes(20)
        ):
            raise OriginFormatError("Unsupported multipart outline brush or geometry")
        count = struct.unpack_from("<I", body, 152)[0]
        offset = 156 + 4 * count
        if not count or offset + count * 4 * 16 > size - 20:
            raise OriginFormatError("Invalid native ring table")
        sizes = struct.unpack_from(f"<{count}I", body, 156)
        if (
            any(n < 4 for n in sizes)
            or offset + sum(sizes) * 16 != size - 20
            or 2 * (sum(sizes) + count - 1) > opju.MAX_JSON_NODES
        ):
            raise OriginFormatError("Invalid native ring extents")
        xs, ys = [], []
        for n in sizes:
            if xs:
                xs.append("")
                ys.append("")
            ring = memoryview(body)[offset : offset + n * 16]
            if ring[:16] != ring[-16:]:
                raise OriginFormatError("Unresolved open native outline")
            x, y = zip(*struct.iter_unpack("<2d", ring[:-16]), strict=True)
            xs.extend(x)
            ys.extend(y)
            offset += n * 16
        style = {"color": stroke, "linewidth": width}
    else:
        if body[84:88] != bytes.fromhex("31010000") or body[144:160] != bytes.fromhex(
            "14111111 00000100 00000000 04000000"
        ):
            raise OriginFormatError("Unsupported polygon geometry")
        count = struct.unpack_from("<I", body, 160)[0]
        if count < 3 or size != 172 + count * 16 or body[-8:] != bytes(8):
            raise OriginFormatError("Invalid polygon geometry")
        xs, ys = zip(*struct.iter_unpack("<2d", memoryview(body)[164:-8]), strict=True)
        style = {"edgecolor": stroke, "facecolor": fill, "linewidth": width}
    if not all(v == "" or math.isfinite(v) for axis in (xs, ys) for v in axis):
        raise OriginFormatError("Nonfinite polygon coordinates")
    frame = opju.record_frame(raw, at)
    if not frame or frame[1] != end or not style["linewidth"]:
        raise OriginFormatError("Unsupported drawing frame or hairline")
    # Adding a newly understood drawing family must not rename older columns.
    family = "Outline" if multipart else "Drawing"
    counts[family] += 1
    name = f"Layer{layer}_{family}{counts[family]}"
    while name + "_X" in reserved or name + "_Y" in reserved:
        name += "_"
    owner = Drawing(
        (at, end), (end + 1, start), (start, packed + length), (name + "_X", name + "_Y"), multipart
    )
    return owner, list(xs), list(ys), style, not bool(h[40] & 16)


def read(raw, start, stop, *, layer, reserved, prefixes=opju.framed_prefixes):
    drawings = []
    counts = {"Outline": 0, "Drawing": 0}
    partial = False
    remaining = opju.MAX_JSON_NODES
    for h, at, end in prefixes(raw, start, stop, 42):
        # Digitizer crosses and point markers are visible drawing attachments,
        # not worksheet data. A panel of bare axes cannot represent them.
        if (
            h[:3] in (b"\0\0\x21", b"\0\0\x22")
            and h[40] & 15 == 10
            and h[41] == 1
            and raw[end : end + 2] == b"\0\x80"
        ):
            partial |= not bool(h[40] & 16)
        if h[:3] != b"\0\0\x23" or h[40] & ~16 != 0xCA:
            continue
        try:
            drawing = _read(raw, h, at, end, stop, layer=layer, counts=counts, reserved=reserved)
        except OriginFormatError:
            partial |= not bool(h[40] & 16)
            continue
        remaining -= 2 * len(drawing[1])
        if remaining < 0:
            raise OriginFormatError("Drawing vertices exceed the editable chart budget")
        drawings.append(drawing)
    return drawings, partial
