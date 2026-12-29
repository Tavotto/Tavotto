"""Read typed per-point style lists and the brushes used by Origin columns."""

import struct

from . import opju

FILL, OUTLINE = 150, 166
LINKED = b"\xfc\xff\xff\xff"


def bind_points(raw, headers, stop, rows, patch, remember):
    """Per-row annotations override a single column plot's brush, never its pen width."""
    seen = set()
    for header, start, end in headers(42):
        if header[:3] != b"\0\0G" or header[41] != 1:
            continue
        if (
            header[35:39] != struct.pack("<I", 464)
            or header[40] not in (192, 208)
            or raw[end : end + 2] != b"\0\x80"
        ):
            raise opju.OriginFormatError("Unsupported Origin column point annotation")
        size, at = opju.varint(raw, end + 2)
        if at + size > stop:
            raise opju.OriginFormatError("Truncated Origin column point annotation")
        point = opju.sparse_packet(memoryview(raw)[at : at + size], 427)
        if not point or len(point) != 427:
            raise opju.OriginFormatError("Invalid Origin column point style")
        plot, row = struct.unpack_from("<II", point)
        if plot or row in seen:
            raise opju.OriginFormatError("Ambiguous Origin column point")
        if row not in rows:
            continue
        seen.add(row)
        gid = f"axes_0.barseries_0.bar_{row - rows.start}"
        if header[40] & 16:
            patch(gid, "visible", False)
        remember(gid, "visible", (start, end), 40, "bar_point")
        # Automatic pens inherit the DataPlot. A linked outline instead
        # follows this point's fill until the two are edited independently.
        for prop, offset in (("facecolor", FILL), ("edgecolor", OUTLINE)):
            ink = point[offset : offset + 4]
            if ink != opju.AUTO_COLOR:
                linked = prop == "edgecolor" and ink == LINKED
                patch(gid, prop, opju.color(point, FILL if linked else offset))
            remember(gid, prop, (at, at + size), offset, "bar_point")


def point_colors(record, gid, requested):
    """Write both inks together, preserving indexed colours and the native link."""
    data = opju.sparse(record, 0, OUTLINE + 4)
    fill, edge = data[FILL : FILL + 4], data[OUTLINE:]
    linked = edge == LINKED

    def ink(prop, original):
        if (gid, prop) not in requested:
            return original
        value = requested[gid, prop]
        return opju.AUTO_COLOR if value is None else opju.color_bytes(value, original)

    face = ink("facecolor", fill)
    pen = ink("edgecolor", fill if linked else edge)
    if linked and face == pen != opju.AUTO_COLOR:
        pen = LINKED
    return FILL, face + data[FILL + 4 : OUTLINE] + pen


def point_lists(packet, version):
    frame, body = packet
    tag = opju.POINT_LISTS
    at = body.find(tag)
    if at < 4 or body.find(tag, at + 1) >= 0 or opju.plot_settings_child(body, at, version) is None:
        raise opju.OriginFormatError("Unresolved native point colour lists")
    end = at + struct.unpack_from("<I", body, at - 4)[0]
    if not at + 16 <= end <= len(body):
        raise opju.OriginFormatError("Invalid native point colour list extent")
    count = struct.unpack_from("<I", body, at + 8)[0]
    p = at + 12
    members = {}
    for _ in range(count):
        if p + 24 > end:
            raise opju.OriginFormatError("Incomplete per-point style list")
        kind, key, size = struct.unpack_from("<3I", body, p)
        p += 12
        tag = body[p : p + 8]
        n = struct.unpack_from("<I", body, p + 8)[0]
        extra = 0
        if (
            # Origin 2027 (10.4) dash bytes: tag version + 1, and the element
            # type and width (1, 4) after the data.
            tag == bytes.fromhex("98111111 01000100")
            and n % 4 == 0
            and body[p + 12 + n : p + 20 + n] == struct.pack("<2I", 1, 4)
        ):
            tag, extra = bytes.fromhex("98111111 00000100"), 8
        if (
            tag == bytes.fromhex("98111111 00000100")
            or tag == bytes.fromhex("83111111 00000100")
            and (key == 58 or n == 0)
        ) and n % 4 == 0:
            n //= 4
        elif tag != opju.POINT_VALUES:
            raise opju.OriginFormatError("Unsupported per-point style storage")
        if kind != 1 or key in members or n > 1024 or size != 16 + n * 4 + extra or p + size > end:
            raise opju.OriginFormatError("Unsupported per-point colour or dash list")
        members[key] = (tag, p + 12, n)
        p += size
    if p + 4 != end:
        raise opju.OriginFormatError("Invalid per-point style directory")
    return frame, body, members


def color_list(members, key, error, *, minimum=1):
    """Check the selected list, not another palette or a byte-counted dash table."""
    tag, slot, count = members.get(key, (None, 0, 0))
    if tag != opju.POINT_VALUES or count < minimum:
        raise opju.OriginFormatError(error)
    return slot, count


def signed_fill(raw, start, stop):
    frame, body, members = point_lists(opju.plot_settings(raw, start, stop), 0x54)
    slot, _ = color_list(members, 40, "Unresolved signed column colours", minimum=2)
    return {"positive": opju.color(body, slot), "negative": opju.color(body, slot + 4)}, frame, slot


# What follows the gradient in the style version Origin 2027 writes.
_RESAVED_GRADIENT_TAIL = (
    bytes(8)
    + b"\x04"
    + bytes(23)
    + bytes.fromhex("01000000 00010000 00000000 00000000 00000100 00000000")
)


def gradient(raw, start, stop, record):
    """Variable-length RGB ramp in the active DataPlot's gradient brush."""
    version = 0x70 if record[76] == 242 else 0x67
    frame, body, _ = point_lists(opju.plot_settings(raw, start, stop), version)
    directory = body.index(opju.POINT_LISTS)
    brush = directory + struct.unpack_from("<I", body, directory - 4)[0]
    # In this style version a per-series gradient follows the point-style directory.
    # Its independent ramp has the same record tag as several earlier pen lists.
    at = brush + 62
    if (
        record[217] != 3
        or at + 12 > len(body)
        or body[at : at + 8] != opju.POINT_VALUES
        or body[brush : brush + 58] != bytes(8) + b"\1" + bytes(24) + b"\1" + bytes(24)
    ):
        raise opju.OriginFormatError("Unsupported bar gradient brush")
    size = struct.unpack_from("<I", body, at - 4)[0]
    count = struct.unpack_from("<I", body, at + 8)[0]
    tail = body[at + size :]
    if (
        not 2 <= count <= 256
        or size != 16 + 4 * count
        or (
            tail != _RESAVED_GRADIENT_TAIL
            and (tail != bytes(8) + b"\x04" + bytes(12) if record[76] == 242 else len(tail) != 9)
        )
    ):
        raise opju.OriginFormatError("Invalid bar gradient table")
    if tail == _RESAVED_GRADIENT_TAIL:
        opju.note_resaved_layout("gradient table")
    first = at + 12
    return [opju.color(body, first + 4 * i) for i in range(count)], frame, first
