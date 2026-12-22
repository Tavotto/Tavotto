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


def point_lists(packet, version):
    frame, body = packet
    tag = opju.POINT_LISTS
    at = body.find(tag)
    if at < 4 or body.find(tag, at + 1) >= 0 or opju.settings_child(body, at, version) is None:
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
        if (
            tag == bytes.fromhex("98111111 00000100")
            or tag == bytes.fromhex("83111111 00000100")
            and (key == 58 or n == 0)
        ) and n % 4 == 0:
            n //= 4
        elif tag != opju.POINT_VALUES:
            raise opju.OriginFormatError("Unsupported per-point style storage")
        if kind != 1 or key in members or n > 1024 or size != 16 + n * 4 or p + size > end:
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
