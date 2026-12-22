"""Read typed per-point style lists and the brushes used by Origin columns."""

import struct

from . import opju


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
